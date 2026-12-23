import hashlib
import logging
from pathlib import Path, PurePosixPath, PureWindowsPath

import core.app_scenario
from core.parameters import Params
from . import pilot, protocol


class NativeScenario(core.app_scenario.Scenario):
    operator_command = None

    def setUp(self):
        mode = Params.get(self.module, "operators")
        if mode == "0":
            self.prepare_reference()
        elif mode in ("1", "2", "3"):
            self.burst = mode == "3"
            self.pilot = mode in ("2", "3")
            if self.burst and self.platform.lower() != 'macos':
                raise ValueError('Continuous ADD qualification is Mac-only')
            if (self.training_mode == "1" or self.collection_enabled == "0"
                    or Params.get("global", "iterations") != "1" or Params.get("global", "attempts") != "1"):
                raise ValueError("operators requires one collected attempt")
            tools = set(self.tools.split())
            if self.pilot:
                ppm = 'ppm_core_parking_epp_sched'
                if self.platform.lower() == 'windows':
                    if (tools != {'display', 'audio_volume', 'run_report', 'power_mode', ppm}
                            or Params.get('power_mode', 'mode').lower() != 'best performance'
                            or Params.get(ppm, 'arm4a') != '1' or Params.get(ppm, 'recover_22440') != '0'):
                        raise ValueError('CPU19 pilot requires verified Arm 4a without legacy recovery')
                elif self.platform.lower() != 'macos' or tools != {'display_brightness', 'audio_volume', 'run_report'}:
                    raise ValueError('Expected unmodified Mac power mode for pilot')
            elif "power_mode" in tools:
                raise ValueError("operators=1 requires no power mode override")
            self.prepare_operators()
        else:
            raise ValueError("operators must be 0, 1, 2 or 3")
        super().setUp()

    def prepare_operators(self):
        self.mac = self.platform.lower() == "macos"
        leaf = 'arm64_cpi_pilot' if self.pilot else 'arm64_operators'
        target = (PurePosixPath if self.mac else PureWindowsPath)(self.dut_exec_path) / leaf
        common = Path("scenarios", "common")
        src = common / "arm64_operators"
        files = [src / "operators.json"]
        if self.pilot:
            files.append(src / 'pilot.json')
        pin = pilot.PIN if self.pilot else protocol.PIN
        resources = Path('scenarios', 'windows', 'arm64_compute', 'resources')
        for name, digest in pin["sources"].items():
            path = common / "petclinic_trace" / "lookup" / name if name == "reference.inc" else src / name
            if name == 'pilot.asm':
                path = resources / name
            if hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != digest:
                raise ValueError(f"Changed operator source: {path}")
            files.append(path)
        if self.mac:
            files.extend([src / "protocol.py", Path("scenarios", "macos", self.module, "run_operators.py")])
            self.operator_command = ["/usr/bin/python3", f'"{target}/run_operators.py" "{self.dut_data_path}"']
            if self.pilot:
                self.operator_command[1] += ' --burst' if self.burst else ' --pilot'
        else:
            if not self.pilot:
                files.append(resources / 'operators.asm')
            files.extend([resources / "run-operators.ps1",
                          Path("providers", "petclinic_arm64_pmc.wprp")])
            self.operator_command = ["pwsh", f'-NoProfile -NonInteractive -File "{target}\\run-operators.ps1" '
                                            f'-OutputRoot "{self.dut_data_path}"']
            if self.pilot:
                self.operator_command[1] += ' -Pilot'
        self._remote_make_dir(str(target))
        for path in files:
            self._upload(str(path), str(target), check_modified=False)

    def runTest(self):
        if not self.operator_command:
            return self.run_reference()
        logging.info('Recording ADD burst qualification: 2 blocks' if self.burst else
                     'Recording CPU pilot: 2 blocks' if self.pilot else 'Recording ARM64 lookup + loads: 12 blocks each')
        self._call(self.operator_command, timeout=3600)
        self.operator_recorded = True

    def tearDown(self):
        super().tearDown()
        if getattr(self, "operator_recorded", False):
            if self.pilot:
                seconds = pilot.verify_archive(self.result_dir, self.mac, self.burst)
                label = '2 recordings and 10 ADD bursts' if self.burst else '2 pilot recordings and 56 windows'
            else:
                seconds = protocol.verify_archive(self.result_dir, self.mac)
                label = '24 recordings and 648 windows'
            logging.info('Verified %s (%.9f s measured); PMU eligibility pending', label, seconds)
