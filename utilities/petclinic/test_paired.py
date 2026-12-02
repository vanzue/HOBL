import importlib.util
from pathlib import Path
import subprocess
import tempfile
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
