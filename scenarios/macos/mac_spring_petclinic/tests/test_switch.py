import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mac_spring_petclinic_resources'))
try:
    import petclinic_bridge4 as bridge
    import petclinic_switch as switch
finally:
    sys.path.pop(0)


class SwitchTests(unittest.TestCase):
    version = 'Xcode 27.2\nBuild version 27B52\n'

    def test_exact_scope_and_trigger_list(self):
        switch.validate(switch.SOURCE)
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / 'invalid.instrpkg'
            for before, after in [('SINGLE', 'ALL'), ('0xc,0x1,0x1', '0x1,0x40,0x20'),
                                  ('INST_ALL', 'FIXED_INSTRUCTIONS'), ('ARM_BR_MIS_PRED', 'BRANCH_MISPRED_NONSPEC')]:
                source.write_text(switch.SOURCE.read_text().replace(before, after))
                with self.subTest(before=before), self.assertRaises(RuntimeError):
                    switch.validate(source)

    def test_preflight_fails_before_workload(self):
        for status in [0, 1]:
            with tempfile.TemporaryDirectory() as td, patch.object(subprocess, 'check_output', return_value=self.version), \
                    patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([],status)) as run:
                d = Path(td)
                with self.assertRaises(RuntimeError):
                    switch.run(d)
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0][1], 'instrumentbuilder')
                self.assertFalse(json.loads((d/'switch-status.json').read_bytes())['workload_started'])
                self.assertFalse((d/'switch-ready.json').exists())
                self.assertFalse(list(d.glob('bridge4-*')))

    def test_one_temporary_build_one_workload_and_cleanup(self):
        for failure in [False,True]:
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as td:
                d = Path(td)
                def command(args, **kwargs):
                    if args[0] == '/usr/bin/xcrun':
                        self.assertEqual(args[1:3], ['instrumentbuilder','-o'])
                        self.assertEqual(args[4:], ['-l','ktrace',switch.SOURCE])
                        args[3].write_bytes(b'local simulation')
                        return subprocess.CompletedProcess(args,0)
                    self.assertEqual(args, ['/bin/zsh', switch.pmc.RESOURCES/'mac_spring_petclinic_run.sh', 'D1', 'bridge4-switch'])
                    f = switch.checked_package(d)
                    out = d/'paired-D1'
                    out.mkdir()
                    if failure:
                        f.write_bytes(b'changed')
                        with self.assertRaises(RuntimeError):
                            switch.checked_package(d)
                        return subprocess.CompletedProcess(args,1)
                    for role in ('package','fork'):
                        bridge.write(out / (role+'-capture.json'), dict(instrument=switch.pmc.SWITCH_TITLE,
                                                                       package=f.name,completed=True))
                    return subprocess.CompletedProcess(args,0)
                with patch.object(subprocess, 'check_output', return_value=self.version), \
                        patch.object(subprocess, 'run', side_effect=command) as run:
                    if failure:
                        with self.assertRaises(RuntimeError):
                            switch.run(d)
                    else:
                        switch.run(d)
                    with self.assertRaises(RuntimeError):
                        switch.run(d)
                    self.assertEqual(run.call_count, 2)
                self.assertFalse(list(d.glob('bridge4-*')))
                self.assertEqual(json.loads((d/'switch-status.json').read_bytes())['workload_exit'], int(failure))

    def test_legacy_route_cannot_ignore_switch_marker(self):
        with tempfile.TemporaryDirectory() as td, patch.object(bridge.pmc, 'instruments') as instruments:
            d=Path(td)
            (d/'switch-ready.json').write_text('{}')
            with self.assertRaisesRegex(RuntimeError,'fall back'):
                bridge.run_phase(d/'paired-D1','build',[])
            instruments.assert_not_called()

    def test_both_phases_require_explicit_switch_mode(self):
        out=Path('/Users/Shared/hobl_data/paired-D1')
        with patch.object(bridge.sys,'platform','darwin'), patch.object(bridge.platform,'machine',return_value='arm64'), \
                patch.object(bridge.platform,'mac_ver',return_value=('27.2.1',None,None)), patch.object(bridge,'run_phase') as run:
            for phase in ['build','test']:
                bridge.main(out,'switch-'+phase,['cmd'])
                run.assert_called_with(out,phase,['cmd'],switch=True)
            with self.assertRaises(ValueError):
                bridge.pmc.capture('xctrace', {}, out, out/'x.trace', 'package', [], {}, None, switch_package=out/'wrong')
