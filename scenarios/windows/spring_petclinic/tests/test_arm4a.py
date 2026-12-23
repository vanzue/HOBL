# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


class PowerToolTests(unittest.TestCase):
    def tool(self, **overrides):
        module = 'ppm_core_parking_epp_sched'
        options = {'tools': 'power_mode ' + module, 'mode': 'best performance', **overrides}
        params = Mock(get=lambda section, key: options[key])
        params.setDefault.side_effect = lambda section, key, value, **kw: options.setdefault(key, value)
        modules = {'core': SimpleNamespace(), 'core.app_scenario': SimpleNamespace(Scenario=object),
                   'core.parameters': SimpleNamespace(Params=params)}
        with patch.dict(sys.modules, modules):
            path = Path(__file__).resolve().parents[4] / 'tools' / (module + '.py')
            tool = runpy.run_path(str(path), run_name=module)['Tool']()
        tool.platform = 'Windows'
        tool.dut_exec_path = r'C:\hobl_bin'
        tool._upload = Mock()
        tool._call = Mock()
        tool.error_fail = Mock(side_effect=ValueError('invalid options'))
        return tool

    def test_default_preserves_legacy_command(self):
        t = self.tool()
        t.initCallback(None)
        t.testBeginCallback()
        self.assertIn(r'\ppm_core_parking_epp_sched.ps1" -Action Apply -CpMinCores 100 -Epp 0 -SchedPolicy 2',
                      t._call.call_args.args[0][1])

    def test_opt_in_selects_apply_restore_and_fresh_cleanup(self):
        t = self.tool(arm4a='1')
        t.initCallback(None)
        t._upload.assert_called_once_with(r'utilities\open_source\ppm_arm4a.ps1', t.dut_exec_path, check_modified=False)
        t._call.side_effect = ['PPM ARM4A APPLIED: verified', 'PPM ARM4A RESTORED: verified']
        t.testBeginCallback()
        t.testEndCallback()
        self.assertEqual(t._call.call_count, 2)
        for call, action in zip(t._call.call_args_list, ['Apply', 'Finish']):
            self.assertTrue(call.args[0][1].endswith(r'\ppm_arm4a.ps1" -Action ' + action))
        fresh = self.tool(arm4a='1')
        fresh.cleanup()
        self.assertIn("ppm_arm4a.ps1' -Action Restore", fresh._call.call_args.args[0][1])

    def test_recovery_is_explicit_and_verified_before_run(self):
        tool = self.tool(recover_22440='1')
        with self.assertRaises(ValueError):
            tool.initCallback(None)
        tool._upload.assert_not_called()
        for valid in (False, True):
            t = self.tool(arm4a='1', recover_22440='1')
            t.initCallback(Mock(result_dir='dest', dut_data_path='source'))
            t._call.return_value = ('PPM ARM4A RECOVERED 22440: ok\n' if valid else '') + 'PPM ARM4A APPLIED: ok'
            if valid:
                t.testBeginCallback()
            else:
                with self.assertRaises(ValueError):
                    t.testBeginCallback()
            self.assertTrue(t._call.call_args.args[0][1].endswith('-Action Apply -Recover22440'))
            t.cleanup()
            self.assertTrue(t._call.call_args.args[0][1].endswith('-Action Restore'))

    def test_failed_apply_recovers_only_ppm_data_without_masking_failure(self):
        for copy_error in (None, OSError('copy failed')):
            t = self.tool(arm4a='1')
            scenario = SimpleNamespace(dut_data_path=r'C:\hobl_data', result_dir=r'D:\run',
                                       _copy_data_from_remote=Mock(side_effect=copy_error))
            t.initCallback(scenario)
            t._call.side_effect = ValueError('failed apply')
            with patch('logging.exception') as log, self.assertRaisesRegex(ValueError, 'failed apply'):
                t.testBeginCallback()
            scenario._copy_data_from_remote.assert_called_once_with(
                r'D:\run\ppm_arm4a_failure', source=r'C:\hobl_data\ppm_core_parking_epp_sched')
            self.assertEqual(log.called, copy_error is not None)
            self.assertFalse(t._applied)

    def test_missing_confirmation_fails_and_cleanup_requests_restore(self):
        for begin, end in [('', ''), ('PPM ARM4A APPLIED: verified', '')]:
            t = self.tool(arm4a='1')
            t.initCallback(Mock(result_dir='dest', dut_data_path='source'))
            t._call.side_effect = [begin, end, '']
            with self.assertRaises(ValueError):
                t.testBeginCallback()
                t.testEndCallback()
            t.cleanup()
            self.assertTrue(t._call.call_args.args[0][1].endswith(' -Action Restore'))

    def test_conflicting_values_do_not_reach_dut(self):
        for opts in ({'arm4a': '2'}, {'epp': '33'}, {'cp_min_cores': '46'}, {'sched_policy': '1'},
                     {'tools': 'ppm_core_parking_epp_sched'}, {'mode': 'recommended/balanced'}):
            with self.subTest(opts=opts):
                t = self.tool(**{'arm4a': '1', **opts})
                with self.assertRaises(ValueError):
                    t.initCallback(None)
                t._upload.assert_not_called()
                t._call.assert_not_called()
