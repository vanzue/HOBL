"""Replay: python lookup_audit.py <archived lookup directory> Windows|Mac [--fixture-only]."""
import csv
import hashlib
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path


SHAPES = ('hit', 'miss', 'overload')
ARMS = ('jni', 'ref')
IMAGES = {'Windows': '967eebf90540aa4fd27b28d9de85ab56cc37e61abe3f538cb805a5d79157e4d1',
          'Mac': 'f24c3f7450f36aeb700542dfedbffffe83ec4ddbb8c8b2a154a1dfc9e0501ba9'}


def check(ok, why):
    if not ok:
        raise ValueError(why)


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f, delimiter='\t'))


def write(path, rows):
    if rows:
        with path.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)), delimiter='\t')
            w.writeheader()
            w.writerows(rows)


def fixture(folder, side, index):
    ident, = read(folder / 'identity.tsv')
    check(int(ident['fork']) == index and ident['jdk'] == '25.0.5.0.2+1-LTS' and
          ident['jvm_sha256'] == IMAGES[side] and
          ident['kernel_sha256'] == '129d404911eb0a6d145a5bf2eb7dafdec5be99a23cba3b129bf6f9f08a163273' and
          int(ident['kernel_bytes']) == 232 and int(ident['kernel_start'], 16) % 64 == 0 and
          ident['layout_sha256'] == '1ddb12c39fa97fac3c443dda1849dbcac5a365efdd29d556438e6bd844a65def',
          'Unexpected loaded image, JDK, native code or layout')
    keys = folder / 'keys.tsv'
    check(hashlib.sha256(keys.read_bytes()).hexdigest() == ident['keys_sha256'] ==
          'f037288fb62225237f0e75e8705f84390f7cdd35a5104b8ba36c81cea729746d', 'Wrong request manifest')
    args = (folder / 'vm-arguments.txt').read_text(encoding='utf-8').splitlines()
    check(len(args) == 4 and '--enable-native-access=ALL-UNNAMED' in args and 'TieredCompilation=true' in args and
          'TieredStopAtLevel=4' in args and
          sum(bool(re.fullmatch(r'-javaagent:.+org\.jacoco\.agent-0\.8\.13-runtime\.jar=destfile=.+coverage\.exec', a))
              for a in args) == 1, 'Unexpected actual VM arguments')
    sums = {s: sum(int(k['expected_slot_plus_one']) for k in read(keys) if k['shape'] == s) for s in SHAPES}
    pairs = [(a, s) for s in SHAPES for a in ARMS]
    order = [pairs[((j if index % 2 == 0 else 5-j) + index//2) % 6] for j in range(6)]
    expected = [(p, a, s) for p in ('warmup', 'empty', 'half', 'measure') for a, s in order if p != 'half' or a == 'ref']
    rows = read(folder / 'blocks.tsv')
    check([(r['phase'], r['arm'], r['shape']) for r in rows] == expected, 'Missing, duplicate or reordered block')
    check(len({int(r['kernel_tid']) for r in rows}) == 1 and int(ident['pid']) > 0, 'Wrong calling thread')
    last = -1
    for r in rows:
        for key in r.keys() - {'phase', 'arm', 'shape'}:
            r[key] = int(r[key])
        p, a, s = r['phase'], r['arm'], r['shape']
        n = {'empty': 0, 'half': 65536, 'measure': 131072, 'warmup': 64}[p]
        check(r['requests'] == n*16 and r['result'] == n*(16 if a == 'jni' else sums[s]),
              'Wrong request count or result')
        check(last < r['pre_tick'] < r['start_tick'] <= r['end_tick'] < r['post_tick'] and
              r['pre_utc_ns'] < r['start_utc_ns'] <= r['end_utc_ns'] < r['post_utc_ns'] and
              r['ns_num'] > 0 and r['ns_den'] > 0 and r['thread_cpu_ns'] >= 0, 'Invalid block clock')
        elapsed = (r['end_tick']-r['start_tick'])*r['ns_num']/r['ns_den']
        check(abs(elapsed - (r['end_utc_ns']-r['start_utc_ns'])) < 1_000_000, 'UTC/native clock mismatch')
        last = r['post_tick']
    return ident, [r for r in rows if r['phase'] != 'warmup']


def etw_modules():
    if __package__:
        from scenarios.windows.spring_petclinic import pmu_audit, pmu_stacks
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'windows' / 'spring_petclinic'))
        import pmu_audit
        import pmu_stacks
    return pmu_audit, pmu_stacks


def windows_window(trace, sources, r, measure):
    lo, hi, tid = r['start_tick'], r['end_tick'], r['kernel_tid']
    check((r['ns_num'], r['ns_den']) == (1_000_000_000, trace.frequency), 'QPC frequency mismatch')
    for stamp in ('pre', 'start', 'end', 'post'):
        utc = (r[stamp + '_utc_ns'] // 100) + 116444736000000000
        check(abs(utc - trace.offset - r[stamp + '_tick']) <= trace.frequency//1000, 'QPC/UTC mapping mismatch')
    label = '-'.join(r[k] for k in ('phase', 'arm', 'shape'))
    _, entries = measure(trace, sources, tid, r['pre_tick'], r['post_tick'], label)
    # Use full switch pairs that enclose the inner batch. Do not charge the sleeps or split a counter delta.
    inner = [e for e in entries if e['start_qpc'] <= hi and e['end_qpc'] > lo]
    valid = [e for e in inner if e['reason'] == 'accepted']
    def overlap(e):
        return max(0, min(hi, e['end_qpc']) - max(lo, e['start_qpc']))
    scheduled, covered = sum(map(overlap, inner)), sum(map(overlap, valid))
    exact = all(any(e['start_qpc'] <= tick < e['end_qpc'] for e in valid) for tick in (lo, hi)) and len(valid) == len(inner)
    total = lambda key: sum(e[key] for e in valid) if valid else None
    for e in entries:
        e['encloses_work'] = e in inner
    return dict(instructions=total('instructions'), cycles=total('cycles'), cpu_ns=scheduled*100,
                covered_ns=covered*100, complete=len(valid), excluded=len(inner)-len(valid),
                outer_boundaries=sum(e['reason'] == 'boundary' for e in entries), exact=exact), entries


def windows_blocks(folder, ident, rows, index):
    audit, stacks = etw_modules()
    td = rows[0]['kernel_tid']
    pairs = re.findall(r'(?m)^\s*(\d+)\s+(InstructionRetired|CycleCount)\s+',
                       (folder.parent/'sources.txt').read_text(encoding='utf-8-sig'))
    sources = {n: int(k) for k, n in pairs}
    check(len(pairs) == len(sources) == len(set(sources.values())) == 2, 'Expected two distinct DUT counter sources')
    expected = 'No PMC profile sources are being used.'
    check((folder/'sessions-before.txt').read_text(encoding='utf-8-sig').strip() == expected, 'Busy PMC sources')
    during = (folder/'sessions-during.txt').read_text(encoding='utf-8-sig').strip()
    samples = index == 8
    if samples:
        check(during == expected, 'Sample-only diagnostic unexpectedly owns PMCs')
    else:
        active = re.findall(r'\b(\w+)\((\d+)\)', during)
        check(len(re.findall('Logger Id', during)) == 1 and len(active) == 2 and
              {n: int(k) for n, k in active} == sources, 'PMC acquisition or exclusivity not verified')
    path = folder / 'lookup.etl'
    trace = audit.Trace(path, int(ident['pid']), {td}, pmc=not samples)
    if samples:
        bounds = [(r['arm']+'-'+r['shape'], td, r['start_tick'], r['end_tick']) for r in rows if r['phase'] == 'measure']
        hits, images = stacks.collect(path, int(ident['pid']), bounds, trace)
        write(folder/'caller-samples.tsv', hits)
        write(folder/'jvm-images.tsv', images)
        image, = images
        check(image['pdb_guid'] == '0213734e-e98c-5dfe-3268-3754dd6fae97' and image['pdb_age'] == 1,
              'Wrong sampled JVM image')
        ref = int(ident['kernel_start'], 16)
        jvm = int(image['base'], 16)
        for name, *_ in bounds:
            base, size = (ref, int(ident['kernel_bytes'])) if name.startswith('ref-') else (jvm, image['size'])
            check(any(h['window'] == name and h['verified'] and base <= int(h['ip'], 16) < base+size for h in hits),
                  f'No verified target leaf in {name}')
        return []
    check(not trace.sampled_profiles, 'Counter ETL also contains sampled profiles')
    entries, blocks = [], []
    for r in rows:
        values, ledger = windows_window(trace, sources, r, audit.measure)
        entries.extend(ledger)
        blocks.append(dict(r, **values))
    write(folder/'switch-intervals.tsv', entries)
    return blocks


def mac_samples(folder, ident, rows):
    start = ET.parse(folder/'toc.xml').findtext('.//start-date')
    whole, fraction, zone = re.fullmatch(r'(.{19})(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)', start).groups()
    origin = int(datetime.fromisoformat(whole + zone.replace('Z', '+00:00')).timestamp())*10**9 + int((fraction or '').ljust(9, '0'))
    refs, hits = {}, []
    def value(el):
        if el.get('ref'):
            return refs[el.get('ref')]
        kids = {c.tag: value(c) for c in el} if el.tag != 'tagged-backtrace' else {}
        tag = el.tag
        if tag == 'frame':
            v = (el.get('addr', ''), el.get('name', ''), *kids.get('binary', ('', '')))
        elif tag == 'binary':
            v = (el.get('name', ''), el.get('UUID', '').lower())
        elif tag == 'tagged-backtrace':
            v = tuple(value(c) for c in el if c.tag == 'frame')
        elif tag == 'thread':
            v = (kids.get('process'), kids.get('tid'))
        elif tag == 'process':
            v = kids.get('pid')
        else:
            v = el.text
        if el.get('id'):
            refs[el.get('id')] = v
        return v
    bounds = [(r['arm']+'-'+r['shape'], r['start_utc_ns']+10**6, r['end_utc_ns']-10**6)
              for r in rows if r['phase'] == 'measure']
    target = (ident['pid'], str(rows[0]['kernel_tid']))
    ref = int(ident['kernel_start'], 16)
    for _, el in ET.iterparse(folder/'time-profile.xml'):
        if el.tag != 'row':
            continue
        cells = {c.tag: value(c) for c in el}
        el.clear()
        if cells.get('thread') != target or cells.get('process') != target[0] or cells.get('thread-state') != 'Running':
            continue
        t = origin + int(cells['sample-time'])
        frames = cells.get('tagged-backtrace')
        for label, lo, hi in bounds:
            if lo <= t < hi and frames and frames[0][0]:
                addr, name, binary, uuid = frames[0]
                matched = (binary == 'libjvm.dylib' and uuid == '1d1eb8ed-fec8-3990-ba0e-219fd759e10a'
                           if label.startswith('jni-') else ref <= int(addr, 16) < ref+int(ident['kernel_bytes']))
                hits.append(dict(window=label, utc_ns=t, pid=target[0], tid=target[1], core=cells.get('core'),
                                 exported_addr=addr, leaf=name, binary=binary, uuid=uuid, target_leaf=matched))
    write(folder/'caller-samples.tsv', hits)
    check({n for n, _, _ in bounds} == {h['window'] for h in hits if h['target_leaf']},
          'Missing matching JVM/reference leaves in Instruments diagnostic')


def mac_blocks(folder, ident, rows, index):
    blocks = [dict(r, instructions=r['self_instructions'], cycles=r['self_cycles'], cpu_ns=r['thread_cpu_ns'],
                   exact=min(r['self_instructions'], r['self_cycles']) >= 0) for r in rows]
    if index == 8:
        switches = read(folder/'switch-pmu.tsv')
        check(len(switches) == 9, 'Incomplete Instruments switch counter export')
        for r in blocks:
            if r['phase'] == 'empty':
                continue
            label = '-'.join(r[k] for k in ('phase', 'arm', 'shape'))
            s, = [v for v in switches if v['span_id'] == label]
            check(s['pid'] == ident['pid'] and int(s['kernel_tid']) == r['kernel_tid'] and int(s['intervals']) > 0 and
                  all(r[b] > 0 and .90 <= int(s[a] or '0')/r[b] <= 1.10 for a, b in
                      [('covered_ns','cpu_ns'), ('instructions','instructions'), ('cycles','cycles')]),
                  'Independent same-thread Instruments cross-check failed: '+label)
        mac_samples(folder, ident, rows)
        return []
    return blocks


def summarize(blocks, index):
    groups = {(r['arm'], r['shape'], r['phase']): r for r in blocks}
    result = []
    for s in SHAPES:
        half, full, empty = (groups['ref', s, p] for p in ('half', 'measure', 'empty'))
        ratio = None
        if all(r['exact'] for r in (half, full, empty)) and half['instructions'] > empty['instructions']:
            ratio = (full['instructions']-empty['instructions'])/(half['instructions']-empty['instructions'])
        for a in ARMS:
            raw, base = groups[a, s, 'measure'], groups[a, s, 'empty']
            row = dict(fork=index, arm=a, shape=s, requests=raw['requests'], tid=raw['kernel_tid'],
                       wall_ns=(raw['end_tick']-raw['start_tick'])*raw['ns_num']/raw['ns_den'],
                       thread_cpu_ns=raw['thread_cpu_ns'], on_cpu_ns=raw['cpu_ns'], covered_ns=raw.get('covered_ns'),
                       complete=raw.get('complete'), boundaries=raw.get('outer_boundaries'), excluded=raw.get('excluded'),
                       raw_instructions=raw['instructions'] if raw['instructions'] != -1 else None,
                       raw_cycles=raw['cycles'] if raw['cycles'] != -1 else None,
                       empty_instructions=base['instructions'] if base['instructions'] != -1 else None,
                       empty_cycles=base['cycles'] if base['cycles'] != -1 else None, empty_cpu_ns=base['cpu_ns'],
                       ref_2N_N=ratio, eligible=False)
            if raw['exact'] and base['exact'] and ratio is not None and 1.90 <= ratio <= 2.10:
                ins, cyc, ns = (raw[k]-base[k] for k in ('instructions', 'cycles', 'cpu_ns'))
                if min(ins, cyc, ns) > 0:
                    n = raw['requests']
                    row.update(eligible=True, instructions_per_request=ins/n, cycles_per_request=cyc/n,
                               cpu_ns_per_request=ns/n, cpi=cyc/ins, effective_ghz=cyc/ns)
            result.append(row)
    return result


def audit_lookup(root, side, fixture_only=False):
    check(side in IMAGES and (root/'passes.txt').read_text().strip() == '131072', 'Invalid platform or batch size')
    results, errors = [], []
    for i in range(9):
        folder = root / f'fork-{i}'
        try:
            ident, rows = fixture(folder, side, i)
            if fixture_only:
                continue
            blocks = (windows_blocks if side == 'Windows' else mac_blocks)(folder, ident, rows, i)
            if blocks:
                write(folder/'block-audit.tsv', blocks)
                results.extend(summarize(blocks, i))
        except (ValueError, KeyError, OSError, RuntimeError) as exc:
            errors.append(f'fork-{i}: {exc}')
    if not fixture_only:
        write(root/'lookup-summary.tsv', results)
        if len(results) != 48 or not all(r['eligible'] for r in results):
            errors.append('Incomplete eligible measurements; do not compare the two platforms')
        (root/'audit-status.txt').write_text('\n'.join(errors) + '\n' if errors else 'accepted\n', encoding='utf-8')
    check(not errors, '; '.join(errors))


if __name__ == '__main__':
    if len(sys.argv) not in (3, 4) or sys.argv[3:] not in ([], ['--fixture-only']):
        sys.exit(__doc__)
    audit_lookup(Path(sys.argv[1]), sys.argv[2], bool(sys.argv[3:]))
    print('Fixture and order verified; PMU not checked.' if sys.argv[3:] else 'Accepted measurement blocks.')
