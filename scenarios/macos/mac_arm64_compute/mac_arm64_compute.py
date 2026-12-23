from core.parameters import Params
from scenarios.common.arm64_operators.scenario import NativeScenario


class MacArm64Compute(NativeScenario):
    module = __module__.split(".")[-1]
    Params.setDefault(module, "operators", "0", desc="0: reference, 1: lookup + loads, 2: Super CPI pilot, 3: continuous ADD qualification.", valOptions=["0", "1", "2", "3"])

    def prepare_reference(self):
        self._upload(r"scenarios\common\arm64_reference", self.dut_exec_path, check_modified=False)

    def run_reference(self):
        self._call(["python3", f'"{self.dut_exec_path}/arm64_reference/run.py" "{self.dut_data_path}"'],
                   timeout=900)
