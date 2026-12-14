# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import base64
import importlib.util
import ntpath
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch


def load_scenario(path):
    core = types.ModuleType('core')
    core.app_scenario = types.ModuleType('core.app_scenario')
    core.app_scenario.Scenario = type('Scenario', (), {'setUp': lambda self: None})
    params = types.ModuleType('core.parameters')
    params.Params = Mock()
    spec = importlib.util.spec_from_file_location('spring_petclinic', path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'core': core, 'core.app_scenario': core.app_scenario, 'core.parameters': params}):
        spec.loader.exec_module(module)
    return module


class ICacheTests(unittest.TestCase):
    def setUp(self):
        module = load_scenario(Path(__file__).parents[1] / 'spring_petclinic.py')
        self.values = {'workspace_drive': 'E', 'platform': 'Windows', 'loops': '1'}
        module.Params.get.side_effect = lambda section, key: self.values.get(key, '')
        self.scenario = module.SpringPetClinic()
        self.scenario.dut_exec_path = r'X:\hobl_bin'
        self.scenario.checkPrepStatus = Mock(return_value=False)
        self.scenario._check_remote_file_exists = Mock(return_value=False)
        self.scenario._upload = Mock()
        self.scenario._call = Mock()

    def test_normal_scenario_needs_no_jdk_artifacts(self):
        self.scenario.setUp()
        self.scenario.runTest()
        self.scenario._upload.assert_not_called()
        self.assertNotIn('-icacheArm', self.scenario._call.call_args.args[0][1])
        self.assertNotIn('-foreground', self.scenario._call.call_args.args[0][1])

    def test_all_arms_require_foreground_even_without_profile_opt_in(self):
        self.scenario._check_remote_file_exists.return_value = True
        for arm in 'ABCD':
            with self.subTest(arm=arm):
                self.values.update(icache_arm=arm, foreground='false')
                self.scenario.setUp()
                self.scenario.runTest()
                self.assertIn('-foreground', self.scenario._call.call_args.args[0][1].split())

    def test_arm_selection_with_cached_prep_and_foreground(self):
        self.values.update(foreground='true', cpu_affinity='1')
        for arm, archive, flag in [('A', None, ''), ('B', 'jdk-original.zip', ''),
                                   ('C', 'jdk-batch.zip', '-'), ('D', 'jdk-batch.zip', '+')]:
            with self.subTest(arm=arm), patch.object(Path, 'is_file', return_value=True):
                self.scenario._upload.reset_mock()
                self.values['icache_arm'] = arm
                self.scenario.setUp()
                self.scenario.runTest()
                uploaded = [ntpath.basename(c.args[0]) for c in self.scenario._upload.call_args_list]
                self.assertEqual([n for n in uploaded if n.endswith('.zip')], [archive] if archive else [])
                command = self.scenario._call.call_args.args[0][1]
                self.assertIn(f'-icacheArm {arm}', command)
                self.assertIn('-foreground', command)
                encoded = command.split('-javaToolOptionsB64 ')[1].split()[0]
                options = base64.b64decode(encoded).decode()
                if flag:
                    self.assertIn(f'-XX:{flag}BatchNMethodICacheFlushes', options)
                else:
                    self.assertNotIn('BatchNMethodICacheFlushes', options)

    def test_invalid_or_conflicting_selection_fails_before_upload(self):
        for arm, options in [('AB', ''), ('C', '-XX:+BatchNMethodICacheFlushes')]:
            self.values.update(icache_arm=arm, java_tool_options=options)
            with self.assertRaises(ValueError):
                self.scenario.setUp()
        self.scenario._upload.assert_not_called()

    def test_installed_batch_jdk_is_reused_but_helper_is_refreshed(self):
        self.values.update(icache_arm='D')
        self.scenario._check_remote_file_exists.return_value = True
        self.scenario.setUp()
        uploaded = [ntpath.basename(c.args[0]) for c in self.scenario._upload.call_args_list]
        self.assertEqual(uploaded, ['spring_petclinic_icache.ps1', 'spring_petclinic_run.ps1'])
