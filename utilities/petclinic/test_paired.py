import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


path = (Path(__file__).resolve().parents[2] / 'scenarios/macos/mac_spring_petclinic/'
        'mac_spring_petclinic_resources/petclinic_instruments.py')
spec = importlib.util.spec_from_file_location('instruments', path)
instruments = importlib.util.module_from_spec(spec)
spec.loader.exec_module(instruments)


class InstrumentsTests(unittest.TestCase):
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
