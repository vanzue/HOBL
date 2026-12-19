import hashlib
import logging
from pathlib import Path, PurePosixPath, PureWindowsPath

import core.app_scenario
from core.parameters import Params
from . import protocol


class NativeScenario(core.app_scenario.Scenario):
    operator_command = None

    def setUp(self):
        mode = Params.get(self.module, "operators")
        if mode == "0":
            self.prepare_reference()
        elif mode == "1":
            if (self.training_mode == "1" or self.collection_enabled == "0"
                    or Params.get("global", "iterations") != "1" or Params.get("global", "attempts") != "1"
                    or "power_mode" in self.tools.split()):
                raise ValueError("operators requires one collected attempt with no power mode override")
            self.prepare_operators()
        else:
            raise ValueError("operators must be 0 or 1")
        super().setUp()

    def prepare_operators(self):
        self.mac = self.platform.lower() == "macos"
        target = (PurePosixPath if self.mac else PureWindowsPath)(self.dut_exec_path) / "arm64_operators"
        common = Path("scenarios", "common")
        src = common / "arm64_operators"
        files = [src / "operators.json"]
        for name, digest in protocol.PIN["sources"].items():
            path = common / "petclinic_trace" / "lookup" / name if name == "reference.inc" else src / name
            if hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != digest:
                raise ValueError(f"Changed operator source: {path}")
            files.append(path)
        if self.mac:
            files.extend([src / "protocol.py", Path("scenarios", "macos", self.module, "run_operators.py")])
            self.operator_command = ["/usr/bin/python3", f'"{target}/run_operators.py" "{self.dut_data_path}"']
        else:
            resources = Path("scenarios", "windows", self.module, "resources")
            files.extend([resources / "operators.asm", resources / "run-operators.ps1",
                          Path("providers", "petclinic_arm64_pmc.wprp")])
            self.operator_command = ["pwsh", f'-NoProfile -NonInteractive -File "{target}\\run-operators.ps1" '
                                            f'-OutputRoot "{self.dut_data_path}"']
        self._remote_make_dir(str(target))
        for path in files:
            self._upload(str(path), str(target), check_modified=False)

    def runTest(self):
        if not self.operator_command:
            return self.run_reference()
        logging.info("Recording ARM64 lookup + loads: 12 blocks each")
        self._call(self.operator_command, timeout=3600)
        self.operator_recorded = True

    def tearDown(self):
        super().tearDown()
        if getattr(self, "operator_recorded", False):
            seconds = protocol.verify_archive(self.result_dir, self.mac)
            logging.info("Verified 24 recordings and 648 operator windows (%.9f s measured); PMU eligibility pending", seconds)
