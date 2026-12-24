# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch


def scenario(value, *, cold=False, verify='0', drive='', found='D:', stage='STAGED D:', staged=True,
             change='off', loops='2'):
    core, app, params = (ModuleType(name) for name in ('core', 'core.app_scenario', 'core.parameters'))
    core.app_scenario = app
    app.Scenario = type('Scenario', (), {'setUp': lambda self: None})
    params.Params = Mock()
    params.Params.get.side_effect = lambda _, key: {
        'platform': 'windows', 'loops': loops, 'foreground': value, 'verify_cases': verify,
        'workload_drive': drive, 'paired_change': change}[key]
    source = Path(__file__).resolve().parents[1] / 'spring_petclinic.py'
    spec = importlib.util.spec_from_file_location('spring_petclinic', source)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {x.__name__: x for x in (core, app, params)}):
        spec.loader.exec_module(module)
    obj = module.SpringPetClinic()
    obj.dut_exec_path = r'C:\hobl_bin'
    obj.result_dir = 'results'
    obj.checkPrepStatus = Mock(return_value=cold)
    obj.createPrepStatusControlFile = Mock()
    obj._upload = Mock()
    obj._copy_data_from_remote = Mock()
    obj._remote_make_dir = Mock()
    obj._check_remote_file_exists = Mock(return_value=staged)
    obj._call = Mock()
    if drive:
        obj._call.side_effect = [found, stage]
    obj.setUp()
    return obj


