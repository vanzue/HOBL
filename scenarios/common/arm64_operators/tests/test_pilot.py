import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from scenarios.common.arm64_operators import pilot


class PilotTests(unittest.TestCase):
    def fixture(self, block):
        data = []
        for i, name in enumerate(list(pilot.BASE)[::1 if block == 1 else -1]):
            for phase, scale in pilot.PHASES[::1 if block == 1 else -1]:
                p = pilot.PIN['kernels'][name]
                probe = name.startswith('load_')
                n = pilot.BASE[name] * scale
                data.append(dict(block=block, phase=phase, suite='pilot', position=i, pid=7, kernel_tid=8,
                                 id=name, kernel=name, code_bytes=p['bytes'], code_sha256=p['sha256'],
                                 input_sha256=p['input'], pc='1000', buffer='4000', ns_num=100, ns_den=1,
                                 ac_before='1', ac_after='1', iterations=n, operations=n if probe else n*64,
                                 model_instructions=(12*n+18 if probe else 66*n+21) if n else 0,
                                 lead_iterations=65536, start_core='19', end_core='19',
                                 pre_tick=0, start_tick=1, body_start=4, body_end=4+scale, end_tick=11, post_tick=15))
        return data

    def test_bidirectional_counts_and_work_checks(self):
        for block in pilot.BLOCKS:
            rows = self.fixture(block)
            with patch.object(pilot, 'rows', return_value=rows):
                self.assertAlmostEqual(pilot.verify_block(Path('.'), block, False), 4900e-9, places=12)
                for key, value in [('model_instructions', 5), ('code_sha256', 'bad'), ('ac_before', '0'),
                                   ('end_core', '18'), ('input_sha256', 'bad'), ('lead_iterations', 0)]:
                    with patch.dict(rows[1], {key: value}), self.assertRaises(ValueError):
                        pilot.verify_block(Path('.'), block, False)
                for r in rows:
                    r.update(lead_iterations=6291456, self_instructions=2, self_cycles=2,
                             body_instructions=1, body_cycles=1, start_core='-1', end_core='-1')
                pilot.verify_block(Path('.'), block, True)
                with patch.dict(rows[1], body_cycles=''), self.assertRaises(ValueError):
                    pilot.verify_block(Path('.'), block, True)
                rows.pop()
                with self.assertRaises(ValueError):
                    pilot.verify_block(Path('.'), block, True)

    def test_mac_burst_order_and_boundaries(self):
        for block in (1, 2):
            records = []
            for rep in range(5):
                base = 100*rep+1
                pairs = [(name, phase, value) for name in ('add1', 'add8') for phase, value in pilot.PHASES]
                if (rep + block - 1) % 2:
                    pairs.reverse()
                for i, (name, phase, value) in enumerate(pairs):
                    pin = pilot.PIN['kernels'][name]
                    n = value * (pilot.BASE[name] if rep == 4 else {'add1':65539, 'add8':393219}[name])
                    records.append(dict(block=block, position=8*rep+i, id=name, kernel=name, lanes=name[-1],
                                        suite='burst', phase=phase, iterations=n, operations=n*64,
                                        model_instructions=n*66+21 if n else 0, pid=1, kernel_tid=2,
                                        code_sha256=pin['sha256'], code_bytes=pin['bytes'], input_sha256=pin['input'],
                                        pc='1000', buffer='4000', ns_num=1, ns_den=1, ac_before='1', ac_after='1',
                                        pre_tick=base, start_tick=base+1, end_tick=base+45, post_tick=base+46,
                                        pre_utc_ns=1, start_utc_ns=2, end_utc_ns=3, post_utc_ns=4,
                                        lead_iterations=6291456, body_start=base+2+5*i, body_end=base+6+5*i,
                                        self_cycles=1000, self_instructions=1000, body_instructions=100, body_cycles=100))
            with patch.object(pilot, 'rows', return_value=records):
                self.assertAlmostEqual(pilot.verify_bursts(Path('.'), block), 120e-9, places=13)
                for k, v in [('body_start', 0), ('body_end', 200), ('pid', 3), ('model_instructions', 42),
                             ('start_tick', 3), ('self_cycles', 0), ('body_cycles', 0), ('ac_after', '0')]:
                    with patch.dict(records[1], {k:v}), self.assertRaises(ValueError):
                        pilot.verify_bursts(Path('.'), block)

    def test_arm_specific_upload_and_gates(self):
        fw = SimpleNamespace(Scenario=type('Scenario', (), {'setUp': lambda self: None}))
        settings = dict(operators='2', iterations='1', attempts='1', arm4a='1', recover_22440='0', mode='best performance')
        params = Mock(get=lambda section, key: settings[key])
        modules = {'core': SimpleNamespace(app_scenario=fw), 'core.app_scenario': fw,
                   'core.parameters': SimpleNamespace(Params=params)}
        with patch.dict(sys.modules, modules):
            from scenarios.common.arm64_operators.scenario import NativeScenario
            for mac in (False, True):
                s = NativeScenario()
                s.platform = 'macos' if mac else 'windows'
                s.module = 'mac_arm64_compute' if mac else 'arm64_compute'
                s.tools = ('display_brightness audio_volume run_report' if mac else
                           'display audio_volume run_report power_mode ppm_core_parking_epp_sched')
                s.training_mode, s.collection_enabled = '0', '1'
                s.dut_exec_path, s.dut_data_path = 'bin', 'out'
                s._upload, s._remote_make_dir, s._call = Mock(), Mock(), Mock()
                s.setUp()
                s.runTest()
                self.assertIn('--pilot' if mac else '-Pilot', s._call.call_args.args[0][1])
                uploaded = [Path(c.args[0]) for c in s._upload.call_args_list]
                self.assertTrue(all(p.is_file() for p in uploaded))
                self.assertTrue({'pilot.json', 'pilot.c', 'pilot.S', 'pilot.asm'} <= {p.name for p in uploaded})
                with patch.dict(settings, operators='3'):
                    if not mac:
                        with self.assertRaises(ValueError):
                            s.setUp()
                    else:
                        s.setUp()
                        self.assertTrue(s.operator_command[1].endswith(' --burst'))
                s.tools += ' power_light'
                with self.assertRaises(ValueError):
                    s.setUp()
