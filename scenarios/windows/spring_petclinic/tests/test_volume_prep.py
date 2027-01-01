import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


class VolumePrepTests(unittest.TestCase):
    def _make_scenario(self, **overrides):
        fw = SimpleNamespace(Scenario=type('Scenario', (), {'setUp': lambda self: None}))
        values = dict(platform='Windows', loops='1', foreground='0', workspace_drive='e:', workspace_filesystem='ReFS',
                      paired_ac='0', concurrency_trace='0', paired_pmu='0', core_freq_unlock='0', affinity_mask='', thread_pin='',
                      trace_filemode='1', arm4a='0', h1='off', recover_22440='0', branchfetch_q0='0', datarefill_q0='0',
                      stall4_q0='0', backendsplit_q0='0', order_cross='0', j4_q0='0', j4_order='0',
                      maven_abc_q0='0', maven_abc_score='0', dut_name='TEST-N1X')
        values.update(overrides)
        params = Mock(get=lambda module, key: values[key])
        self.providers = {'trace_providers': 'power_light.wprp'}
        params.getCalculated.side_effect = self.providers.get
        params.setCalculated.side_effect = self.providers.__setitem__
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
        s._remote_make_dir = Mock()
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
        s.runTest()
        self.assertIn('spring_petclinic_run.ps1 -startTime', s._call.call_args[0][0][1])

    def test_foreground_refreshes_cached_runner_and_preserves_volume(self):
        s = self._make_scenario(foreground='true', loops='2')
        s.setUp()
        self.assertNotIn('foreground', s._call.call_args[0][0][1])
        s._upload.reset_mock()
        s.setUp()
        self.assertEqual({c.args[0].split('\\')[-1] for c in s._upload.call_args_list},
                         {'spring_petclinic_run.ps1', 'spring_petclinic_foreground.ps1', 'PetClinicForeground.cs'})
        s._call.reset_mock()
        s._call.side_effect = ['FOREGROUND VALID loop=1', 'FOREGROUND VALID loop=2']
        s.runTest()
        for i, call in enumerate(s._call.call_args_list, 1):
            self.assertIn(f'spring_petclinic_foreground.ps1" -loop {i} ', call.args[0][1])
            self.assertIn(f'-workspaceDrive E -expectedVolumeId {self.volume} -expectedFileSystem REFS',
                          call.args[0][1])

    def test_foreground_stops_on_missing_or_stale_confirmation(self):
        for reply in ('', 'FOREGROUND VALID loop=10', {'error': 'RPC failed'}):
            with self.subTest(reply=reply):
                s = self._make_scenario(foreground='1', loops='2')
                s.setUp()
                s._call = Mock(return_value=reply)
                with self.assertRaisesRegex(RuntimeError, 'Missing foreground confirmation for loop 1'):
                    s.runTest()
                s._call.assert_called_once()

    def test_invalid_foreground_is_not_a_background_run(self):
        with self.assertRaisesRegex(ValueError, 'foreground'):
            self._make_scenario(foreground='typo').setUp()

    def test_trace_uses_one_session_and_refreshes_cached_settings(self):
        s = self._make_scenario(foreground='1', concurrency_trace='1')
        s.checkPrepStatus = lambda keys: False

        def start(scenario):
            scenario.trace_providers = self.providers['trace_providers']
            scenario.trace_started = True

        with patch.object(type(s).__base__, 'setUp', start):
            s.setUp()
        self.assertEqual(s.trace_providers.split(), ['power_light.wprp', 'petclinic_arm64_concurrency.wprp'])
        self.assertEqual(self.providers['trace_providers'], 'power_light.wprp')
        self.assertTrue(any(c.args[0].endswith('concurrency.jfc') for c in s._upload.call_args_list))
        s._call = Mock(return_value='FOREGROUND VALID loop=1')
        s.runTest()
        self.assertIn('-loop 1 -concurrencyTrace 1', s._call.call_args.args[0][1])

    def test_trace_rejects_missing_foreground_file_mode_or_recorder(self):
        for options in ({}, {'foreground': '1', 'trace_filemode': '0'}):
            with self.assertRaisesRegex(ValueError, 'concurrency_trace'):
                self._make_scenario(concurrency_trace='1', **options).setUp()
        s = self._make_scenario(concurrency_trace='1', foreground='1')
        s.trace_started = False
        with self.assertRaisesRegex(RuntimeError, 'trace did not start'):
            s.setUp()
        self.assertEqual(self.providers['trace_providers'], 'power_light.wprp')

    def _paired(self, **overrides):
        args = dict(paired_ac='1', foreground='1', iterations='1', attempts='1', loops='5',
                    tools='power_mode ppm_core_parking_epp_sched', mode='best performance',
                    cp_min_cores='100', epp='0', sched_policy='2')
        args.update(overrides)
        s = self._make_scenario(**args)
        self.providers['trace_providers'] = ''
        s.checkPrepStatus = lambda keys: False
        return s

    def test_paired_scores_and_diagnostic_never_start_a_plan_trace(self):
        for trace, count in (('0', 5), ('1', 1)):
            with self.subTest(trace=trace):
                s = self._paired(loops=str(count), concurrency_trace=trace)
                with patch.object(type(s).__base__, 'setUp',
                                  lambda _: self.assertEqual(self.providers['trace_providers'], '')):
                    s.setUp()
                uploaded = {c.args[0].split('\\')[-1] for c in s._upload.call_args_list}
                self.assertIn('PetClinicEvidence.java', uploaded)
                for name in ('concurrency.jfc', 'petclinic_arm64_concurrency.wprp'):
                    self.assertEqual(name in uploaded, trace == '1')
                s._call = Mock(side_effect=[f'FOREGROUND VALID loop={n}' for n in range(1, count + 1)])
                s.runTest()
                self.assertEqual(s._call.call_count, count)
                for call in s._call.call_args_list:
                    self.assertIn('-pairedAC 1', call.args[0][1])
                    self.assertEqual('-concurrencyTrace 1' in call.args[0][1], trace == '1')

    def test_paired_diagnostic_two_loops_traces_only_second_loop(self):
        s = self._paired(loops='2', concurrency_trace='1')
        with patch.object(type(s).__base__, 'setUp',
                          lambda _: self.assertEqual(self.providers['trace_providers'], '')):
            s.setUp()
        s._call = Mock(side_effect=['FOREGROUND VALID loop=1', 'FOREGROUND VALID loop=2'])
        s.runTest()
        self.assertEqual(s._call.call_count, 2)
        loop1_cmd = s._call.call_args_list[0].args[0][1]
        loop2_cmd = s._call.call_args_list[1].args[0][1]
        self.assertIn('-loop 1 -pairedAC 1', loop1_cmd)
        self.assertNotIn('-concurrencyTrace 1', loop1_cmd)
        self.assertIn('-loop 2 -pairedAC 1 -concurrencyTrace 1', loop2_cmd)
        self.assertNotIn('-pairedPmu', loop2_cmd)

    def test_paired_pmu_preserves_pin_but_never_profiles_warmup(self):
        s = self._paired(loops='2', concurrency_trace='1', paired_pmu='1', thread_pin='19:0x783E0')
        s.setUp()
        s._call = Mock(side_effect=['FOREGROUND VALID loop=1', 'FOREGROUND VALID loop=2'])
        s.runTest()
        warm, measured = [c.args[0][1] for c in s._call.call_args_list]
        for cmd in (warm, measured):
            self.assertIn('-threadPin 19:0x783E0', cmd)
        self.assertNotIn('-concurrencyTrace', warm)
        self.assertNotIn('-pairedPmu', warm)
        self.assertIn('-concurrencyTrace 1 -pairedPmu 1', measured)

    def _abc(self, **overrides):
        settings = dict(maven_abc_q0='1', loops='3', workspace_drive='D', arm4a='1', trace_filemode='0')
        return self._paired(**{**settings, **overrides})

    def test_maven_abc_three_isolated_rounds_and_chain(self):
        s = self._abc()
        s.setUp()
        names = {c.args[0].split('\\')[-1] for c in s._upload.call_args_list}
        self.assertEqual(names, {'spring_petclinic_run.ps1', 'spring_petclinic_foreground.ps1',
                                 'PetClinicForeground.cs', 'spring_petclinic_volume.ps1',
                                 'PetClinicEvidence.java', 'MavenAbc.java', 'maven-abc.jfc'})
        receipts = [f'FOREGROUND VALID loop={i}\nMAVEN ABC VERIFIED L{i} {arm}' for i, arm in enumerate('ABC', 1)]
        s._call = Mock(side_effect=receipts)
        s.runTest()
        self.assertEqual(s._call.call_count, 3)
        for i, call in enumerate(s._call.call_args_list, 1):
            self.assertIn(f'-loop {i} -pairedAC 1 -mavenAbcQ0 1 ', call.args[0][1])
            self.assertNotIn('-concurrencyTrace', call.args[0][1])
        for bad in ('FOREGROUND VALID loop=2\nMAVEN ABC VERIFIED L2 C', 'MAVEN ABC VERIFIED L2 B', receipts[0]):
            s._copy_data_from_remote.reset_mock()
            s._call = Mock(side_effect=[receipts[0], bad])
            with self.assertRaisesRegex(RuntimeError, 'missing receipt'):
                s.runTest()
            self.assertEqual(s._call.call_count, 2)
            s._copy_data_from_remote.assert_called_once_with('results')

    def test_maven_abc_rejects_invalid_or_extra_work(self):
        for bad in (dict(loops='2'), dict(loops='4'), dict(maven_abc_q0='2'), dict(j4_order='1'), dict(j4_q0='1'),
                    dict(order_cross='1'), dict(h1='stateq'), dict(paired_ac='0'), dict(arm4a='0'),
                    dict(recover_22440='1'), dict(thread_pin='19:783E0'), dict(affinity_mask='1'),
                    dict(trace_filemode='1'), dict(concurrency_trace='1'), dict(paired_pmu='1'),
                    dict(stall4_q0='1'), dict(workspace_drive='E'), dict(workspace_filesystem='NTFS'),
                    dict(attempts='2'), dict(iterations='2'), dict(foreground='0')):
            s = self._abc(**bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                s.setUp()
            s._call.assert_not_called()
            s._upload.assert_not_called()
        for enabled in (True, False):
            s = self._abc()
            s.prep_status_enable = enabled
            s._check_remote_file_exists.return_value = False
            with self.assertRaisesRegex(RuntimeError, 'cached prep'):
                s.setUp()
            s._upload.assert_not_called()

    def test_abc_score_fixed_untraced_order_and_receipt(self):
        s = self._abc(maven_abc_q0='0', maven_abc_score='1', loops='19')
        s.setUp()
        self.assertEqual({c.args[0].split('\\')[-1] for c in s._upload.call_args_list},
                         {'spring_petclinic_run.ps1', 'spring_petclinic_foreground.ps1', 'PetClinicForeground.cs',
                          'spring_petclinic_volume.ps1', 'PetClinicEvidence.java', 'MavenAbc.java'})
        receipts = [f'FOREGROUND VALID loop={i+1}\nMAVEN SCORE VERIFIED M{i:02d} {arm}'
                    for i, arm in enumerate('AABCCABBCAACBBACCBA')]
        s._call = Mock(side_effect=receipts)
        s.runTest()
        self.assertEqual(s._call.call_count, 19)
        for i, call in enumerate(s._call.call_args_list, 1):
            self.assertIn(f'-loop {i} -pairedAC 1 -mavenAbcScore 1 ', call.args[0][1])
            self.assertNotIn('-concurrencyTrace', call.args[0][1])
        s._call = Mock(side_effect=receipts[:10] + [receipts[9]])
        with self.assertRaisesRegex(RuntimeError, 'missing receipt'):
            s.runTest()
        self.assertEqual(s._call.call_count, 11)
        s._copy_data_from_remote.assert_called_once_with('results')

    def test_abc_score_rejects_wrong_budget_or_overrides(self):
        options = dict(maven_abc_q0='0', maven_abc_score='1', loops='19')
        for bad in (dict(loops='3'), dict(loops='18'), dict(loops='20'), dict(maven_abc_q0='1'),
                    dict(maven_abc_score='2'), dict(j4_order='1'), dict(j4_q0='1'), dict(iterations='2'),
                    dict(attempts='2'), dict(foreground='0'), dict(arm4a='0'), dict(workspace_drive='E'),
                    dict(concurrency_trace='1'), dict(order_cross='1'), dict(thread_pin='19:783E0'),
                    dict(h1='score'), dict(trace_filemode='1'), dict(paired_ac='0')):
            s = self._abc(**{**options, **bad})
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                s.setUp()
            s._call.assert_not_called()
            s._upload.assert_not_called()
        s = self._abc(**options)
        s._check_remote_file_exists.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'cached prep'):
            s.setUp()
        s._upload.assert_not_called()

    def _j4(self, **overrides):
        base = dict(j4_q0='1', workspace_drive='D', loops='2', arm4a='1', trace_filemode='0')
        return self._paired(**{**base, **overrides})

    def test_j4_qualifies_two_fresh_foreground_jfr_only_rounds(self):
        s = self._j4()
        s.setUp()
        names = {t.args[0].split('\\')[-1] for t in s._upload.call_args_list}
        self.assertEqual(names, {'spring_petclinic_run.ps1', 'spring_petclinic_foreground.ps1',
                                 'PetClinicForeground.cs', 'spring_petclinic_volume.ps1',
                                 'PetClinicEvidence.java', 'concurrency.jfc'})
        s._call = Mock(side_effect=['FOREGROUND VALID loop=1\nJ4 VERIFIED Q1 auto',
                                    'FOREGROUND VALID loop=2\nJ4 VERIFIED Q2 j4'])
        s.runTest()
        self.assertEqual(s._call.call_count, 2)
        for loop, call in enumerate(s._call.call_args_list, 1):
            command = call.args[0][1]
            self.assertIn(f'-loop {loop} -pairedAC 1 -j4Q0 1 ', command)
            self.assertNotIn('-pairedPmu', command)
            self.assertNotIn('-concurrencyTrace', command)

    def test_j4_order_primer_ab_ba_and_first_missing_receipt(self):
        s = self._j4(j4_q0='0', j4_order='1', loops='5')
        s.setUp()
        arms = ('auto', 'auto', 'j4', 'j4', 'auto')
        receipts = [f'FOREGROUND VALID loop={i}\nJ4 VERIFIED R{i} {arm}' for i, arm in enumerate(arms, 1)]
        s._call = Mock(side_effect=receipts)
        s.runTest()
        self.assertEqual(s._call.call_count, 5)
        for i, call in enumerate(s._call.call_args_list, 1):
            self.assertIn(f'-loop {i} -pairedAC 1 -j4Order 1 ', call.args[0][1])
            self.assertNotIn('-concurrencyTrace', call.args[0][1])
        s._call = Mock(side_effect=receipts[:3] + ['FOREGROUND VALID loop=4\nJ4 VERIFIED R4 auto'])
        with self.assertRaisesRegex(RuntimeError, 'missing receipt'):
            s.runTest()
        self.assertEqual(s._call.call_count, 4)
        s._copy_data_from_remote.assert_called_once_with('results')

    def test_j4_order_requires_standalone_cached_five_rounds(self):
        settings = dict(j4_q0='0', j4_order='1', loops='5')
        for bad in (dict(j4_q0='1'), dict(j4_order='2'), dict(loops='2'), dict(loops='6'), dict(attempts='2'),
                    dict(iterations='2'), dict(arm4a='0'), dict(paired_pmu='1'), dict(concurrency_trace='1'),
                    dict(order_cross='1'), dict(h1='qualify'), dict(thread_pin='19:7FFFF'), dict(foreground='0')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                s = self._j4(**{**settings, **bad})
                s.setUp()
            s._call.assert_not_called()
        s = self._j4(**settings)
        s._check_remote_file_exists.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'cached prep'):
            s.setUp()
        s._upload.assert_not_called()

    def test_j4_rejects_extra_work_or_wrong_receipt(self):
        for bad in (dict(j4_q0='4'), dict(loops='5'), dict(iterations='2'), dict(attempts='2'),
                    dict(paired_ac='0'), dict(arm4a='0'), dict(concurrency_trace='1'), dict(thread_pin='19:7FFFF'),
                    dict(order_cross='1'), dict(workspace_drive='E'), dict(h1='score'), dict(recover_22440='1')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                s = self._j4(**bad)
                s.setUp()
            s._call.assert_not_called()
        s = self._j4()
        s._check_remote_file_exists.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'cached prep'):
            s.setUp()
        s._upload.assert_not_called()
        s = self._j4()
        s.setUp()
        s._call = Mock(return_value='FOREGROUND VALID loop=1\nJ4 VERIFIED Q2 j4')
        with self.assertRaisesRegex(RuntimeError, 'missing receipt'):
            s.runTest()
        s._call.assert_called_once()
        s._copy_data_from_remote.assert_called_once_with('results')

    def _branchfetch(self, **overrides):
        kw = dict(workspace_drive='D', loops='2', arm4a='1', branchfetch_q0='1',
                  concurrency_trace='1', paired_pmu='1')
        return self._paired(**{**kw, **overrides})

    def _stall4(self, **overrides):
        return self._branchfetch(**{**dict(branchfetch_q0='0', stall4_q0='1'), **overrides})

    def test_stall4_only_one_d1_base_and_one_d2_with_host_check(self):
        s = self._stall4()
        s.setUp()
        uploaded = {c.args[0].split('\\')[-1] for c in s._upload.call_args_list}
        self.assertTrue({'StallCounters.ps1', 'CpiStall4.wprp', 'petclinic_arm64_concurrency.wprp',
                         'spring_petclinic_volume.ps1', 'PetClinicEvidence.java'} <= uploaded)
        self.assertFalse({'CpiBranchFetch.wprp', 'CpiDataRefill.wprp', 'H1.ps1'} & uploaded)
        s._call = Mock(side_effect=['COUNTERS COMPLETE D1 Base\nFOREGROUND VALID loop=1',
                                    'COUNTERS COMPLETE D2 Stall4\nFOREGROUND VALID loop=2'])
        s.runTest()
        self.assertEqual(s._call.call_count, 2)
        for call, arm in zip(s._call.call_args_list, ['Base', 'Stall4']):
            self.assertIn(f'-pairedPmu 1 -counterArm {arm} -stallHost TEST-N1X ', call.args[0][1])
        self.assertEqual(self.providers['trace_providers'], '')

    def test_stall4_disallows_extra_run_or_different_target(self):
        for kw in [dict(branchfetch_q0='1'), dict(datarefill_q0='1'), dict(stall4_q0='2'), dict(loops='1'),
                   dict(workspace_drive='E'), dict(workspace_filesystem='NTFS'), dict(iterations='2'), dict(attempts='2'),
                   dict(arm4a='0'), dict(paired_pmu='0'), dict(recover_22440='1'), dict(h1='score'), dict(platform='macos'),
                   dict(dut_name=''), dict(dut_name='x -attempts 2'), dict(thread_pin='19:0x7FFFF')]:
            s = self._stall4(**kw)
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                s.setUp()
            s._call.assert_not_called()

    def test_stall4_refuses_missing_cached_preparation(self):
        for ready, enabled in [(False, True), (True, False)]:
            s = self._stall4()
            s.prep_status_enable = enabled
            s._check_remote_file_exists.return_value = ready
            with self.assertRaisesRegex(RuntimeError, 'prepared ReFS'):
                s.setUp()
            s._call.assert_called_once()  # volume identity only, never runs the online prep
            s._upload.assert_not_called()

    def test_stall4_stops_on_first_failed_receipt_and_keeps_evidence(self):
        for out in [['FOREGROUND VALID loop=1'],
                    ['COUNTERS COMPLETE D1 Base\nFOREGROUND VALID loop=1', 'COUNTERS COMPLETE D2 DataRefill\nFOREGROUND VALID loop=2']]:
            s = self._stall4()
            s.setUp()
            s._call = Mock(side_effect=out)
            with self.assertRaisesRegex(RuntimeError, 'Stall4 Q0 missing receipt'):
                s.runTest()
            self.assertEqual(len(out), s._call.call_count)
            s._copy_data_from_remote.assert_called_once_with(s.result_dir)

    def _order(self, **overrides):
        return self._branchfetch(**{**dict(branchfetch_q0='0', loops='4', order_cross='1'), **overrides})

    def test_order_abba_four_base_diagnostics(self):
        s = self._order()
        s.setUp()
        uploaded = {c.args[0].split('\\')[-1] for c in s._upload.call_args_list}
        self.assertEqual({f for f in uploaded if f.endswith('.wprp')}, {'petclinic_arm64_concurrency.wprp'})
        self.assertTrue({'PetClinicOrder.java', 'petclinic_order.tsv', 'StallCounters.ps1', 'PetClinicEvidence.java'} <= uploaded)
        s._call = Mock(side_effect=[f'FOREGROUND VALID loop={n}\nCOUNTERS COMPLETE D{n} Base\nORDER VERIFIED D{n} {arm}'
                                    for n, arm in enumerate('ABBA', 1)])
        s.runTest()
        self.assertEqual(s._call.call_count, 4)
        for call, arm in zip(s._call.call_args_list, 'ABBA'):
            self.assertIn(f'-counterArm Base -orderArm {arm} -orderHost TEST-N1X ', call.args[0][1])
            self.assertNotIn('-stallHost', call.args[0][1])

    def test_order_no_retry_or_prep(self):
        s = self._order()
        s._check_remote_file_exists.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'prepared ReFS'):
            s.setUp()
        s._upload.assert_not_called()
        s = self._order()
        s.setUp()
        s._call = Mock(return_value='FOREGROUND VALID loop=1\nCOUNTERS COMPLETE D1 Base\nORDER VERIFIED D1 B')
        with self.assertRaisesRegex(RuntimeError, 'Order crossover missing receipt'):
            s.runTest()
        s._call.assert_called_once()
        s._copy_data_from_remote.assert_called_once_with(s.result_dir)

    def test_order_rejects_other_work(self):
        for kw in [dict(loops='2'), dict(order_cross='2'), dict(attempts='2'), dict(iterations='2'),
                   dict(arm4a='0'), dict(paired_pmu='0'), dict(stall4_q0='1'), dict(backendsplit_q0='1'),
                   dict(branchfetch_q0='1'), dict(datarefill_q0='1'), dict(dut_name=''), dict(h1='score'),
                   dict(thread_pin='19:0x7FFFF'), dict(workspace_drive='E'), dict(recover_22440='1')]:
            s = self._order(**kw)
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                s.setUp()
            s._upload.assert_not_called()
            s._call.assert_not_called()

    def _backend_split(self, **overrides):
        return self._branchfetch(**{**dict(branchfetch_q0='0', backendsplit_q0='1'), **overrides})

    def test_backend_split_two_diagnostics_and_no_stall4_registration(self):
        s = self._backend_split()
        s.setUp()
        uploaded = {c.args[0].split('\\')[-1] for c in s._upload.call_args_list}
        self.assertEqual({f for f in uploaded if f.endswith('.wprp')},
                         {'petclinic_arm64_concurrency.wprp', 'CpiBackendSplit.wprp'})
        self.assertIn('StallCounters.ps1', uploaded)
        s._call = Mock(side_effect=['COUNTERS COMPLETE D1 Base\nFOREGROUND VALID loop=1',
                                    'COUNTERS COMPLETE D2 BackendSplit\nFOREGROUND VALID loop=2'])
        s.runTest()
        self.assertEqual(s._call.call_count, 2)
        for call, arm in zip(s._call.call_args_list, ('Base', 'BackendSplit')):
            self.assertIn(f'-counterArm {arm} -stallHost TEST-N1X -stallProfile BackendSplit ', call.args[0][1])
        self.assertEqual(self.providers['trace_providers'], '')

    def test_backend_split_rejects_mixed_or_extra_diagnostics(self):
        for kw in [dict(stall4_q0='1'), dict(datarefill_q0='1'), dict(branchfetch_q0='1'),
                   dict(backendsplit_q0='2'), dict(loops='3'), dict(attempts='2'), dict(workspace_drive='E'),
                   dict(arm4a='0'), dict(paired_pmu='0'), dict(h1='score'), dict(dut_name=''), dict(recover_22440='1')]:
            s = self._backend_split(**kw)
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                s.setUp()
            s._call.assert_not_called()

    def test_backend_split_no_prep_and_no_retry(self):
        s = self._backend_split()
        s._check_remote_file_exists.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'prepared ReFS'):
            s.setUp()
        s._upload.assert_not_called()
        for receipt in [['FOREGROUND VALID loop=1'],
                        ['COUNTERS COMPLETE D1 Base\nFOREGROUND VALID loop=1',
                         'COUNTERS COMPLETE D2 Stall4\nFOREGROUND VALID loop=2']]:
            s = self._backend_split()
            s.setUp()
            s._call = Mock(side_effect=receipt)
            with self.assertRaisesRegex(RuntimeError, 'BackendSplit Q0 missing receipt'):
                s.runTest()
            self.assertEqual(s._call.call_count, len(receipt))
            s._copy_data_from_remote.assert_called_once_with(s.result_dir)

    def test_datarefill_qualifies_against_unchanged_base(self):
        s = self._branchfetch(branchfetch_q0='0', datarefill_q0='1')
        s.setUp()
        uploaded = {c.args[0].split('\\')[-1] for c in s._upload.call_args_list}
        self.assertTrue({'CpiDataRefill.wprp', 'petclinic_arm64_concurrency.wprp', 'PetClinicEvidence.java'} <= uploaded)
        self.assertFalse({'CpiBranchFetch.wprp', 'H1Watch.java', 'PetClinicPinAgent.java'} & uploaded)
        s._call = Mock(side_effect=['COUNTERS COMPLETE D1 Base\nFOREGROUND VALID loop=1',
                                    'COUNTERS COMPLETE D2 DataRefill\nFOREGROUND VALID loop=2'])
        s.runTest()
        self.assertEqual(s._call.call_count, 2)
        for call, arm in zip(s._call.call_args_list, ['Base', 'DataRefill']):
            self.assertIn(f'-pairedPmu 1 -counterArm {arm} ', call.args[0][1])

    def test_datarefill_rejects_other_event_sets_and_bad_counts(self):
        for kw in [dict(branchfetch_q0='1'), dict(datarefill_q0='2'), dict(loops='1'), dict(workspace_drive='E'),
                   dict(arm4a='0'), dict(paired_pmu='0'), dict(recover_22440='1'), dict(h1='stateq'), dict(attempts='2')]:
            s = self._branchfetch(**{**dict(branchfetch_q0='0', datarefill_q0='1'), **kw})
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                s.setUp()
            s._call.assert_not_called()

    def test_datarefill_rejects_stale_branchfetch_without_retry(self):
        s = self._branchfetch(branchfetch_q0='0', datarefill_q0='1')
        s.setUp()
        s._call = Mock(side_effect=['COUNTERS COMPLETE D1 Base\nFOREGROUND VALID loop=1',
                                    'COUNTERS COMPLETE D2 BranchFetch\nFOREGROUND VALID loop=2'])
        with self.assertRaises(RuntimeError):
            s.runTest()
        self.assertEqual(s._call.call_count, 2)
        s._copy_data_from_remote.assert_called_once_with(s.result_dir)

    def test_branchfetch_runs_two_independent_diagnostics(self):
        s = self._branchfetch()
        s.setUp()
        uploaded = {c.args[0].split('\\')[-1] for c in s._upload.call_args_list}
        self.assertTrue({'CpiBranchFetch.wprp', 'petclinic_arm64_concurrency.wprp', 'PetClinicEvidence.java',
                         'concurrency.jfc', 'spring_petclinic_volume.ps1'} <= uploaded)
        self.assertFalse({'H1Watch.java', 'H1Replay.java', 'PetClinicPinAgent.java'} & uploaded)
        arms = [(1, 'Base'), (2, 'BranchFetch')]
        s._call = Mock(side_effect=[f'COUNTERS COMPLETE D{i} {arm}\nFOREGROUND VALID loop={i}' for i, arm in arms])
        s.runTest()
        self.assertEqual(s._call.call_count, 2)
        for call, (i, arm) in zip(s._call.call_args_list, arms):
            cmd = call.args[0][1]
            self.assertIn(f'-loop {i} -pairedAC 1 -concurrencyTrace 1 -pairedPmu 1 -counterArm {arm} ', cmd)
            self.assertIn('-workspaceDrive D', cmd)
        self.assertEqual(self.providers['trace_providers'], '')

    def test_branchfetch_rejects_contamination_before_prep(self):
        for change in [dict(loops='1'), dict(paired_pmu='0'), dict(workspace_drive='E'), dict(arm4a='0'),
                       dict(recover_22440='1'), dict(thread_pin='19:0x7FFFF'), dict(affinity_mask='0xF8000'),
                       dict(h1='qualify'), dict(attempts='2'), dict(branchfetch_q0='2'), dict(foreground='0')]:
            s = self._branchfetch(**change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                s.setUp()
            s._call.assert_not_called()

    def test_branchfetch_never_retries_and_preserves_failure(self):
        for outputs in [['FOREGROUND VALID loop=1'], ['COUNTERS COMPLETE D1 Base'],
                        ['COUNTERS COMPLETE D1 Base\nFOREGROUND VALID loop=1', 'COUNTERS COMPLETE D1 Base\nFOREGROUND VALID loop=2']]:
            s = self._branchfetch()
            s.setUp()
            s._call = Mock(side_effect=outputs)
            with self.assertRaises(RuntimeError):
                s.runTest()
            self.assertEqual(s._call.call_count, len(outputs))
            s._copy_data_from_remote.assert_called_once_with(s.result_dir)

    def test_arm4a_keeps_scoring_and_pmu_separate_and_unpinned(self):
        for trace, count in [('0', 5), ('1', 2)]:
            s = self._paired(arm4a='1', loops=str(count), concurrency_trace=trace, paired_pmu=trace)
            s.setUp()
            s._call = Mock(side_effect=[f'FOREGROUND VALID loop={i}' for i in range(1, count + 1)])
            s.runTest()
            self.assertEqual(s._call.call_count, count)
            for i, call in enumerate(s._call.call_args_list, 1):
                args = call.args[0][1]
                self.assertIn('-pairedAC 1', args)
                self.assertNotIn('-threadPin', args)
                self.assertNotIn('-affinityMask', args)
                self.assertNotIn('core_freq_unlock', args)
                self.assertEqual('-concurrencyTrace 1 -pairedPmu 1' in args, trace == '1' and i == 2)

    def test_arm4a_scoring_placement_arms_only_change_the_pin(self):
        for pin in ('', '19:0x7FFFF', '19:0x783E0'):
            with self.subTest(pin=pin):
                s = self._paired(arm4a='1', workspace_drive='D', thread_pin=pin, trace_filemode='0')
                s.setUp()
                files = {c.args[0].split('\\')[-1] for c in s._upload.call_args_list}
                self.assertEqual('PetClinicPinAgent.java' in files, bool(pin))
                self.assertNotIn('concurrency.jfc', files)
                s._call = Mock(side_effect=[f'FOREGROUND VALID loop={i}' for i in range(1, 6)])
                s.runTest()
                self.assertEqual(s._call.call_count, 5)
                for i, call in enumerate(s._call.call_args_list, 1):
                    cmd = call.args[0][1]
                    self.assertIn(f'-loop {i} -pairedAC 1', cmd)
                    self.assertIn('-workspaceDrive D', cmd)
                    self.assertEqual(cmd.count('-threadPin'), int(bool(pin)))
                    if pin:
                        self.assertTrue(cmd.endswith('-threadPin ' + pin))
                    for arg in ('-affinityMask', '-concurrencyTrace', '-pairedPmu'):
                        self.assertNotIn(arg, cmd)

    def test_state_prefix_is_explicit_and_scoped(self):
        for mode, loops, names in [('stateq','1',['anchor','qualify']),('states','5',['score'])]:
            s=self._paired(h1=mode,loops=loops,arm4a='1',concurrency_trace='1',paired_pmu='1')
            s.setUp()
            self.assertTrue(s.state_replay)
            s._call=Mock(side_effect=['compiled']+[f'H1 COMPLETE {k}\nFOREGROUND VALID loop={i}' for i,k in enumerate(names,1)])
            s.runTest()
            self.assertIn('-StateReplay',s._call.call_args_list[0].args[0][1])
            self.assertEqual(len(s._call.call_args_list),len(names)+1)
            with self.assertRaises(ValueError):
                self._paired(h1=mode,loops='2',arm4a='1',concurrency_trace='1',paired_pmu='1').setUp()

    def test_h1_foreground_and_capture(self):
        for stage, loops, steps in [('qualify','1',['anchor','qualify']), ('score','5',['score'])]:
            s=self._paired(h1=stage, loops=loops, arm4a='1', concurrency_trace='1', paired_pmu='1')
            s.setUp()
            s._call=Mock(side_effect=['compiled']+[f'H1 COMPLETE {k}\nFOREGROUND VALID loop={i}' for i,k in enumerate(steps,1)])
            s.runTest()
            self.assertEqual(len(s._call.call_args_list),1+len(steps))
            for step,c in zip(steps,s._call.call_args_list[1:]):
                self.assertIn('-h1 '+step,c.args[0][1])
                self.assertEqual('-pairedPmu 1' in c.args[0][1],step=='anchor')
        for kw in ({'thread_pin':'19:0x7FFFF'},{'loops':'2'},{'recover_22440':'1'},{'paired_pmu':'0'}):
            with self.assertRaises(ValueError):
                self._paired(**dict(dict(h1='score',arm4a='1',concurrency_trace='1',paired_pmu='1'),**kw)).setUp()

    def test_arm4a_rejects_conflicting_plans_before_prep(self):
        for opts in ({'paired_ac': '0'}, {'core_freq_unlock': '1'}, {'thread_pin': '19:783C0'},
                     {'thread_pin': '18:0x3FFFF'}, {'thread_pin': '19:0x783E0', 'loops': '2'},
                     {'thread_pin': '19:0x7FFFF', 'concurrency_trace': '1', 'paired_pmu': '1', 'loops': '2'},
                     {'affinity_mask': '0xF8000'}, {'concurrency_trace': '1', 'loops': '2'},
                     {'concurrency_trace': '1', 'paired_pmu': '1', 'loops': '1'},
                     {'arm4a': 'true'}, {'tools': 'power_mode'}):
            with self.subTest(opts=opts):
                s = self._paired(**{'arm4a': '1', **opts})
                with self.assertRaises(ValueError):
                    s.setUp()
                s._call.assert_not_called()
                s._upload.assert_not_called()

    def test_paired_pmu_rejects_other_modes_before_prep(self):
        for options in ({}, {'concurrency_trace': '1', 'paired_ac': '0'}, {'paired_pmu': '2'}):
            s = self._paired(**{'paired_pmu': '1', **options})
            with self.assertRaisesRegex(ValueError, 'paired_pmu'):
                s.setUp()
            s._call.assert_not_called()

    def test_rejects_contaminated_paired_plans_before_prep(self):
        for options in ({'concurrency_trace': '1'}, {'iterations': '2'}, {'attempts': '2'}, {'foreground': '0'},
                        {'tools': 'power_light power_mode ppm_core_parking_epp_sched'}, {'epp': '10'}):
            with self.subTest(options=options):
                s = self._paired(**options)
                with self.assertRaisesRegex(ValueError, 'paired_ac'):
                    s.setUp()
                s._call.assert_not_called()
        s = self._paired()
        self.providers['trace_providers'] = 'power_light.wprp'
        with self.assertRaisesRegex(ValueError, 'plan-wide trace'):
            s.setUp()

    def test_filesystem_without_drive_is_rejected(self):
        s = self._make_scenario(workspace_drive='', workspace_filesystem='ReFS')
        with self.assertRaisesRegex(ValueError, 'workspace_filesystem requires workspace_drive'):
            s.setUp()

    def test_reuse_requires_same_volume_and_receipt(self):
        s = self.scenario
        s.setUp()
        s.setUp()
        self.assertEqual(s._upload.call_count, 1)
        self.volume = '00000000-0000-0000-0000-000000000002'
        s.setUp()
        self.assertEqual(s._upload.call_count, 2)
        self.assertIn(self.volume, s.drive_arg)
        self.assertIn('-expectedFileSystem REFS', s.drive_arg)
        s._check_remote_file_exists.side_effect = [False, True]
        s.setUp()
        self.assertEqual(s._upload.call_count, 3)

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

    def test_core_freq_unlock_skips_prep_uploads_four_files_and_runs_script(self):
        s = self._make_scenario(core_freq_unlock='1', workspace_drive='', workspace_filesystem='')
        s.setUp()
        self.assertFalse(self.prepared)
        s._remote_make_dir.assert_called_once_with('bin\\spring_petclinic_resources', False)
        uploaded = {c.args[0].split('\\')[-1] for c in s._upload.call_args_list}
        self.assertEqual(uploaded, {'core_freq_kernels.asm', 'core_freq_sweep.c',
                                    'core_freq_ppm.wprp', 'core_freq_unlock.ps1'})
        s._call.assert_not_called()
        s.runTest()
        s._call.assert_called_once()
        cmd = s._call.call_args.args[0]
        self.assertEqual(cmd[0], 'pwsh')
        self.assertIn('core_freq_unlock.ps1', cmd[1])
        self.assertEqual(s._call.call_args.kwargs.get('expected_exit_code'), '0')

    def test_core_freq_unlock_rejects_invalid_or_conflicting_flags(self):
        with self.assertRaisesRegex(ValueError, 'core_freq_unlock'):
            self._make_scenario(core_freq_unlock='yes').setUp()
        for opts in ({'paired_ac': '1'}, {'concurrency_trace': '1', 'foreground': '1'}, {'affinity_mask': '0xF8000'}):
            with self.subTest(opts=opts):
                with self.assertRaisesRegex(ValueError, 'core_freq_unlock'):
                    self._make_scenario(core_freq_unlock='1', **opts).setUp()

    def test_affinity_mask_normalizes_and_forwards_for_paired_and_default_runs(self):
        for raw in ('0xF8000', 'f8000'):
            with self.subTest(raw=raw):
                s = self._paired(loops='5', concurrency_trace='0', affinity_mask=raw)
                s.setUp()
                s._call = Mock(side_effect=[f'FOREGROUND VALID loop={n}' for n in range(1, 6)])
                s.runTest()
                for call in s._call.call_args_list:
                    self.assertIn(' -affinityMask 0xF8000', call.args[0][1])
        s = self._paired(loops='5', concurrency_trace='0')
        s.setUp()
        s._call = Mock(side_effect=[f'FOREGROUND VALID loop={n}' for n in range(1, 6)])
        s.runTest()
        for call in s._call.call_args_list:
            self.assertNotIn('-affinityMask', call.args[0][1])

    def test_affinity_mask_rejects_invalid_or_zero_values(self):
        for bad in ('0', '0x0', 'xyz', '-1', '0x10000000000000000', '0xF8000; calc'):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, 'affinity_mask'):
                    self._make_scenario(affinity_mask=bad).setUp()

    def test_run_script_has_no_hardcoded_compiler_thread_priority(self):
        run_ps1 = (Path(__file__).resolve().parents[1] / 'spring_petclinic_resources' / 'spring_petclinic_run.ps1').read_text(encoding='utf-8')
        self.assertNotIn('CompilerThreadPriority', run_ps1)

    def test_thread_pin_normalizes_uploads_agent_and_forwards_arg(self):
        for raw, expected in (('19:0x7ffff', '19:0x7FFFF'), ('19:783e0', '19:0x783E0')):
            with self.subTest(raw=raw):
                s = self._paired(loops='5', concurrency_trace='0', thread_pin=raw)
                s.setUp()
                uploaded = {c.args[0].split('\\')[-1] for c in s._upload.call_args_list}
                self.assertIn('PetClinicPinAgent.java', uploaded)
                s._call = Mock(side_effect=[f'FOREGROUND VALID loop={n}' for n in range(1, 6)])
                s.runTest()
                for call in s._call.call_args_list:
                    self.assertIn(f' -threadPin {expected}', call.args[0][1])
                    self.assertNotIn('-affinityMask', call.args[0][1])

    def test_thread_pin_rejects_invalid_overlapping_or_conflicting_flags(self):
        for bad in ('19', '19:0x0', '64:0x1', '19:0x80000', '19:0xFFFFF', 'abc:0x1', '19:0x7FFFF;calc'):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, 'thread_pin'):
                    self._make_scenario(thread_pin=bad).setUp()
        with self.assertRaisesRegex(ValueError, 'mutually exclusive'):
            self._make_scenario(affinity_mask='0xF8000', thread_pin='19:0x7FFFF').setUp()
        with self.assertRaisesRegex(ValueError, 'core_freq_unlock'):
            self._make_scenario(core_freq_unlock='1', thread_pin='19:0x7FFFF').setUp()
