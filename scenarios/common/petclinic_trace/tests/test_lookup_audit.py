import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

trace_dir = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(trace_dir / 'lookup'))
sys.path.insert(0, str(trace_dir.parents[1] / 'windows' / 'spring_petclinic'))
from lookup_audit import summarize, windows_window, SHAPES, ARMS
from pmu_audit import measure
from pmu_etl import Run


class LookupAuditTest(unittest.TestCase):
    def window(self, cutoff):
        tid = 21
        trace = SimpleNamespace(
            names=['CycleCount', 'InstructionRetired'], frequency=10000000, start=0, end=2000,
            offset=116444736000000000, gaps={tid: []},
            status={0: {33: 0, 42: 0}, 1: {33: cutoff, 42: 0}},
            runs={tid: [Run(0, tid, 10, 110, (1, 2), (2, 3)),
                        Run(0, tid, 400, 500, (200, 320), (300, 360)),
                        Run(1, tid, 600, 700, (7, 9), (57, 89)),
                        Run(0, tid, 950, 1050, (321, 380), (322, 381))]})
        row = dict(kernel_tid=tid, phase='measure', arm='ref', shape='hit', ns_num=10**9, ns_den=trace.frequency)
        for key, t in [('pre', 100), ('start', 420), ('end', 660), ('post', 1000)]:
            row[key+'_tick'] = t
            row[key+'_utc_ns'] = t*100
        return windows_window(trace, {'InstructionRetired': 33, 'CycleCount': 42}, row, measure)

    def test_exact_batch_across_migration_excludes_guard_edges(self):
        result, _ = self.window(0)
        self.assertTrue(result['exact'])
        self.assertEqual((result['instructions'], result['cycles'], result['cpu_ns']), (120, 150, 14000))
        self.assertEqual((result['complete'], result['outer_boundaries']), (2, 2))

    def test_cutoff_inside_enclosing_slice_disqualifies_per_request(self):
        result, _ = self.window(680)
        self.assertFalse(result['exact'])
        self.assertEqual((result['instructions'], result['cycles'], result['excluded'], result['covered_ns']),
                         (40, 100, 1, 8000))

    def test_missing_mac_counters_do_not_look_like_a_zero_cost_lookup(self):
        rows = [dict(phase=p, arm=a, shape=s, requests=16, kernel_tid=3, start_tick=2, end_tick=12,
                     ns_num=1, ns_den=1, thread_cpu_ns=10, cpu_ns=10, instructions=-1, cycles=-1, exact=False)
                for p in ('half', 'empty', 'measure') for a in ARMS for s in SHAPES if a == 'ref' or p != 'half']
        self.assertTrue(all(not r['eligible'] and r['raw_instructions'] is None and 'cpi' not in r
                            for r in summarize(rows, 0)))


if __name__ == '__main__':
    unittest.main()
