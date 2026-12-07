"""Replay a gated N1X job: python pmu_audit.py RESULT_DIR canary|canary-control|canary-retry|lookup-canary|petclinic."""
import csv
import re
import sys
import zlib
from datetime import datetime
from pathlib import Path

if __package__:
    from .pmu_etl import Trace
else:
    from pmu_etl import Trace


CANARIES = ('canary', 'canary-control', 'canary-retry')
CANARY_STAGES = (*CANARIES, 'lookup-canary')
FIXED_N = 1 << 22
# mov; cbz; (add; subs; b.ne) * n; mov; ret. The recorded bytes are from the executing process.
FIXED_HEX = '010080d2800000b42100008b000400f1c1ffff54e00301aac0035fd6'


class CanaryCounterCutoff(ValueError):
    """The only failed canary checks were blocks cut short by ETW's per-source last-good limit."""


def read(path, sep=','):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream, delimiter=sep))


def write(path, rows):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], delimiter='\t')
        writer.writeheader()
        writer.writerows(rows)


def utc_ns(s):
    match = re.fullmatch(r'(.{19})(?:\.(\d{1,9}))?Z', s)
    if not match:
        raise ValueError(f'Invalid JFR UTC timestamp: {s}')
    whole, fraction = match.groups()
    delta = datetime.fromisoformat(whole) - datetime(1601, 1, 1)
    return (delta.days * 86400 + delta.seconds) * 1_000_000_000 + int((fraction or '').ljust(9, '0'))


def filetime(s):
    ticks, remainder = divmod(utc_ns(s), 100)
    if remainder:
        raise ValueError(f'JFR endpoint not on a Windows QPC tick: {s}')
    return ticks


def membership(runs, lo, hi):
    return [(r, r.start < lo or r.end > hi) for r in runs if r.end > lo and r.start < hi]


def measure(trace, sources, tid, lo, hi, label, core=None, alternate=(), margin=0):
    runs = trace.runs[tid]
    clocks = [(lo, hi), *alternate]
    selection = membership(runs, lo, hi)
    for left, right in clocks:
        if not trace.start <= left < right <= trace.end or any(
                b > left and a < right for a, b in trace.gaps[tid]):
            raise ValueError(f'{label}: clock outside ETL or broken target CSwitch continuity')
        if margin and max(abs(left-lo), abs(right-hi)) > margin:
            raise ValueError(f'{label}: JFR clock disagreement exceeds guard')
        if not margin and membership(runs, left, right) != selection:
            raise ValueError(f'{label}: JFR clock uncertainty changes interval membership')
    if margin:
        # A slice near the artificial guard edge can change membership even when the clocks agree
        # to microseconds. Count it only if it is complete under *every* allowed mapping.
        lefts, rights = zip(*clocks)
        selection = [(r, r.start < max(lefts)+margin or r.end > min(rights)-margin) for r in runs
                     if r.end > min(lefts)-margin and r.start < max(rights)+margin]
    ins = cyc = covered = scheduled = accepted = edges = rejected = 0
    extra_names = [n for n in trace.names if n not in ('InstructionRetired', 'CycleCount')]
    extra_totals = {n: 0 for n in extra_names}
    ledger = []
    for r, boundary in selection:
        overlap = max(0, min(hi, r.end) - max(lo, r.start))
        scheduled += overlap
        cuts = [trace.status[r.cpu].get(sources[n]) for n in trace.names]
        if core is not None and r.cpu != core:
            raise ValueError(f'{label}: expected CPU {core}, observed {r.cpu}')
        if boundary:
            reason = 'boundary'
            edges += 1
        elif None in cuts:
            reason = 'missing-source-status'
        elif any(t and r.end > t for t in cuts):
            reason = 'post-last-good'
        elif r.left is None or r.right is None:
            reason = 'missing-snapshot'
        elif r.end <= r.start or any(
                (b <= a if name in ('InstructionRetired', 'CycleCount') else b < a)
                for name, a, b in zip(trace.names, r.left, r.right)):
            reason = 'nonmonotone'
        else:
            reason = 'accepted'
        di = dc = None
        if reason == 'accepted':
            vals = dict(zip(trace.names, (b-a for a, b in zip(r.left, r.right))))
            di, dc = vals['InstructionRetired'], vals['CycleCount']
            ins += di
            cyc += dc
            for n in extra_names:
                extra_totals[n] += vals[n]
            accepted += 1
            covered += r.end - r.start
        elif not boundary:
            rejected += 1
        ledger.append(dict(window=label, tid=tid, cpu=r.cpu, start_qpc=r.start, end_qpc=r.end,
                           overlap_ticks=overlap, reason=reason, last_good_instructions=cuts[trace.names.index('InstructionRetired')],
                           last_good_cycles=cuts[trace.names.index('CycleCount')], instructions=di, cycles=dc))
    ms = covered * 1000 / trace.frequency
    summary = dict(window=label, tid=tid, start_qpc=lo, end_qpc=hi, wall_ms=(hi-lo)*1000/trace.frequency,
                   scheduled_ms=scheduled*1000/trace.frequency, covered_ms=ms,
                   scheduled_coverage_pct=100*covered/scheduled if scheduled else None,
                   accepted=accepted, boundaries=edges, excluded=rejected, instructions=ins if accepted else None,
                   cycles=cyc if accepted else None, cpi=cyc/ins if ins else None,
                   instructions_per_covered_ms=ins/ms if ms else None, cycles_per_covered_ms=cyc/ms if ms else None,
                   effective_ghz=cyc/(ms*1e6) if ms else None)
    for n in extra_names:
        summary[n] = extra_totals[n] if accepted else None
    return summary, ledger


