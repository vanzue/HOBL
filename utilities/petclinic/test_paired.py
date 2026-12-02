import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


path = (Path(__file__).resolve().parents[2] / 'scenarios/macos/mac_spring_petclinic/'
        'mac_spring_petclinic_resources/petclinic_instruments.py')
spec = importlib.util.spec_from_file_location('instruments', path)
instruments = importlib.util.module_from_spec(spec)
spec.loader.exec_module(instruments)
spec = importlib.util.spec_from_file_location('pmu', path.with_name('petclinic_pmu.py'))
pmu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pmu)
with patch.object(sys, 'path', [str(path.parents[4] / 'scenarios/windows/spring_petclinic'), *sys.path]):
    import pmu_audit as windows
    from pmu_etl import Run


class WindowsPmuTests(unittest.TestCase):
    def fixture(self):
        t = SimpleNamespace(start=0, end=310_000_000, frequency=10_000_000,
                            names=['InstructionRetired', 'CycleCount'], gaps={41: [], 42: []},
                            status={13: {9: 0, 7: 0}, 19: {9: 0, 7: 0}}, runs={41: [], 42: []})
        blocks = []
        for phase, age in [('early', 1), ('rewake', 5), ('late', 25)]:
            tick = age * t.frequency
            for cpu, tid in [(13, 41), (19, 42)]:
                for n, crc in [(0, 0), (32, 1497695301), (64, 3001757933)]:
                    blocks.append(dict(phase=phase, cpu=cpu, tid=tid, repetitions=n, crc=crc,
                                       start_qpc=tick, end_qpc=tick+900, frequency=t.frequency))
                    t.runs[tid].append(Run(cpu, tid, tick+10, tick+850, (20, 10), (520+n*800, 700+n*300)))
                    tick += 1000
        return t, {'InstructionRetired': 9, 'CycleCount': 7}, blocks

    def test_native_gate_checks_both_cores_and_empty_corrected_scaling(self):
        t, sources, blocks = self.fixture()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            windows.canary(t, sources, blocks, out)
            rows = windows.read(out / 'canary-summary.tsv', '\t')
            self.assertEqual(len(rows), 18)
            self.assertEqual({r['instruction_ratio_2N_N'] for r in rows}, {'2.0'})
            last = t.runs[42][-1]
            t.runs[42][-1] = last._replace(right=(last.right[0]//2, last.right[1]))
            with self.assertRaisesRegex(ValueError, 'late/CPU19'):
                windows.canary(t, sources, blocks, out)
            t.runs[42][-1] = last
            t.status[19][7] = last.start  # still-increasing slots after last-good cannot pass
            with self.assertRaisesRegex(ValueError, 'late/CPU19'):
                windows.canary(t, sources, blocks, out)
            self.assertEqual(windows.read(out / 'canary-intervals.tsv', '\t')[-1]['reason'], 'post-last-good')

    def test_boundary_missing_status_and_clock_disagreement_do_not_produce_counts(self):
        t, sources, _ = self.fixture()
        r = t.runs[41][0]
        for lo, missing, reason in [(r.start+1, False, 'boundary'), (r.start, True, 'missing-source-status')]:
            if missing:
                del t.status[13][9]
            row, ledger = windows.measure(t, sources, 41, lo, r.end, 'first')
            self.assertEqual(ledger[0]['reason'], reason)
            self.assertIsNone(row['instructions'])
            self.assertIsNone(row['cpi'])
        with self.assertRaisesRegex(ValueError, 'clock uncertainty'):
            windows.measure(t, sources, 41, r.start, r.end, 'first', alternate=[(r.start+1, r.end+1)])

    def test_build_clock_error_is_local_but_first_build_still_gates_job(self):
        t, sources, _ = self.fixture()
        t.offset = 0
        t.runs[41] = [Run(13, 41, n, n+100, (10, 20), (1010, 520)) for n in (10, 210)]
        calls, clocks = [], []
        for i, r in enumerate(t.runs[41], 1):
            calls.append(dict(pid='10', os_tid='41', span_id=str(i), wall_ns=10000, thread_cpu_ns=10000,
                              start_utc=f'1601-01-01T00:00:00.{r.start:07d}Z',
                              end_utc=f'1601-01-01T00:00:00.{r.end:07d}Z'))
            clocks.append(dict(span_id=str(i), os_tid='41', start_ticks=r.start, duration_ticks=100, min_offset=0))
        for bad in (1, 0):
            with self.subTest(bad_call=bad+1), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp)
                cross_checks = [dict(c, max_offset=int(i == bad)) for i, c in enumerate(clocks)]
                if bad == 0:
                    with self.assertRaisesRegex(ValueError, 'clock uncertainty'):
                        windows.petclinic(t, sources, calls[::-1], cross_checks, out)
                else:
                    windows.petclinic(t, sources, calls[::-1], cross_checks, out)
                rows = windows.read(out / 'hibernate-pmu.tsv', '\t')
                self.assertEqual([r['span_id'] for r in rows], ['1', '2'])
                self.assertEqual((rows[1-bad]['instructions'], rows[1-bad]['cpi'], rows[1-bad]['coverage_pass']),
                                 ('1000', '0.5', 'True'))
                self.assertEqual((rows[bad]['instructions'], rows[bad]['cpi'], rows[bad]['coverage_pass']),
                                 ('', '', 'False'))
                self.assertIn('clock uncertainty', rows[bad]['error'])
                self.assertEqual([r['window'] for r in windows.read(out / 'hibernate-intervals.tsv', '\t')],
                                 [f'build-{2-bad}'])


class InstrumentsTests(unittest.TestCase):
    def test_pmu_recorder_targets_announced_fork_and_releases_only_when_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = Path(tmp)
            runner, recorder, lib = Mock(), Mock(), Mock()
            runner.poll.return_value = None
            def finish(timeout):
                self.assertTrue((gate / 'ready').exists())
                runner.poll.return_value = 0
                return 0
            runner.wait.side_effect = finish
            recorder.poll.side_effect = [None, 0, 0]
            lib.notify_register_check.return_value = 0
            def notify(token, state):
                state._obj.value = 1
                return 0
            lib.notify_check.side_effect = notify
            def launch(cmd, env):
                if cmd == ['runner']:
                    Path(env['HOBL_PMU_GATE'], 'fork-1234').touch()
                    return runner
                self.assertEqual(cmd[cmd.index('--attach') + 1], '1234')
                self.assertNotIn('--all-processes', cmd)
                self.assertFalse((gate / 'ready').exists())
                return recorder
            with patch.object(instruments.ctypes, 'CDLL', return_value=lib), \
                 patch.object(instruments.subprocess, 'Popen', side_effect=launch):
                instruments.capture('xctrace', {}, ['--template', 'CPU Counters'],
                                    gate / 'test.trace', ['runner'], gate)

    def test_pmu_uses_counter_template_without_file_or_profiler_instruments(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev = Path(tmp) / 'Contents/Developer'
            (dev / 'usr/bin').mkdir(parents=True)
            (dev / 'usr/bin/xcodebuild').touch()
            (dev.parent / 'Info.plist').touch()
            with patch.object(instruments, 'developer_dirs', return_value=[str(dev)]), \
                 patch.object(instruments, 'query', side_effect=['xctrace', 'CPU Counters\nFile Activity']):
                _, _, flags = instruments.resolve(False, pmu=True)
            self.assertEqual(flags, ['--template', 'CPU Counters'])
            toc = Path(tmp) / 'toc.xml'
            toc.write_text(f'<data><table schema="{instruments.PMU_SCHEMA}"/></data>')
            def export(command, stdout, **kwargs):
                stdout.write(b'<data><row/></data>')
            with patch.object(instruments.subprocess, 'run', side_effect=export):
                self.assertEqual(instruments.verify_tables('xctrace', {}, Path(tmp), toc, True),
                                 [f'PMU={instruments.PMU_SCHEMA}'])

    def test_pmu_slices_use_kernel_tid_and_exclude_edges_and_migrations(self):
        def row(sub, ms, core, tid, ins, cyc):
            return (f'<row><core>{core}</core><event-time>{ms * 1000000}</event-time>'
                    f'<thread id="t{ms}"><process id="p{ms}"><pid>9</pid></process><tid>{tid}</tid></thread>'
                    f'<kdebug-class>12</kdebug-class><kdebug-code>1</kdebug-code><kdebug-subclass>{sub}</kdebug-subclass>'
                    f'<kdebug-arg>{ins}</kdebug-arg><kdebug-arg>{cyc}</kdebug-arg></row>')
        events = [(5, 1, 0, 40, 100, 100), (1, 4, 0, 40, 200, 300),
                  (5, 5, 0, 40, 201, 309), (1, 8, 0, 40, 301, 509),
                  (5, 9, 0, 40, 400, 600), (1, 10, 1, 40, 510, 750),
                  (5, 11, 0, 17, 1000, 2000), (1, 12, 0, 17, 1200, 2400)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xml = root / 'rows.xml'
            xml.write_text('<rows>' + ''.join(row(*e) for e in events) + '</rows>')
            w = dict(pid=9, os_tid=17, kernel_tid=40, start_utc='1970-01-01T00:00:00.002000001Z',
                     end_utc='1970-01-01T00:00:00.015Z')
            pmu.counter_windows(xml, 0, [w], root / 'out.tsv')
            self.assertEqual((w['cycles'], w['instructions'], w['covered_ns'], w['boundary_intervals']),
                             (200, 100, 3000000, 1))

    def test_pmu_smoke_exports_discovered_counter_table_without_custom_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            java = root / 'java'
            java.touch()
            def execute(cmd, **kwargs):
                if 'record' in cmd:
                    self.assertIn('CPU Counters', cmd)
                    self.assertIn(java, cmd)
                elif '--toc' in cmd:
                    cmd[-1].write_text('<toc><table schema="pmc-event"/><table schema="process"/></toc>')
                elif '--xpath' in cmd:
                    self.assertIn('[@schema="pmc-event"]', cmd[cmd.index('--xpath') + 1])
                    cmd[-1].write_text('<data><row/></data>')
            with patch.object(instruments, 'query', side_effect=['xctrace', 'CPU Counters']), \
                 patch.object(instruments.subprocess, 'run', side_effect=execute):
                instruments.pmu_smoke(java, root)
            self.assertEqual(len(list(root.rglob('table-*.xml'))), 1)

    def test_prepare_only_stops_before_install_without_noninteractive_authorization(self):
        with patch.object(instruments, 'developer_dirs', return_value=[]), \
             patch.object(instruments.os, 'geteuid', return_value=501, create=True), \
             patch.object(instruments.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)) as run:
            with self.assertRaisesRegex(RuntimeError, 'No install attempted'):
                instruments.resolve(True, preflight=True)
            self.assertEqual([c.args[0] for c in run.call_args_list], [['/usr/bin/sudo', '-n', '-v']])

    def test_install_once_outside_record_and_require_both_instruments(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / 'Xcode.app/Contents'
            dev = app / 'Developer'
            def install(command, **kwargs):
                if 'install' in command:
                    (dev / 'usr/bin').mkdir(parents=True)
                    (dev / 'usr/bin/xcodebuild').touch()
                    (app / 'Info.plist').touch()
                return subprocess.CompletedProcess(command, 0)
            def query(command, env):
                return {'xctrace': '/usr/bin/xctrace', 'templates': 'File Activity',
                        'instruments': 'Time Profiler'}[command[-1]]
            with patch.object(instruments, 'developer_dirs', return_value=[str(dev)]), \
                 patch.object(instruments.os, 'geteuid', return_value=501, create=True), \
                 patch.object(instruments.shutil, 'which', return_value='mas'), \
                 patch.object(instruments, 'query', side_effect=query), \
                 patch.object(instruments.subprocess, 'run', side_effect=install) as run:
                with self.assertRaises(RuntimeError):
                    instruments.resolve(False)
                for prep in (True, True, False):
                    _, _, flags = instruments.resolve(prep, preflight=prep)
                    self.assertEqual(flags, ['--template', 'File Activity', '--instrument', 'Time Profiler'])
                self.assertEqual(sum('install' in call.args[0] for call in run.call_args_list), 1)

    def test_empty_file_table_is_not_a_complete_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            toc = Path(tmp) / 'toc.xml'
            toc.write_text('<data><table schema="time-profile"/><table schema="file-activity"/></data>')
            def export(command, stdout, **kwargs):
                stdout.write(b'<data><row/></data>' if 'time-profile' in command[-1] else b'<data/>')
            with patch.object(instruments.subprocess, 'run', side_effect=export):
                with self.assertRaisesRegex(RuntimeError, 'Missing nonempty file I/O'):
                    instruments.verify_tables('xctrace', {}, Path(tmp), toc)


if __name__ == '__main__':
    unittest.main()
