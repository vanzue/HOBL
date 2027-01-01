import gzip
import importlib.util
import runpy
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('counters', ROOT / 'mac_spring_petclinic_resources/petclinic_counters.py')
counters = importlib.util.module_from_spec(spec)
spec.loader.exec_module(counters)


class PairedMacTests(unittest.TestCase):
    def scenario(self, **overrides):
        values = dict(platform='macos', loops='5', iterations='1', attempts='1', paired_ac='1', concurrency_trace='0', h1='off',
                      pmu_inventory='0', bridge4_q0='0', bridge4_switch_q0='0', order_cross='0', j4_q0='0', j4_order='0',
                      maven_abc_q0='0', maven_abc_score='0', config_check='1',
                      tools='display_brightness audio_volume run_report')
        values.update(overrides)
        params = Mock(get=lambda module, key: values[key], getCalculated=lambda key: '')
        framework = SimpleNamespace(Scenario=type('Scenario', (), {'setUp': lambda self: None}))
        modules = {'core': SimpleNamespace(app_scenario=framework), 'core.app_scenario': framework,
                   'core.parameters': SimpleNamespace(Params=params)}
        with patch.dict(sys.modules, modules):
            cls = runpy.run_path(str(ROOT / 'mac_spring_petclinic.py'),
                                 run_name='mac_spring_petclinic')['MacSpringPetClinic']
        s = cls()
        s.dut_exec_path = 'bin'
        s.prep_status_enable = True
        s.checkPrepStatus = Mock(return_value=False)
        s._upload = Mock()
        s._call = Mock()
        return s

    def test_maven_abc_three_jfr_only_rounds_and_receipts(self):
        s = self.scenario(maven_abc_q0='1', loops='3')
        s.setUp()
        self.assertEqual({PureWindowsPath(c.args[0]).name for c in s._upload.call_args_list},
                         {'mac_spring_petclinic_run.sh', 'PetClinicEvidence.java', 'MavenAbc.java', 'maven-abc.jfc'})
        receipts = [f'PAIRED VALID L{i}\nMAVEN ABC VERIFIED L{i} {arm}' for i, arm in enumerate('ABC', 1)]
        s._call.side_effect = receipts
        s.runTest()
        self.assertEqual([c.args[0] for c in s._call.call_args_list],
                         [['zsh', f'{s.target}/mac_spring_petclinic_run.sh L{i}'] for i in (1, 2, 3)])
        s.result_dir = 'result'
        for bad in ('PAIRED VALID L2\nMAVEN ABC VERIFIED L2 C', 'MAVEN ABC VERIFIED L2 B', receipts[0]):
            s._copy_data_from_remote = Mock()
            s._call = Mock(side_effect=[receipts[0], bad])
            with self.assertRaisesRegex(RuntimeError, 'missing receipt'):
                s.runTest()
            self.assertEqual(s._call.call_count, 2)
            s._copy_data_from_remote.assert_called_once_with('result')

    def test_maven_abc_rejects_active_prep_and_other_modes(self):
        for bad in (dict(maven_abc_q0='2'), dict(loops='2'), dict(loops='4'), dict(j4_q0='1'), dict(j4_order='1'),
                    dict(iterations='2'), dict(attempts='2'), dict(platform='windows'), dict(h1='score'),
                    dict(concurrency_trace='1'), dict(bridge4_q0='1'), dict(bridge4_switch_q0='1'),
                    dict(pmu_inventory='1'), dict(order_cross='1'), dict(paired_ac='0'), dict(tools='power_light')):
            s = self.scenario(**{**dict(maven_abc_q0='1', loops='3'), **bad})
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                s.setUp()
            s._upload.assert_not_called()
            s._call.assert_not_called()
        for enabled in (True, False):
            s = self.scenario(maven_abc_q0='1', loops='3')
            s.prep_status_enable = enabled
            s.checkPrepStatus.return_value = True
            with self.assertRaisesRegex(RuntimeError, 'cached prep'):
                s.setUp()
            s._upload.assert_not_called()

    def test_abc_score_no_recorders_and_all_labels(self):
        s = self.scenario(maven_abc_score='1', loops='19')
        s.setUp()
        self.assertEqual({PureWindowsPath(c.args[0]).name for c in s._upload.call_args_list},
                         {'mac_spring_petclinic_run.sh', 'PetClinicEvidence.java', 'MavenAbc.java'})
        receipts = [f'PAIRED VALID M{i:02d}\nMAVEN SCORE VERIFIED M{i:02d} {arm}'
                    for i, arm in enumerate('AABCCABBCAACBBACCBA')]
        s._call.side_effect = receipts
        s.runTest()
        self.assertEqual([c.args[0] for c in s._call.call_args_list],
                         [['zsh', f'{s.target}/mac_spring_petclinic_run.sh M{i:02d}'] for i in range(19)])
        s._copy_data_from_remote = Mock()
        s.result_dir = 'result'
        s._call = Mock(side_effect=receipts[:10] + [receipts[9]])
        with self.assertRaisesRegex(RuntimeError, 'missing receipt'):
            s.runTest()
        self.assertEqual(s._call.call_count, 11)
        s._copy_data_from_remote.assert_called_once_with('result')

    def test_abc_score_rejects_mixed_or_unprepared(self):
        for bad in (dict(loops='3'), dict(loops='18'), dict(loops='20'), dict(maven_abc_score='x'),
                    dict(maven_abc_q0='1'), dict(j4_order='1'), dict(j4_q0='1'), dict(bridge4_switch_q0='1'),
                    dict(order_cross='1'), dict(paired_ac='0'), dict(h1='qualify'), dict(pmu_inventory='1'),
                    dict(concurrency_trace='1'), dict(iterations='2'), dict(attempts='2'), dict(tools='power_light')):
            s = self.scenario(**{**dict(maven_abc_score='1', loops='19'), **bad})
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                s.setUp()
            s._call.assert_not_called()
            s._upload.assert_not_called()
        s = self.scenario(maven_abc_score='1', loops='19')
        s.checkPrepStatus.return_value = True
        with self.assertRaisesRegex(RuntimeError, 'cached prep'):
            s.setUp()
        s._upload.assert_not_called()

    def test_j4_two_jfr_only_rounds_and_wrong_receipt(self):
        s = self.scenario(j4_q0='1', loops='2')
        s.setUp()
        self.assertEqual({PureWindowsPath(c.args[0]).name for c in s._upload.call_args_list},
                         {'mac_spring_petclinic_run.sh', 'PetClinicEvidence.java', 'concurrency.jfc'})
        receipts = ['J4 VERIFIED Q1 auto\nPAIRED VALID Q1', 'J4 VERIFIED Q2 j4\nPAIRED VALID Q2']
        s._call.side_effect = receipts
        s.runTest()
        self.assertEqual([c.args[0] for c in s._call.call_args_list],
                         [['zsh', f'{s.target}/mac_spring_petclinic_run.sh Q{i}'] for i in (1, 2)])
        s.result_dir = 'result'
        s._copy_data_from_remote = Mock()
        s._call = Mock(return_value=receipts[1])
        with self.assertRaisesRegex(RuntimeError, 'missing receipt'):
            s.runTest()
        s._call.assert_called_once()
        s._copy_data_from_remote.assert_called_once_with('result')

    def test_j4_order_primer_ab_ba_and_first_missing_receipt(self):
        s = self.scenario(j4_order='1')
        s.setUp()
        self.assertEqual({PureWindowsPath(c.args[0]).name for c in s._upload.call_args_list},
                         {'mac_spring_petclinic_run.sh', 'PetClinicEvidence.java', 'concurrency.jfc'})
        arms = ('auto', 'auto', 'j4', 'j4', 'auto')
        receipts = [f'J4 VERIFIED R{i} {arm}\nPAIRED VALID R{i}' for i, arm in enumerate(arms, 1)]
        s._call.side_effect = receipts
        s.runTest()
        self.assertEqual([c.args[0] for c in s._call.call_args_list],
                         [['zsh', f'{s.target}/mac_spring_petclinic_run.sh R{i}'] for i in range(1, 6)])
        s.result_dir = 'result'
        s._copy_data_from_remote = Mock()
        s._call = Mock(side_effect=receipts[:2] + ['PAIRED VALID R3\nJ4 VERIFIED R3 auto'])
        with self.assertRaisesRegex(RuntimeError, 'missing receipt'):
            s.runTest()
        self.assertEqual(s._call.call_count, 3)
        s._copy_data_from_remote.assert_called_once_with('result')

    def test_j4_order_rejects_prep_and_mixed_modes(self):
        for bad in (dict(j4_q0='1'), dict(j4_order='4'), dict(loops='2'), dict(loops='6'), dict(h1='stateq'),
                    dict(bridge4_q0='1'), dict(paired_ac='0'), dict(concurrency_trace='1'), dict(attempts='2'),
                    dict(pmu_inventory='1'), dict(order_cross='1'), dict(iterations='2')):
            s = self.scenario(**{**dict(j4_order='1'), **bad})
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                s.setUp()
            s._call.assert_not_called()
            s._upload.assert_not_called()
        s = self.scenario(j4_order='1')
        s.checkPrepStatus.return_value = True
        with self.assertRaisesRegex(RuntimeError, 'cached prep'):
            s.setUp()
        s._upload.assert_not_called()

    def test_j4_no_online_prep_or_other_modes(self):
        for bad in (dict(j4_q0='2'), dict(loops='5'), dict(platform='windows'), dict(h1='stateq'),
                    dict(bridge4_q0='1'), dict(paired_ac='0'), dict(concurrency_trace='1'),
                    dict(pmu_inventory='1'), dict(order_cross='1'), dict(attempts='2'), dict(iterations='2')):
            s = self.scenario(**{**dict(j4_q0='1', loops='2'), **bad})
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                s.setUp()
            s._call.assert_not_called()
            s._upload.assert_not_called()
        for enabled in (True, False):
            s = self.scenario(j4_q0='1', loops='2')
            s.prep_status_enable = enabled
            s.checkPrepStatus.return_value = True
            with self.assertRaisesRegex(RuntimeError, 'cached prep'):
                s.setUp()
            s._upload.assert_not_called()

    def ordered(self, **overrides):
        options = dict(order_cross='1', loops='4', config_check='0', tools='run_report', concurrency_trace='1')
        return self.scenario(**{**options, **overrides})

    def test_order_baab_four_guided_only(self):
        s = self.ordered()
        s.setUp()
        files = {PureWindowsPath(c.args[0]).name for c in s._upload.call_args_list}
        self.assertTrue({'PetClinicOrder.java', 'petclinic_order.tsv', 'PetClinicGate.java', 'petclinic_counters.py'} <= files)
        self.assertFalse({'petclinic_bridge4.py', 'petclinic_switch.py', 'h1_mac.py'} & files)
        s._call.side_effect = [f'ORDER VERIFIED D{n} {v}\nPAIRED VALID D{n}' for n, v in enumerate('BAAB', 1)]
        s.runTest()
        self.assertEqual([c.args[0][1].split()[-2:] for c in s._call.call_args_list],
                         [[f'D{n}', f'order-{v}'] for n, v in enumerate('BAAB', 1)])

    def test_order_stops_on_wrong_receipt_or_uncached(self):
        s = self.ordered()
        s.checkPrepStatus.return_value = True
        with self.assertRaisesRegex(RuntimeError, 'cached prep'):
            s.setUp()
        s._upload.assert_not_called()
        s = self.ordered()
        s.setUp()
        s._copy_data_from_remote = Mock()
        s.result_dir = 'test'
        s._call.return_value = 'ORDER VERIFIED D1 A\nPAIRED VALID D1'
        with self.assertRaisesRegex(RuntimeError, 'missing receipt'):
            s.runTest()
        s._call.assert_called_once()
        s._copy_data_from_remote.assert_called_once_with(s.result_dir)

    def test_order_refuses_different_scope(self):
        for kw in [dict(order_cross='2'), dict(loops='1'), dict(h1='qualify'), dict(pmu_inventory='1'),
                   dict(bridge4_q0='1'), dict(bridge4_switch_q0='1'), dict(concurrency_trace='0'), dict(config_check='1'),
                   dict(platform='windows'), dict(tools='auto_recharge'), dict(iterations='2'), dict(attempts='2')]:
            s = self.ordered(**kw)
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                s.setUp()
            s._upload.assert_not_called()
            s._call.assert_not_called()

    def test_switch_only_one_macos_diagnostic(self):
        opts = dict(bridge4_switch_q0='1', loops='1', config_check='0', tools='run_report', concurrency_trace='1')
        for wrong in [dict(bridge4_q0='1'), dict(bridge4_switch_q0='2'), dict(pmu_inventory='1'), dict(loops='2'),
                      dict(h1='stateq'), dict(attempts='2'), dict(iterations='2'), dict(platform='windows')]:
            s = self.scenario(**{**opts, **wrong})
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                s.setUp()
            s._upload.assert_not_called()
        s = self.scenario(**opts)
        s.setUp()
        files = {PureWindowsPath(c.args[0]).name for c in s._upload.call_args_list}
        self.assertEqual(len(files), 8)
        self.assertTrue({'petclinic_bridge4.py','petclinic_switch.py','Bridge4Switch.instrpkg'} <= files)
        s._call.return_value = 'BRIDGE4 ARCHIVED D1\nPAIRED VALID D1\nBRIDGE4 SWITCH COMPLETE D1'
        s.runTest()
        s._call.assert_called_once_with(['/usr/bin/python3', f'-B "{s.target}/petclinic_switch.py"'],
                                        timeout=3600, fail_on_exception=False)
        s.result_dir = 'logs'
        s._copy_data_from_remote = Mock()
        s._call.return_value = 'BRIDGE4 ARCHIVED D1\nPAIRED VALID D1'
        with self.assertRaises(RuntimeError):
            s.runTest()
        s._copy_data_from_remote.assert_called_once_with('logs')

    def test_bridge4_single_diagnostic_and_partial_copy(self):
        s = self.scenario(bridge4_q0='1', config_check='0', loops='1', concurrency_trace='1', tools='run_report')
        s.setUp()
        files = [PureWindowsPath(c.args[0]).name for c in s._upload.call_args_list]
        self.assertEqual(set(files), {'petclinic_bridge4.py', 'petclinic_counters.py', 'mac_spring_petclinic_run.sh',
                                      'PetClinicGate.java', 'concurrency.jfc', 'PetClinicEvidence.java'})
        self.assertTrue(all(c.args[1] == s.target and not c.kwargs['check_modified'] for c in s._upload.call_args_list))
        s._call.return_value = 'BRIDGE4 ARCHIVED D1\nPAIRED VALID D1'
        s.runTest()
        s._call.assert_called_once_with(['zsh', s.target + '/mac_spring_petclinic_run.sh D1 bridge4'],
                                        timeout=3600, fail_on_exception=False)
        s._copy_data_from_remote = Mock()
        s.result_dir = 'out'
        s._call.return_value = 'PAIRED VALID D1'
        with self.assertRaises(RuntimeError):
            s.runTest()
        s._copy_data_from_remote.assert_called_once_with('out')

    def test_bridge4_rejects_extra_runs_tools_or_replay(self):
        opts = dict(bridge4_q0='1', config_check='0', loops='1', concurrency_trace='1', tools='run_report')
        for changes in [dict(loops='2'), dict(attempts='2'), dict(iterations='2'), dict(h1='stateq'),
                        dict(pmu_inventory='1'), dict(bridge4_q0='yes'), dict(tools='display_brightness run_report'),
                        dict(concurrency_trace='0'), dict(paired_ac='0'), dict(config_check='1'), dict(platform='windows')]:
            s = self.scenario(**{**opts, **changes})
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                s.setUp()
            s._call.assert_not_called()
            s._upload.assert_not_called()
        s = self.scenario(**opts)
        s.checkPrepStatus.return_value = 'no prepared workload'
        with self.assertRaisesRegex(RuntimeError, 'no online prep'):
            s.setUp()
        s._call.assert_not_called()
        s._upload.assert_not_called()

    def test_pmu_inventory_skips_prep_and_never_starts_workload(self):
        s = self.scenario(pmu_inventory='1', config_check='0', paired_ac='0', loops='1', tools='run_report')
        s.setUp()
        s.checkPrepStatus.assert_not_called()
        s._upload.assert_called_once()
        self.assertEqual(PureWindowsPath(s._upload.call_args.args[0]).name, 'pmu_inventory.py')
        self.assertEqual(s._upload.call_args.args[1], s.dut_exec_path)
        s._call.return_value = 'PMU INVENTORY COMPLETE'
        s.runTest()
        s._call.assert_called_once_with(['/usr/bin/python3', '-B "bin/pmu_inventory.py"'],
                                        timeout=720, expected_exit_code='0')
        s._call.return_value = 'missing'
        with self.assertRaises(RuntimeError):
            s.runTest()

    def test_pmu_inventory_rejects_contamination_before_upload(self):
        options=dict(pmu_inventory='1', config_check='0', paired_ac='0', loops='1', tools='run_report')
        for patch_args in [dict(pmu_inventory='bad'), dict(h1='stateq'), dict(loops='2'), dict(iterations='2'),
                           dict(attempts='2'), dict(paired_ac='1'), dict(concurrency_trace='1'), dict(config_check='1'),
                           dict(platform='windows'), dict(tools='run_report display_brightness'), dict(tools='audio_volume')]:
            s=self.scenario(**{**options, **patch_args})
            with self.subTest(patch_args=patch_args), self.assertRaises(ValueError):
                s.setUp()
            s.checkPrepStatus.assert_not_called()
            s._upload.assert_not_called()
            s._call.assert_not_called()

    def test_cached_prep_only_refreshes_files_and_profiles_d1(self):
        for trace, labels in (('0', ['S1', 'S2', 'S3', 'S4', 'S5']), ('1', ['D1']), ('1', ['S1', 'D1'])):
            with self.subTest(trace=trace, labels=labels):
                s = self.scenario(loops=str(len(labels)), concurrency_trace=trace)
                s.setUp()
                for call in s._upload.call_args_list:
                    self.assertEqual(call.args[1], s.target)
                    self.assertFalse(call.kwargs['check_modified'])
                sources = {PureWindowsPath(c.args[0]).name for c in s._upload.call_args_list}
                self.assertIn('mac_spring_petclinic_run.sh', sources)
                self.assertIn('PetClinicEvidence.java', sources)
                for source in ('petclinic_counters.py', 'PetClinicGate.java', 'concurrency.jfc'):
                    self.assertEqual(source in sources, trace == '1')
                s._call.side_effect = [f'PAIRED VALID {label}' for label in labels]
                s.runTest()
                self.assertEqual([c.args[0][1].split()[-1] for c in s._call.call_args_list], labels)

    def test_state_replay_upload_and_command(self):
        for mode,count,status in [('stateq','1','qualify'),('states','5','score')]:
            s=self.scenario(h1=mode,loops=count,concurrency_trace='1');s.setUp()
            files={PureWindowsPath(c.args[0]).name for c in s._upload.call_args_list}
            self.assertTrue({'prefix.tsv','prefix.sha','H1Prefix.java','H1Watch.java','H1Replay.java'}<=files)
            s._call.return_value='H1 COMPLETE '+status;s.runTest()
            self.assertIn('h1_mac.py" '+mode,s._call.call_args.args[0][1])
            with self.assertRaises(ValueError):self.scenario(h1=mode,loops='2',concurrency_trace='1').setUp()

    def test_h1_modes(self):
        for stage, count in [('qualify','1'), ('score','5')]:
            s=self.scenario(h1=stage, loops=count, concurrency_trace='1')
            s.setUp()
            which={PureWindowsPath(c.args[0]).name for c in s._upload.call_args_list}
            self.assertTrue({'H1Watch.java','H1Replay.java','h1_mac.py','s14.tsv','expected.sha','concurrency.jfc'}<=which)
            s._call.return_value='H1 COMPLETE '+stage
            s.runTest()
            self.assertIn('h1_mac.py" '+stage,s._call.call_args.args[0][1])
            s.result_dir='log';s._copy_data_from_remote=Mock();s._call.return_value='no receipt'
            with self.assertRaises(RuntimeError):s.runTest()
            s._copy_data_from_remote.assert_called_once()
        for stage,count in [('qualify','5'),('score','1'),('bad','1')]:
            with self.assertRaises(ValueError):self.scenario(h1=stage,loops=count,concurrency_trace='1').setUp()

    def test_invalid_shape_and_stale_confirmation_fail_closed(self):
        for options in ({'concurrency_trace': '1'}, {'iterations': '2'}, {'attempts': '2'}, {'tools': 'auto_recharge'}):
            s = self.scenario(**options)
            with self.assertRaises(ValueError):
                s.setUp()
            s.checkPrepStatus.assert_not_called()
        s = self.scenario()
        s.setUp()
        s._call.return_value = 'PAIRED VALID D1'
        with self.assertRaisesRegex(RuntimeError, 'S1'):
            s.runTest()
        s._call.assert_called_once()

    def test_counter_export_must_match_process_and_kernel_thread(self):
        rows = b'<rows><row><thread><tid>804</tid></thread></row><row><thread ref="1"/></row></rows>'

        def export(args, **kwargs):
            if '--toc' in args:
                args[-1].write_text('<trace-toc><run><info><target><process type="attached" name="java" pid="42"/>'
                                    '</target></info><data><table schema="kdebug-counters-with-kdebug-sample"/>'
                                    '</data></run></trace-toc>')
            else:
                kwargs['stdout'].write(rows)

        with tempfile.TemporaryDirectory() as d, patch.object(counters.subprocess, 'run', side_effect=export):
            args = ('xctrace', {}, 'fork.trace', Path(d) / 'toc.xml')
            counters.verify(*args, dict(role='fork', pid=42, kernel_tid=804))
            with gzip.open(Path(d) / 'fork.counters.xml.gz') as stream:
                self.assertEqual(stream.read(), rows)
            for info in (dict(pid=41, kernel_tid=804), dict(pid=42, kernel_tid=803)):
                with self.assertRaises(RuntimeError):
                    counters.verify(*args, info)
