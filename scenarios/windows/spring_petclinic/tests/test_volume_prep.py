import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


class VolumePrepTests(unittest.TestCase):
    def _make_scenario(self, **overrides):
        fw = SimpleNamespace(Scenario=type('Scenario', (), {'setUp': lambda self: None}))
        values = dict(platform='Windows', loops='1', workspace_drive='e:', workspace_filesystem='ReFS', foreground='false', high_qos='false')
        values.update(overrides)
        params = Mock(get=lambda module, key: values[key])
        modules = {'core': SimpleNamespace(app_scenario=fw), 'core.app_scenario': fw,
                   'core.parameters': SimpleNamespace(Params=params)}
        with patch.dict(sys.modules, modules):
            SpringPetClinic = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'spring_petclinic.py'),
                                            run_name='spring_petclinic')['SpringPetClinic']
        s = SpringPetClinic.__new__(SpringPetClinic)
        s.dut_exec_path, s.result_dir, s.prep_status_enable = 'bin', 'results', True
        self.volume = '00000000-0000-0000-0000-000000000001'
        s._call = Mock(side_effect=lambda cmd, **kw: '\\\\?\\Volume{' + self.volume + '}\\'
                       if '-Command' in cmd[1] else '')
        self.prepared = set()
        s.checkPrepStatus = lambda keys: keys[0] not in self.prepared
        s.createPrepStatusControlFile = lambda suffix: self.prepared.add(s.module + suffix)
        s._check_remote_file_exists = Mock(return_value=True)
        s._copy_data_from_remote = Mock()
        s._upload = Mock()
        return s

    def setUp(self):
        self.scenario = self._make_scenario()

    def test_default_uses_original_drive_without_volume_probe(self):
        s = self._make_scenario(workspace_drive='', workspace_filesystem='')
        s.setUp()
        self.assertEqual(s.drive_arg, '')
        self.assertEqual(s._call.call_count, 1)
        self.assertNotIn('-workspaceDrive', s._call.call_args[0][0][1])
        self.assertIn(s.module + s.prep_version, self.prepared)

    def test_filesystem_without_drive_is_rejected(self):
        s = self._make_scenario(workspace_drive='', workspace_filesystem='ReFS')
        with self.assertRaisesRegex(ValueError, 'workspace_filesystem requires workspace_drive'):
            s.setUp()

    def test_reuse_requires_same_volume_and_receipt(self):
        s = self.scenario
        prep_uploads = lambda: sum(1 for c in s._upload.call_args_list if c[0][1] == s.dut_exec_path)
        s.setUp()
        s.setUp()
        self.assertEqual(prep_uploads(), 1)
        self.volume = '00000000-0000-0000-0000-000000000002'
        s.setUp()
        self.assertEqual(prep_uploads(), 2)
        self.assertIn(self.volume, s.drive_arg)
        self.assertIn('-expectedFileSystem REFS', s.drive_arg)
        s._check_remote_file_exists.side_effect = [False, True]
        s.setUp()
        self.assertEqual(prep_uploads(), 3)

    def test_foreground_and_high_qos_flags(self):
        s_default = self._make_scenario(workspace_drive='', workspace_filesystem='')
        s_default.setUp()
        s_default.runTest()
        self.assertEqual(s_default.fg_arg, '')
        self.assertEqual(s_default.qos_arg, '')
        self.assertNotIn('-foreground', s_default._call.call_args[0][0][1])
        self.assertNotIn('-highQos', s_default._call.call_args[0][0][1])

        s_qos = self._make_scenario(workspace_drive='', workspace_filesystem='', high_qos='true')
        s_qos.setUp()
        s_qos.runTest()
        self.assertEqual(s_qos.qos_arg, ' -highQos:$true')
        self.assertIn('-highQos:$true', s_qos._call.call_args[0][0][1])
        self.assertNotIn('-foreground', s_qos._call.call_args[0][0][1])

        s_fg = self._make_scenario(workspace_drive='', workspace_filesystem='', foreground='true')
        s_fg.setUp()
        s_fg.runTest()
        self.assertEqual(s_fg.fg_arg, ' -foreground:$true')
        self.assertIn('-foreground:$true', s_fg._call.call_args[0][0][1])

    def test_unsuccessful_prep_not_cached(self):
        self.scenario._check_remote_file_exists.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'Missing PetClinic prep receipt'):
            self.scenario.setUp()
        self.assertFalse(self.prepared)

    def test_prep_uses_exit_status_not_exception_text(self):
        def call(command, **options):
            if '-Command' in command[1]:
                return '\\\\?\\Volume{' + self.volume + '}\\'
            self.assertFalse(options.get('fail_on_exception', True))
            self.assertEqual(options.get('expected_exit_code'), '0')
            return 'java.lang.RuntimeException: Expected\nBUILD SUCCESS'

        self.scenario._call.side_effect = call
        self.scenario.setUp()
        self.assertTrue(self.prepared)

    def test_prep_rpc_failure_never_commits_marker(self):
        self.scenario._call.side_effect = ['\\\\?\\Volume{' + self.volume + '}\\', RuntimeError('exit code 1')]
        with self.assertRaisesRegex(RuntimeError, 'exit code 1'):
            self.scenario.setUp()
        self.assertFalse(self.prepared)
