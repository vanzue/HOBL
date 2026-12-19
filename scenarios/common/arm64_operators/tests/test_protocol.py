import unittest
from pathlib import Path
from unittest.mock import patch

from scenarios.common.arm64_operators import protocol


class BlockTest(unittest.TestCase):
    def setUp(self):
        self.cases = [dict(id=name, kernel=name, lanes=name[-1], data_bytes="4096", input_sha256="ring")
                      for name in ("idx1", "idx8", "idx2", "idx4")]
        self.data = []
        # Block four reverses the second rotation, including the empty windows.
        for scale, phase in enumerate(("empty", "half", "measure")):
            for pos, index in enumerate((0, 3, 2, 1)):
                case = self.cases[index]
                code = protocol.PIN["kernels"][case["kernel"]]
                self.data.append(dict(case, pid="1", kernel_tid="2", suite="loads", block="4", phase=phase,
                                      position=pos, iterations=4194321 * scale, operations=33554568 * scale,
                                      code_bytes=code["bytes"], code_sha256=code["sha256"], pc="1000", buffer="4000",
                                      ns_num=1, ns_den=1, pre_tick=1, start_tick=2, end_tick=2 + scale, post_tick=5,
                                      ac_before="1", ac_after="1", self_cycles="2", self_instructions="3"))

    def check(self, mac=False):
        with patch.object(protocol, "rows", return_value=self.data):
            return protocol.verify_block(Path("loads-04"), "loads", 4, self.cases, mac)

    def test_only_full_windows_are_timed(self):
        self.assertAlmostEqual(self.check(mac=True), 8e-9, places=12)
        self.data[-1], self.data[-2] = self.data[-2], self.data[-1]
        with self.assertRaisesRegex(ValueError, "unexpected window"):
            self.check()

    def test_rejects_drift_and_loss_of_ac(self):
        for key, value in (("code_sha256", "changed"), ("ac_after", "0"), ("operations", "0")):
            with self.subTest(key=key), patch.dict(self.data[-1], {key: value}), self.assertRaises(ValueError):
                self.check()

    def test_mac_requires_thread_counts_not_just_elapsed_time(self):
        self.data[-1]["self_cycles"] = ""
        self.check()
        with self.assertRaisesRegex(ValueError, "no thread counters"):
            self.check(mac=True)