def canary(trace, sources, blocks, folder, fixed=False):
    sizes = (0, FIXED_N, 2*FIXED_N) if fixed else (0, 32, 64)
    expected = [(p, c, order, n) for p in ('early', 'rewake', 'late')
                for order in (('forward', 'reverse') if fixed else ('',))
                for c in ((19, 13) if order == 'reverse' else (13, 19))
                for n in (sizes[::-1] if order == 'reverse' else sizes)]
    keys = [(r['phase'], int(r['cpu']), r.get('order', ''), int(r['repetitions'])) for r in blocks]
    if len(keys) != len(expected) or set(keys) != set(expected) or (fixed and keys != expected):
        raise ValueError('Missing, duplicate or reordered canary blocks')
    workers = {(int(r['cpu']), int(r['tid'])) for r in blocks}
    if len(workers) != 2 or len({tid for _, tid in workers}) != 2 or any(
            int(a['end_qpc']) > int(b['start_qpc']) for a, b in zip(blocks, blocks[1:])):
        raise ValueError('Unexpected worker identity or overlapping canary blocks')
    checksums = {n: n*(n+1)//2 for n in sizes}
    if not fixed:
        crc, zeros = 0, bytes(1024 * 1024)
        for n in range(1, 65):
            crc = zlib.crc32(zeros, crc)
            if n in (32, 64):
                checksums[n] = crc
    rows, ledger, groups = [], [], {}
    cutoff_blocks = set()
    result_key = 'result' if fixed else 'crc'
    for (phase, cpu, order, n), r in zip(keys, blocks):
        lo, hi = int(r['start_qpc']), int(r['end_qpc'])
        if fixed and r.get('kernel_hex') != FIXED_HEX:
            raise ValueError('Wrong executing ARM64 calibration loop')
        if int(r['frequency']) != trace.frequency or int(r[result_key]) != checksums[n]:
            raise ValueError('Canary QPC frequency or native workload checksum mismatch')
        label = f'{phase}-{cpu}-{order}-{n}' if fixed else f'{phase}-{cpu}-{n}'
        row, entries = measure(trace, sources, int(r['tid']), lo, hi, label, core=cpu)
        row.update(phase=phase, cpu=cpu, repetitions=n, **{result_key: int(r[result_key])},
                   trace_age_s=(lo-trace.start)/trace.frequency)
        if fixed:
            row.update(order=order, kernel_hex=r['kernel_hex'], expected_net_instructions=3*n)
        groups.setdefault((phase, cpu, order), {})[n] = row
        rows.append(row)
        ledger.extend(entries)
        reasons = {e['reason'] for e in entries}
        if 'post-last-good' in reasons and reasons <= {'accepted', 'post-last-good'}:
            cutoff_blocks.add(row['window'])
    failed = []
    cutoff_only = True
    for (phase, cpu, order), group in groups.items():
        empty, one, two = (group[n] for n in sizes)
        incomplete = {x['window'] for x in group.values() if not x['accepted'] or x['excluded']
                      or x['boundaries'] or x['scheduled_coverage_pct'] < 90}
        age_lo, age_hi = {'early': (0, 4), 'rewake': (4, 15), 'late': (24, 30)}[phase]
        timing = all(age_lo <= x['trace_age_s'] and x['trace_age_s'] + x['wall_ms']/1000 <= age_hi
                     for x in group.values())
        ratio = None
        if not incomplete and one['instructions'] > empty['instructions']:
            ratio = (two['instructions'] - empty['instructions']) / (one['instructions'] - empty['instructions'])
        ok = timing and ratio is not None and 1.9 <= ratio <= 2.1
        if fixed:
            empty['measured_over_expected'] = None
            for x in (one, two):
                actual = None if incomplete else (x['instructions']-empty['instructions']) / x['expected_net_instructions']
                x['measured_over_expected'] = actual
                ok = ok and actual is not None and .95 <= actual <= 1.05
        if not ok:
            failed.append(f'{phase}/CPU{cpu}' + (f'/{order}' if fixed else ''))
            cutoff_only = cutoff_only and timing and bool(incomplete) and incomplete <= cutoff_blocks
        for x in group.values():
            x.update(instruction_ratio_2N_N=ratio, timing_ok=timing, group_pass=ok)
    write(folder / 'canary-summary.tsv', rows)
    if ledger:
        write(folder / 'canary-intervals.tsv', ledger)
    if failed:
        message = 'Canary rejected ' + ', '.join(failed)
        if cutoff_only:
            raise CanaryCounterCutoff(message + ' (post-last-good); see canary-intervals.tsv')
        raise ValueError(message + '; see canary-summary.tsv')


def petclinic(trace, sources, windows, clocks, folder):
    rows, ledger = [], []
    if len(windows) != 2:
        raise ValueError('Expected two separate JFR build windows')
    extra_names = [n for n in trace.names if n not in ('InstructionRetired', 'CycleCount')]
    for i, w in enumerate(sorted(windows, key=lambda x: utc_ns(x['start_utc'])), 1):
        row = dict.fromkeys(('window tid start_qpc end_qpc wall_ms scheduled_ms covered_ms scheduled_coverage_pct '
                             'accepted boundaries excluded instructions cycles cpi instructions_per_covered_ms '
                             'cycles_per_covered_ms effective_ghz').split() + extra_names)
        row.update(window=f'build-{i}', tid=w['os_tid'], call=i, span_id=w['span_id'], pid=w['pid'],
                   start_utc=w['start_utc'], end_utc=w['end_utc'], jfr_cpu_ms=None, jfr_coverage_pct=None,
                   coverage_pass=False, error='')
        try:
            row['wall_ms'] = int(w['wall_ns'])/1e6
            row['jfr_cpu_ms'] = cpu_ms = int(w['thread_cpu_ns'])/1e6
            lo, hi = [filetime(w[key]) - trace.offset for key in ('start_utc', 'end_utc')]
            matches = [c for c in clocks if (c['span_id'], c['os_tid']) == (w['span_id'], w['os_tid'])]
            if len(matches) != 1:
                raise ValueError(f'Expected one clock cross-check, found {len(matches)}')
            c = matches[0]
            if hi-lo != int(c['duration_ticks']) or (hi-lo)*100 != int(w['wall_ns']):
                raise ValueError('JFR duration inconsistent with QPC')
            alts = [(int(c['start_ticks']) + int(c[key]), int(c['start_ticks']) + int(c[key]) + hi-lo)
                    for key in ('min_offset', 'max_offset')]
            metrics, entries = measure(trace, sources, int(w['os_tid']), lo, hi, row['window'], alternate=alts,
                                       margin=trace.frequency // 1000)
        except ValueError as exc:
            row['error'] = str(exc)
        else:
            row.update(metrics)
            row['jfr_coverage_pct'] = 100*row['covered_ms']/cpu_ms if cpu_ms else None
            row['coverage_pass'] = min(row['jfr_coverage_pct'] or 0, row['scheduled_coverage_pct'] or 0) >= 90
            if not row['coverage_pass']:
                row['error'] = 'insufficient valid coverage'
            ledger.extend(entries)
        rows.append(row)
    write(folder / 'hibernate-pmu.tsv', rows)
    if ledger:
        write(folder / 'hibernate-intervals.tsv', ledger)
    else:
        (folder / 'hibernate-intervals.tsv').unlink(missing_ok=True)
    if not rows[0]['coverage_pass']:
        raise ValueError(f"First build: {rows[0]['error']}; see hibernate-pmu.tsv")


def audit(result, stage, stacks=False):
    if (stage not in (*CANARY_STAGES, 'petclinic') or (stage in ('canary-control', 'lookup-canary') and stacks)
            or (stage == 'canary-retry' and not stacks)):
        raise ValueError(f'Unexpected PMU stage/stack mode: {stage}, stacks={stacks}')
    folder = result / ('pmu-' + stage)
    text = (folder / 'sources.txt').read_text(encoding='utf-8-sig')
    all_pairs = re.findall(r'(?m)^\s*(\d+)\s+(\w+)\s+\d+\s+\d+\s+\d+\s*$', text)
    sources = {name: int(source) for source, name in all_pairs}
    if not {'CycleCount', 'InstructionRetired'} <= sources.keys() or sources['CycleCount'] == sources['InstructionRetired']:
        raise ValueError('The DUT did not report both distinct counter source IDs')
    if stage == 'lookup-canary':
        before, during = [(folder / f'sessions-{when}.txt').read_text(encoding='utf-8-sig').strip()
                          for when in ('before', 'during')]
        active = re.findall(r'\b(\w+)\((\d+)\)', during)
        base_sources = {k: sources[k] for k in ('CycleCount', 'InstructionRetired')}
        if (before != 'No PMC profile sources are being used.' or during.count('Logger Id') != 1
                or len(active) != 2 or {n: int(i) for n, i in active} != base_sources):
            raise ValueError('Exclusive lookup calibration counter sources not verified')
    if stage in CANARY_STAGES:
        windows = read(folder / 'blocks.csv')
        tid_key = 'tid'
    else:
        table, = result.glob('round-*/phaseclock/hibernate-windows.tsv')
        windows = read(table, '\t')
        tid_key = 'os_tid'
    pid, = {int(w['pid']) for w in windows}
    trace = Trace(folder / (stage + '.etl'), pid, {int(w[tid_key]) for w in windows})
    write(folder / 'counter-status.tsv', [dict(cpu=cpu, slot=i, name=n, source=sources[n],
            last_good_qpc=trace.status[cpu].get(sources[n])) for cpu in range(trace.cpus)
            for i, n in enumerate(trace.names)])
    (folder / 'clock.txt').write_text(f'frequency={trace.frequency}\nfiletime_minus_qpc={trace.offset}\n'
                                      f'raw_and_UTC_switch_anchors={trace.anchors}\n'
                                      f'sampled_profile_events={trace.sampled_profiles}\n', encoding='utf-8')
    if not stacks and trace.sampled_profiles:
        raise ValueError(f'{stage}: PMU-only ETL contains {trace.sampled_profiles} SampledProfile events')
    cutoff = None
    if stage in CANARY_STAGES:
        try:
            canary(trace, sources, windows, folder, fixed=stage == 'lookup-canary')
        except CanaryCounterCutoff as exc:
            if not stacks:
                raise
            cutoff = exc  # Preserve stack evidence when replaying a historical mixed-profile canary.
    else:
        petclinic(trace, sources, windows, read(table.with_name('hibernate-qpc.tsv'), '\t'), folder)
    if stacks:
        if __package__:
            from .pmu_stacks import collect
        else:
            from pmu_stacks import collect
        if stage in CANARIES:
            bounds = [(f"cpu-{b['cpu']}", int(b['tid']), int(b['start_qpc']), int(b['end_qpc']))
                      for b in windows if int(b['repetitions']) > 0]
            required = {b[0] for b in bounds}
        else:
            bounds = [(r['window'], int(r['tid']), int(r['start_qpc']), int(r['end_qpc']))
                      for r in read(folder / 'hibernate-pmu.tsv', '\t') if r['start_qpc']]
            required = {'build-1'}
        rows, modules = collect(folder / (stage + '.etl'), pid, bounds, trace)
        if rows:
            write(folder / 'caller-stacks.tsv', rows)
        if modules:
            write(folder / 'jvm-image.tsv', modules)
        if not required <= {r['window'] for r in rows if r['verified']}:
            raise ValueError('Missing on-core, leaf-verified timer stacks for ' + str(sorted(required)))
        if stage == 'petclinic' and len(modules) != 1:
            raise ValueError('No unique JVM image + RSDS identity for the actual Surefire PID')
    if cutoff is not None:
        raise cutoff


if __name__ == '__main__':
    if len(sys.argv) < 3 or sys.argv[2] not in (*CANARY_STAGES, 'petclinic') or sys.argv[3:] not in ([], ['--stacks']):
        sys.exit(__doc__ + ' Add --stacks only to replay historical counters + native stacks ETLs.')
    audit(Path(sys.argv[1]), sys.argv[2], stacks='--stacks' in sys.argv[3:])
