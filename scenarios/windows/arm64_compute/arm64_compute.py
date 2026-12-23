from core.parameters import Params
from scenarios.common.arm64_operators.scenario import NativeScenario


class Arm64Compute(NativeScenario):
    module = __module__.split(".")[-1]
    Params.setDefault(module, "operators", "0", desc="0: reference, 1: lookup + loads, 2: two-block CPU19 CPI pilot.", valOptions=["0", "1", "2"])

    def prepare_reference(self):
        self._upload(r"scenarios\common\arm64_reference", self.dut_exec_path, check_modified=False)
        for name in ("kernels.asm", "run-native.ps1"):
            self._upload(r"scenarios\windows\arm64_compute\resources" + "\\" + name,
                         self.dut_exec_path + r"\arm64_reference", check_modified=False)

    def run_reference(self):
        self._call(["pwsh", f'-NoProfile -File "{self.dut_exec_path}\\arm64_reference\\run-native.ps1" -OutputRoot "{self.dut_data_path}"'],
                   timeout=900)