class ForegroundTests(unittest.TestCase):
    def test_devdrive_isolated_cache_and_background(self):
        for cold, staged in ((True, False), (False, False), (False, True)):
            obj = scenario('0', cold=cold, staged=staged, drive='devdrive', verify='1')
            obj.checkPrepStatus.assert_called_once_with(['spring_petclinic9_drive_D_verified'])
            if cold or not staged:
                obj.createPrepStatusControlFile.assert_called_once_with('9_drive_D_verified')
            else:
                obj.createPrepStatusControlFile.assert_not_called()
            obj._call.side_effect = ['CASES VALID S1', 'CASES VALID S2']
            obj.runTest()
            for call in obj._call.call_args_list[-2:]:
                self.assertIn('spring_petclinic_run.ps1', call.args[0][1])
                self.assertTrue(call.args[0][1].endswith('-WorkloadDrive D:'))

    def test_devdrive_rejects_missing_ambiguous_or_failed_staging(self):
        for bad in ('', 'D:\\foo', 'D:\nE:', None):
            with self.assertRaises(RuntimeError):
                scenario('0', drive='devdrive', found=bad)
        with self.assertRaises(RuntimeError):
            scenario('0', cold=True, drive='devdrive', stage='')

    def test_balanced_independent_pairs(self):
        for mode in ('wrapper', 'realpath'):
            obj = scenario('1', drive='devdrive', verify='1', change=mode, loops='5')
            order = 'ABABBAABBA'
            obj._call.side_effect = [f'CASES VALID S{i}\nFOREGROUND VALID loop={i}\nPAIR VALID {mode} {i} {arm}'
                                     for i, arm in enumerate(order, 1)]
            obj.runTest()
            for i, arm in enumerate(order, 1):
                cmd = obj._call.call_args_list[i].args[0][1]
                self.assertIn(f'-loop {i} -evidenceLoop {i} -experiment {mode} -arm {arm} ', cmd)
                self.assertTrue(cmd.endswith('-WorkloadDrive D:'))
            obj._call.side_effect = ['CASES VALID S1\nFOREGROUND VALID loop=1']
            with self.assertRaisesRegex(RuntimeError, 'verified arm'):
                obj.runTest()
        for bad in ('wrapper+realpath', 'unknown'):
            with self.assertRaises(ValueError):
                scenario('1', drive='devdrive', verify='1', change=bad, loops='5')
        with self.assertRaises(ValueError):
            scenario('0', drive='devdrive', verify='1', change='wrapper', loops='5')

    def test_combined_has_one_warmup_and_six_balanced_triplets(self):
        from itertools import permutations
        obj = scenario('1', drive='devdrive', verify='1', change='combined', loops='7')
        self.assertTrue({'CheckRealPath.java', 'PetClinicCacheHit.cmd', 'PetClinicPair.ps1'} <=
                        {Path(c.args[0]).name for c in obj._upload.call_args_list})
        order = 'ABC' + 'ABCBCACABCBAACBBAC'
        self.assertEqual({order[i:i+3] for i in range(3, len(order), 3)},
                         {''.join(p) for p in permutations('ABC')})
        obj._call.side_effect = [f'CASES VALID S{i}\nFOREGROUND VALID loop={i}\nPAIR VALID combined {i} {arm}'
                                 for i, arm in enumerate(order, 1)]
        obj.runTest()
        self.assertEqual(obj._call.call_count, 22)  # includes the drive query
        for i, arm in enumerate(order, 1):
            self.assertIn(f'-loop {i} -evidenceLoop {i} -experiment combined -arm {arm} ',
                          obj._call.call_args_list[i].args[0][1])
        with self.assertRaises(ValueError):
            scenario('1', drive='devdrive', verify='1', change='combined', loops='5')

    def test_rebuilt_runtime_blocks(self):
        from itertools import permutations
        with patch('os.path.isfile', return_value=True):
            obj = scenario('1', drive='devdrive', verify='1', change='rebuilt', loops='7', stage='CDS IMAGES READY')
        files = {Path(c.args[0]).name for c in obj._upload.call_args_list}
        self.assertTrue({'PetClinicImages.ps1', 'cds25-images.json', 'cds25-A.zip', 'cds25-B.zip',
                         'CheckRealPath.java', 'PetClinicCacheHit.cmd'} <= files)
        order = 'RAB' + 'RAB' + 'ABR' + 'BRA' + 'BAR' + 'RBA' + 'ARB'
        self.assertEqual({order[i:i+3] for i in range(3, len(order), 3)},
                         {''.join(p) for p in permutations('RAB')})
        obj._call.side_effect = [f'CASES VALID S{i}\nFOREGROUND VALID loop={i}\nPAIR VALID rebuilt {i} {arm}'
                                 for i, arm in enumerate(order, 1)]
        obj.runTest()
        self.assertEqual(obj._call.call_count, 23)  # drive query, image staging and 21 runs
        for i, arm in enumerate(order, 1):
            self.assertIn(f'-loop {i} -evidenceLoop {i} -experiment rebuilt -arm {arm} ',
                          obj._call.call_args_list[i+1].args[0][1])
        with patch('os.path.isfile', return_value=True), self.assertRaises(RuntimeError):
            scenario('1', drive='devdrive', verify='1', change='rebuilt', loops='7', stage='')
        with patch('os.path.isfile', return_value=False), self.assertRaises(RuntimeError):
            scenario('1', drive='devdrive', verify='1', change='rebuilt', loops='7')

    def test_default_launch(self):
        obj = scenario('0')
        obj.runTest()
        obj._upload.assert_not_called()
        self.assertEqual(obj._call.call_count, 2)
        for call in obj._call.call_args_list:
            self.assertIn('spring_petclinic_run.ps1 -startTime ', call.args[0][1])

    def test_cached_foreground_refreshes_scripts_and_checks_each_loop(self):
        obj = scenario('true')
        self.assertEqual({Path(c.args[0]).name for c in obj._upload.call_args_list},
                         {'spring_petclinic_run.ps1', 'spring_petclinic_foreground.ps1', 'PetClinicForeground.cs'})
        obj.createPrepStatusControlFile.assert_not_called()
        obj._call.side_effect = ['FOREGROUND VALID loop=1\r\n', 'FOREGROUND VALID loop=2\n']
        obj.runTest()
        for loop, call in enumerate(obj._call.call_args_list, 1):
            self.assertIn(f'foreground.ps1" -loop {loop} ', call.args[0][1])

    def test_cold_prep_and_invalid_settings(self):
        obj = scenario('1', cold=True)
        obj.createPrepStatusControlFile.assert_called_once_with(obj.prep_version)
        self.assertIn('spring_petclinic_prep.ps1', obj._call.call_args.args[0][1])
        with self.assertRaises(ValueError):
            scenario('maybe')

    def test_evidence_on_both_arms(self):
        for enabled in ('0', '1'):
            obj = scenario(enabled, verify='1')
            obj._call.side_effect = [f'CASES VALID S{i}\nFOREGROUND VALID loop={i}' for i in (1, 2)]
            obj.runTest()
            self.assertIn('-evidenceLoop 2 ', obj._call.call_args.args[0][1])
            obj._call.side_effect = ['FOREGROUND VALID loop=1']
            with self.assertRaisesRegex(RuntimeError, 'test evidence'):
                obj.runTest()

    def test_missing_or_wrong_receipt_fails_without_fallback(self):
        for response in (None, '', 'FOREGROUND VALID loop=10', 'FOREGROUND VALID loop=2'):
            obj = scenario('1')
            obj._call.return_value = response
            with self.assertRaisesRegex(RuntimeError, 'loop 1'):
                obj.runTest()
            obj._call.assert_called_once()
