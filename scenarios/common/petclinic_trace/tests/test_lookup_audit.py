import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

trace_dir = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(trace_dir / 'lookup'))
sys.path.insert(0, str(trace_dir.parents[1] / 'windows' / 'spring_petclinic'))
from lookup_audit import summarize, windows_window, SHAPES, ARMS
from pmu_audit import FIXED_HEX, FIXED_N, canary, measure, read
from pmu_etl import Run


class LookupAuditTest(unittest.TestCase):
    def fixed_fixture(self):
        tids, hz = {13: 41, 19: 42}, 10_000_000
        trace = SimpleNamespace(names=['CycleCount', 'InstructionRetired'], frequency=hz, start=0, end=30*hz,
                                status={c: {33: 0, 42: 0} for c in tids}, gaps={t: [] for t in tids.values()},
                                runs={t: [] for t in tids.values()})
        rows = []
        for phase, sec in [('early', 1), ('rewake', 5), ('late', 25)]:
            tick = sec*hz
            for order, cores, sizes in [('forward', (13, 19), (0, 1, 2)), ('reverse', (19, 13), (2, 1, 0))]:
                for core in cores:
                    for mult in sizes:
                        tid, n = tids[core], FIXED_N * mult
                        row = dict(phase=phase, cpu=core, order=order, repetitions=n, tid=tid, start_qpc=tick,
                                   end_qpc=tick+900, frequency=hz, result=n*(n+1)//2, kernel_hex=FIXED_HEX)
                        rows.append(row)
                        trace.runs[tid].append(Run(core, tid, tick+10, tick+800, (1, 2), (51, 1002+3*n)))
                        tick += 1000
        return trace, {'CycleCount': 42, 'InstructionRetired': 33}, rows

    def test_fixed_calibration_rejects_proportional_bias_and_nonlinearity(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            for n_scale, double_scale, passes in [(1, 1, True), (.8, .8, False), (1.04, .96, False)]:
                tr, sources, rows = self.fixed_fixture()
                for rs in tr.runs.values():
                    for i, run in enumerate(rs):
                        n = (run.right[1]-1002)//3
                        rs[i] = run._replace(right=(51, 1002+round(3*n*(n_scale if n == FIXED_N else double_scale))))
                if passes:
                    canary(tr, sources, rows, out, fixed=True)
                else:
                    with self.assertRaisesRegex(ValueError, 'early/CPU19/reverse'):
                        canary(tr, sources, rows, out, fixed=True)
                table = read(out/'canary-summary.tsv', '\t')
                self.assertEqual(len(table), 36)
                self.assertTrue(all(r['group_pass'] == str(passes) for r in table))
                if n_scale == double_scale:
                    self.assertAlmostEqual(float(table[0]['instruction_ratio_2N_N']), 2, places=5)

    def test_fixed_calibration_requires_both_orders_and_the_executing_loop(self):
        tr, sources, rows = self.fixed_fixture()
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError, 'reordered'):
                canary(tr, sources, rows[:3] + rows[3:6][::-1] + rows[6:], Path(d), fixed=True)
            with self.assertRaisesRegex(ValueError, 'executing ARM64'):
                canary(tr, sources, [dict(rows[0], kernel_hex='00'), *rows[1:]], Path(d), fixed=True)
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                canary(tr, sources, [dict(rows[0], result=1), *rows[1:]], Path(d), fixed=True)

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
