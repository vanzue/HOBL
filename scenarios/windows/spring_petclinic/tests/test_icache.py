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
    core.app_scenario.Scenario = type('Scenario', (), {'setUp': lambda self: None, 'trace_providers': ''})
    params = types.ModuleType('core.parameters')
    params.Params = Mock()
    spec = importlib.util.spec_from_file_location(path.stem, path)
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
        self.scenario.dut_data_path = r'X:\hobl_data'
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

    def test_default_jvm_keeps_windows_controls_without_arm_a_tuning(self):
        self.values.update(default_jvm='1', loops='2')
        self.scenario._check_remote_file_exists.return_value = True
        self.scenario.setUp()
        self.scenario.runTest()
        uploads = {ntpath.basename(c.args[0]) for c in self.scenario._upload.call_args_list}
        self.assertEqual(uploads, {'spring_petclinic_run.ps1', 'spring_petclinic_volume.ps1',
                                   'mvnw_fast.cmd', 'PetClinicBaseline.java'})
        self.assertEqual(self.scenario._call.call_count, 2)
        for i, call in enumerate(self.scenario._call.call_args_list, 1):
            command = call.args[0][1]
            self.assertIn(f'-defaultJvmLoop {i}', command)
            for flag in ('-NoProfile', '-mvnwFast', '-foreground'):
                self.assertIn(flag, command.split())
            self.assertNotIn('-icacheArm', command)
            self.assertNotIn('-javaToolOptions', command)

    def test_default_jvm_refuses_tuning_before_touching_the_dut(self):
        for key, value in [('icache_arm', 'A'), ('icache_arm', 'D'), ('java_tool_options', '-XX:+UseSerialGC'),
                           ('cpu_affinity', '1'), ('defender_exclude', 'true')]:
            with self.subTest(key=key), patch.dict(self.values, {'default_jvm': '1', key: value}):
                with self.assertRaisesRegex(ValueError, 'default_jvm'):
                    self.scenario.setUp()
        self.scenario._upload.assert_not_called()
        self.scenario._call.assert_not_called()

    def test_default_jvm_does_not_score_a_traced_run(self):
        self.values.update(default_jvm='1')
        self.scenario.setUp()
        self.scenario.trace_providers = 'petclinic_arm64_full_diag.wprp'
        with self.assertRaisesRegex(ValueError, 'trace collection'):
            self.scenario.runTest()
        self.scenario._call.assert_not_called()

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


class MacBaselineTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).parents[3] / 'macos' / 'mac_spring_petclinic' / 'mac_spring_petclinic.py'
        module = load_scenario(path)
        self.values = {'platform': 'macos', 'default_jvm': '1', 'loops': '2'}
        module.Params.get.side_effect = lambda section, key: self.values.get(key, '')
        self.scenario = module.MacSpringPetClinic()
        self.scenario.dut_exec_path = '/Users/Shared/hobl_bin'
        self.scenario.dut_data_path = '/Users/Shared/hobl_data'
        self.scenario.result_dir = 'results'
        self.scenario.checkPrepStatus = Mock(return_value=False)
        self.scenario.createPrepStatusControlFile = Mock()
        self.scenario._check_remote_file_exists = Mock(return_value=True)
        self.scenario._remote_make_dir = Mock()
        self.scenario._copy_data_from_remote = Mock()
        self.scenario._upload = Mock()
        self.scenario._call = Mock()

    def test_legacy_marker_cannot_skip_default_jvm_prep(self):
        legacy = self.scenario.module + self.scenario.prep_version
        self.scenario.checkPrepStatus.side_effect = lambda markers: markers != [legacy]
        self.scenario.setUp()
        command = self.scenario._call.call_args.args[0][1]
        self.assertIn('_prep.sh --default-jvm', command)
        self.assertNotIn('_resources/', command)
        marker = self.scenario.createPrepStatusControlFile.call_args.args[0]
        self.scenario.checkPrepStatus.assert_called_once_with([self.scenario.module + marker])

    def test_cache_hit_refreshes_files_without_replacing_prepared_directory(self):
        self.scenario.setUp()
        self.scenario.runTest()
        uploads = self.scenario._upload.call_args_list
        self.assertEqual({ntpath.basename(c.args[0]) for c in uploads},
                         {'mac_spring_petclinic_run.sh', 'mac_spring_petclinic_default_jvm.sh', 'PetClinicBaseline.java'})
        self.assertTrue(all(c.kwargs['check_modified'] is False for c in uploads))
        self.assertEqual(self.scenario._call.call_count, 2)
        for i, call in enumerate(self.scenario._call.call_args_list, 1):
            self.assertEqual(call.args[0], ['zsh', f'-f {self.scenario.target}/mac_spring_petclinic_run.sh --default-jvm {i}'])

    def test_default_jvm_refuses_explicit_options(self):
        self.values.update(java_tool_options='-XX:CICompilerCount=2')
        with self.assertRaisesRegex(ValueError, 'default_jvm'):
            self.scenario.setUp()
        self.scenario._upload.assert_not_called()

    def test_successful_legacy_runner_cannot_pass_without_new_round_evidence(self):
        self.scenario.setUp()
        self.scenario._check_remote_file_exists.side_effect = lambda path, **kwargs: 'default-jvm-1/' in path
        with self.assertRaisesRegex(RuntimeError, 'default-jvm-2/phase-times.tsv'):
            self.scenario.runTest()
