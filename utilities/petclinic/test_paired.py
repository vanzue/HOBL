import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
if __package__:
    from .verify_attribution import CodeMap, add_operation_counts, mac_samples, verify_canary
else:
    from verify_attribution import CodeMap, add_operation_counts, mac_samples, verify_canary


path = (Path(__file__).resolve().parents[2] / 'scenarios/macos/mac_spring_petclinic/'
        'mac_spring_petclinic_resources/petclinic_instruments.py')
spec = importlib.util.spec_from_file_location('instruments', path)
instruments = importlib.util.module_from_spec(spec)
spec.loader.exec_module(instruments)
spec = importlib.util.spec_from_file_location('pmu', path.with_name('petclinic_pmu.py'))
pmu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pmu)
spec = importlib.util.spec_from_file_location('runner', path.with_name('petclinic_full_local.py'))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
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
            with self.assertRaisesRegex(ValueError, 'late/CPU19') as failure:
                windows.canary(t, sources, blocks, out)
            self.assertNotIsInstance(failure.exception, windows.CanaryCounterCutoff)
            t.status[13][9] = t.runs[41][3].start
            with self.assertRaises(ValueError) as mixed:
                windows.canary(t, sources, blocks, out)
            self.assertNotIsInstance(mixed.exception, windows.CanaryCounterCutoff)
            t.runs[42][-1] = last
            t.status[19][7] = last.start  # still-increasing slots after last-good cannot pass
            with self.assertRaisesRegex(windows.CanaryCounterCutoff, 'late/CPU19'):
                windows.canary(t, sources, blocks, out)
            self.assertEqual(windows.read(out / 'canary-intervals.tsv', '\t')[-1]['reason'], 'post-last-good')

    def test_control_and_rearm_are_bounded_and_only_for_stack_profile_cutoffs(self):
        cut, bad = windows.CanaryCounterCutoff('last-good'), ValueError('bad stack')
        first = call('canary', True)
        control, retry = call('canary-control', False), call('canary-retry', True)
        for stacks, outcomes, captures, winner in (
                (True, [None], [first], 'canary'),
                (False, [cut], [call('canary', False)], None),
                (True, [bad], [first], None),
                (True, [cut, cut], [first, control], None),
                (True, [cut, None, cut], [first, control, retry], None),
                (True, [cut, None, None], [first, control, retry], 'canary-retry')):
            with self.subTest(captures=captures, winner=winner), patch.object(windows, 'audit', side_effect=outcomes) as audit:
                root, capture = Path('result'), Mock()
                if winner:
                    self.assertEqual(windows.calibrate(root, capture, stacks), winner)
                else:
                    with self.assertRaises(type(outcomes[-1])):
                        windows.calibrate(root, capture, stacks)
                self.assertEqual(capture.call_args_list, captures)
                self.assertEqual(audit.call_args_list, [call(root, c.args[0], stacks=c.args[1]) for c in captures])

    def test_archived_control_cannot_replace_the_rearmed_stack_capture(self):
        t, sources, blocks = self.fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            initial, control, retry = (root / ('pmu-' + s) for s in windows.CANARIES)
            initial.mkdir()
            windows.canary(t, sources, blocks, initial)
            stacks = [dict(window=f'cpu-{c}', verified=True) for c in (13, 19)]
            windows.write(initial / 'caller-stacks.tsv', stacks)
            verify_canary(root)
            t.status[19][9] = t.runs[42][3].start
            with self.assertRaises(windows.CanaryCounterCutoff):
                windows.canary(t, sources, blocks, initial)
            t.status[19][9] = 0
            control.mkdir()
            windows.canary(t, sources, blocks, control)
            (control / 'clock.txt').write_text('sampled_profile_events=1\n')
            with self.assertRaisesRegex(ValueError, 'Control ETL was not PMU-only'):
                verify_canary(root)
            (control / 'clock.txt').write_text('sampled_profile_events=0\n')
            with self.assertRaises(FileNotFoundError):
                verify_canary(root)
            retry.mkdir()
            windows.canary(t, sources, blocks, retry)
            windows.write(retry / 'caller-stacks.tsv', stacks[:1])
            with self.assertRaisesRegex(ValueError, 'missing targeted canary stacks'):
                verify_canary(root)
            windows.write(retry / 'caller-stacks.tsv', stacks)
            verify_canary(root)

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

    def test_attribution_counts_only_full_subcall_intervals(self):
        ops = [dict(call=1, start_utc='1970-01-01T00:00:00.010Z', wall_ns=10_000_000),
               dict(call=2, start_utc='1970-01-01T00:00:00.025Z', wall_ns=500_000)]
        add_operation_counts(ops, {1: [(10_500_000, 12_000_000, 900, 600), (13_000_000, 18_000_000, 1200, 400)],
                                   2: [(25_000_000, 25_200_000, 90, 60)]})
        self.assertEqual((ops[0]['complete_intervals'], ops[0]['subcall_edges_in_build_ledger'],
                          ops[0]['covered_instructions'], ops[0]['covered_ns']), (1, 1, 1200, 5_000_000))
        self.assertIsNone(ops[1]['cpi'])
        self.assertIsNone(ops[1]['covered_instructions'])

    def test_guard_excludes_disputed_slice_without_discarding_stable_interior(self):
        t, sources, _ = self.fixture()
        t.runs[41] = [Run(13, 41, n, n+10, (5, 10), (505, 310)) for n in (110, 150)]
        row, entries = windows.measure(t, sources, 41, 100, 200, 'build', alternate=[(101, 201)], margin=10)
        self.assertEqual([r['reason'] for r in entries], ['boundary', 'accepted'])
        self.assertEqual((row['accepted'], row['instructions'], row['cycles']), (1, 500, 300))
        with self.assertRaisesRegex(ValueError, 'clock disagreement'):
            windows.measure(t, sources, 41, 100, 200, 'build', alternate=[(112, 212)], margin=10)

    def test_code_map_rejects_reuse_unloads_other_pid_and_truncation(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            clocks = ['ready', 'before-build', 'after-build', 'before-build', 'after-build']
            def stamp(n):
                return f'1970-01-01T00:00:00.{n:09d}Z'
            (p / 'jit-clock.tsv').write_text('pid\tos_tid\tboundary\tnative_ns\tbefore_utc\tafter_utc\n' +
                ''.join(f'8\t9\t{s}\t{n}\t{stamp(n)}\t{stamp(n)}\n' for s, n in zip(clocks, (1, 10, 30, 40, 60))))
            calls = [dict(os_tid='9', start_utc=stamp(n), end_utc=stamp(n+10)) for n in (15, 45)]
            src = p / 'jit-map.tsv'
            content = ('native_ns\tpid\tevent\taddress_hex\tsize\tmethod_id_hex\tsymbol\n'
                       '3\t8\tload\t4000\t12\t1\tM\n4\t8\tload\t4000\t12\t1\tM\n'
                       '6\t8\tload\t5000\t8\t2\tN\n25\t8\tunload\t4000\t0\t1\t\n')
            end = '80\t8\tend\t0\t0\t0\t\n'
            src.write_text(content+end)
            m = CodeMap(p, 8, calls)
            self.assertEqual(m.lookup(0x4004, 20, 1), 'load:M')
            self.assertEqual(m.lookup(0x4004, 25, 1), 'outside confirmed lifetime')
            self.assertFalse(m.lookup(0x400c, 20, 0))
            src.write_text(content + '50\t8\tload\t4000\t12\t3\tX\n' + end)
            self.assertEqual(CodeMap(p, 8, calls).lookup(0x4004, 20, 0), 'reused/overlap')
            for bad in (content, content+end.replace('\t8\t', '\t7\t')):
                src.write_text(bad)
                with self.assertRaises(ValueError):
                    CodeMap(p, 8, calls)


class InstrumentsTests(unittest.TestCase):
    def test_paired_jdk_accepts_empty_property_but_still_checks_every_pin(self):
        pin = {'runtime': '25.0.5.0.2+1-LTS', 'macos-aarch64.tar.gz': 'archive-digest'}
        text = ('Property settings:\n    file.encoding = UTF-8\n    file.separator = /\n'
                '    ftp.nonProxyHosts = localhost\n    http.nonProxyHosts = localhost\n'
                '    java.class.path = \n    java.library.path = /a\n        /b\n'
                f"    java.runtime.version = {pin['runtime']}\n    java.vendor = Microsoft\n"
                '    os.arch = aarch64\nopenjdk version "25.0.5"')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jdk = root / ('jdk-' + pin['runtime'])
            jdk.mkdir()
            (jdk / '.hobl-sha256').write_text(pin['macos-aarch64.tar.gz'])
            with patch.object(runner, 'output', return_value=text):
                self.assertEqual(runner.paired_jdk(root, pin, False), jdk)
            for value in (pin['runtime'], 'Microsoft', 'aarch64'):
                with self.subTest(value=value), patch.object(runner, 'output', return_value=text.replace(value, '')), \
                     self.assertRaisesRegex(RuntimeError, 'Wrong paired JDK'):
                    runner.paired_jdk(root, pin, False)

    def test_time_profile_uses_target_kernel_tid_clock_margin_and_xml_refs(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / 'toc').write_text('<toc><start-date>1970-01-01T00:00:00Z</start-date></toc>')
            (p / 'profile').write_text('<data><row><sample-time>100000</sample-time><thread id="1">'
                '<tid>7</tid><process id="2"><pid>9</pid></process></thread><backtrace id="3">'
                '<frame addr="0x1abc" name="leaf"/></backtrace></row>'
                '<row><sample-time>3000000</sample-time><thread ref="1"/><backtrace ref="3"/></row>'
                '<row><sample-time>4000000</sample-time><thread><tid>8</tid><process ref="2"/></thread>'
                '<backtrace ref="3"/></row></data>')
            w = dict(call=1, pid='9', kernel_tid='7', start_utc='1970-01-01T00:00:00Z',
                     end_utc='1970-01-01T00:00:00.006Z')
            self.assertEqual(list(mac_samples(p/'profile', p/'toc', [w])), [(1, 3_000_000, [(0x1abc, 'leaf')])])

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
            w['span_id'] = '12'
            pmu.counter_windows(xml, 0, [w], root / 'out.tsv', root / 'ledger.tsv')
            self.assertEqual((w['cycles'], w['instructions'], w['covered_ns'], w['boundary_intervals']),
                             (200, 100, 3000000, 1))
            self.assertEqual((root / 'ledger.tsv').read_text().splitlines()[1:],
                             ['9\t40\t12\t0\t5000000\t8000000\t100\t200'])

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
