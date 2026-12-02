"""Verify an archived attribution pair; emit caller observations, never assign cycles to timer samples."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile

if __package__:
    from .verify_paired import one, require, workload
    from .arm64_symbols import HotSpotSymbols
else:
    from verify_paired import one, require, workload
    from arm64_symbols import HotSpotSymbols


def rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream, delimiter='\t'))


def ns(s):
    m = re.fullmatch(r'(.{19})(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)', s)
    if not m:
        raise ValueError(f'Bad timestamp: {s}')
    return int(datetime.fromisoformat(m[1]+m[3].replace('Z', '+00:00')).timestamp())*10**9 + int((m[2] or '').ljust(9, '0'))


def save(path, data):
    with path.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=data[0], delimiter='\t')
        w.writeheader()
        w.writerows(data)


def study(probe):
    spans = rows(probe / 'fork-spans.tsv')
    pid, = {int(r['pid']) for r in spans}
    by_id = {(r['os_tid'], r['id']): r for r in spans}
    require(len(by_id) == len(spans), 'Repeated span on one fork thread')
    def ancestors(r):
        while r['parent'] != '0':
            require(int(r['parent']) < int(r['id']), 'Invalid parent link')
            parent = by_id.get((r['os_tid'], r['parent']))
            if parent is None:  # Surefire can exit without returning from its outer main/run.
                return
            lo, a = ns(parent['start_utc']), ns(r['start_utc'])
            require(lo <= a and a+int(r['wall_ns']) <= lo+int(parent['wall_ns']), 'Span outside parent')
            yield parent
            r = parent
    tests = sorted((s for s in spans if '::invokeTestMethod(' in s['operation']), key=lambda s: ns(s['start_utc']))
    order = [s['item'] for s in tests]
    require(len(order) == len(set(order)) == 54 and all(s['failed'] == 'false' for s in tests)
            and all(ns(a['start_utc'])+int(a['wall_ns']) <= ns(b['start_utc']) for a, b in zip(tests, tests[1:])),
            'Missing, duplicate, failed or concurrent JUnit test body')
    calls = sorted(rows(probe / 'hibernate-windows.tsv'), key=lambda w: ns(w['start_utc']))
    require(len(calls) == 2, 'Expected exactly two separate Hibernate calls')
    keys, ops = {}, []
    for i, w in enumerate(calls, 1):
        key = w['os_tid'], w['span_id']
        s = by_id[key]
        require(s['operation'].startswith('org.hibernate.boot.internal.SessionFactoryBuilderImpl::build()')
                and (s['pid'], s['start_utc'], s['wall_ns'], s['thread_cpu_ns'], s['failed']) ==
                    (w['pid'], w['start_utc'], w['wall_ns'], w['thread_cpu_ns'], 'false'), 'Wrong build identity')
        ctx, = [p for p in ancestors(s) if 'DefaultCacheAwareContextLoaderDelegate::loadContextInternal(' in p['operation']]
        require(ctx['item'] and ctx['failed'] == 'false', 'No successful context load for build')
        keys[key] = i
        w.update(call=i, context=ctx['item'])
    for s in spans:
        if not any(t in s['operation'] for t in ('ByteBuddyProxyHelper::buildProxy(', 'BytecodeProviderImpl::getReflectionOptimizer(')):
            continue
        build = [keys[k] for a in ancestors(s) if (k := (a['os_tid'], a['id'])) in keys]
        require(build == [w['call'] for w in calls if s['os_tid'] == w['os_tid'] and
                          ns(w['start_utc']) <= ns(s['start_utc']) and
                          ns(s['start_utc'])+int(s['wall_ns']) <= ns(w['end_utc'])], 'Broken build parent chain')
        if build:
            require(len(build) == 1 and s['item'] and s['failed'] == 'false', 'Invalid Hibernate subcall')
            ops.append(dict(call=build[0], pid=pid, tid=s['os_tid'], span=s['id'], parent=s['parent'],
                            operation=s['operation'], entity=s['item'], start_utc=s['start_utc'],
                            wall_ns=s['wall_ns'], thread_cpu_ns=s['thread_cpu_ns']))
    for w in calls:
        require(len({o['operation'].partition('(')[0] for o in ops if o['call'] == w['call']}) == 2,
                f"Missing proxy/optimizer evidence in build {w['call']}")
    return pid, order, calls, ops


def order_config(probe):
    expected = {'surefire.runOrder': 'alphabetical', 'junit.jupiter.execution.parallel.enabled': 'false',
                'junit.jupiter.testclass.order.default': 'org.junit.jupiter.api.ClassOrderer$ClassName',
                'junit.jupiter.testmethod.order.default': 'org.junit.jupiter.api.MethodOrderer$MethodName'}
    with zipfile.ZipFile(probe / 'tests.zip') as archive:
        reports = [ET.fromstring(archive.read(k)) for k in archive.namelist() if k.endswith('.xml')]
    require(reports, 'Missing fork test reports')
    for report in reports:
        props = {p.get('name'): p.get('value') for p in report.findall('./properties/property')}
        cases = list(report.iter('testcase'))
        if not props and cases and all(c.find('skipped') is not None for c in cases):
            continue
        require(all(props.get(k) == v for k, v in expected.items()), 'Fork did not use attribution ordering')


def coverage(probe):
    root = ET.parse(probe / 'jacoco.xml')
    result = []
    for pkg in root.iter('package'):
        if not pkg.get('name').startswith('org/springframework/samples/petclinic'):
            continue
        for item in pkg:
            if item.tag not in ('class', 'sourcefile'):
                continue
            prefix = pkg.get('name'), item.tag, item.get('name')
            for child in item:
                if child.tag in ('line', 'counter'):
                    result.append((*prefix, child.tag, tuple(sorted(child.attrib.items()))))
                elif child.tag == 'method':
                    for count in child.findall('counter'):
                        result.append((*prefix, child.tag, child.get('name'), child.get('desc'), tuple(sorted(count.attrib.items()))))
    require(result, 'No application lines/classes in JaCoCo report')
    return sorted(result)


class CodeMap:
    def __init__(self, probe, pid, calls):
        clocks = rows(probe / 'jit-clock.tsv')
        require([c['boundary'] for c in clocks] == ['ready', 'before-build', 'after-build', 'before-build', 'after-build']
                and all(int(c['pid']) == pid for c in clocks), 'Incomplete/wrong-process code map clocks')
        for w, before, after in zip(calls, clocks[1::2], clocks[2::2]):
            require(before['os_tid'] == after['os_tid'] == w['os_tid']
                    and ns(before['after_utc']) <= ns(w['start_utc']) < ns(w['end_utc']) <= ns(after['before_utc']),
                    'Code map clocks do not bracket build on its caller')
        self.lo = min(ns(c['before_utc'])-int(c['native_ns']) for c in clocks)
        self.hi = max(ns(c['after_utc'])-int(c['native_ns']) for c in clocks)
        require(0 <= self.hi-self.lo <= 1_000_000, 'Native/JFR offset envelope exceeds 1 ms')
        self.pages = defaultdict(list)
        live, last, closed, nload = {}, -1, False, 0
        for r in rows(probe / 'jit-map.tsv'):
            t, a, size, event = int(r['native_ns']), int(r['address_hex'], 16), int(r['size']), r['event']
            require(int(r['pid']) == pid and t >= last and not closed, 'Invalid JIT map chronology/identity')
            last = t
            key = a, r['method_id_hex']
            if event == 'end':
                closed = True
            elif event == 'unload':
                if key in live:
                    live.pop(key)[3] = t
            elif event in ('load', 'stub', 'unknown'):
                require(a and 0 < size < 2**31, 'Invalid executable range')
                nload += event == 'load'
                # GenerateEvents may repeat a callback for the same live nmethod.
                cur = live.get(key)
                if cur and (cur[1], cur[4:]) == (a+size, [event, r['symbol']]):
                    continue
                entry = [a, a+size, t, None, event, r['symbol']]
                live[key] = entry
                for page in range(a >> 12, ((a+size-1) >> 12)+1):
                    self.pages[page].append(entry)
            else:
                raise ValueError(f'Invalid/incomplete JVMTI map ({event})')
        require(closed and nload and last >= int(clocks[-1]['native_ns']), 'Missing JIT loads or clean fork end')

    def lookup(self, pc, utc, error):
        return self.at_native(pc, utc-error-self.hi, utc+error-self.lo)

    def at_native(self, pc, earliest, latest):
        hits = [e for e in self.pages.get(pc >> 12, ()) if e[0] <= pc < e[1]]
        if len(hits) != 1:  # Asynchronous unloads/reuse: do not infer identity at a recycled PC.
            return 'reused/overlap' if hits else ''
        _, _, start, end, kind, symbol = hits[0]
        if earliest < start or (end is not None and latest >= end):
            return 'outside confirmed lifetime'
        return kind+':'+symbol if symbol else ''


def mac_samples(profile, toc, counters):
    origin = ns(ET.parse(toc).findtext('.//start-date'))
    refs = {}
    def node(el):
        if el is not None and 'ref' in el.attrib:
            return refs[el.get('ref')]
        return el
    def value(el, name):
        child = node(el.find(name))
        return child.text if child is not None else None
    for _, el in ET.iterparse(profile):
        if 'id' in el.attrib:
            refs[el.get('id')] = el
        if el.tag != 'row':
            continue
        thread = node(el.find('thread'))
        if thread is None:
            continue
        proc = node(thread.find('process'))
        if proc is None:
            proc = node(el.find('process'))
        if proc is None:
            continue
        t = origin + int(value(el, 'sample-time'))
        for w in counters:
            if (value(proc, 'pid'), value(thread, 'tid')) != (w['pid'], w['kernel_tid']):
                continue
            if not ns(w['start_utc'])+1_000_000 <= t < ns(w['end_utc'])-1_000_000:
                continue
            stack = node(el.find('backtrace'))
            frames = [] if stack is None else [node(f) for f in stack.findall('frame')]
            yield w['call'], t, [(int(f.get('addr'), 16) if f.get('addr') else None, f.get('name', '')) for f in frames]


def add_operation_counts(ops, intervals):
    for op in ops:
        lo = ns(op['start_utc'])
        hi = lo + int(op['wall_ns'])
        hits = [s for s in intervals[op['call']] if s[1] > lo-1_000_000 and s[0] < hi+1_000_000]
        full = [s for s in hits if s[0] >= lo+1_000_000 and s[1] <= hi-1_000_000]
        covered = sum(b-a for a, b, _, _ in full)
        i, c = (sum(s[k] for s in full) for k in (2, 3))
        cpu = int(op['thread_cpu_ns']) if 'thread_cpu_ns' in op else 0
        op.update(complete_intervals=len(full), subcall_edges_in_build_ledger=len(hits)-len(full),
                  covered_ns=covered, covered_instructions=i if full else None, covered_cycles=c if full else None,
                  pct_jfr=100*covered/cpu if cpu else None, instructions_per_covered_ms=i*1e6/covered if covered else None,
                  cycles_per_covered_ms=c*1e6/covered if covered else None, cpi=c/i if i else None,
                  effective_GHz=c/covered if covered else None)


def verify_canary(root):
    folder = root / 'pmu-canary'
    control, retry = root / 'pmu-canary-control', root / 'pmu-canary-retry'

    def passed(path):
        groups = rows(path / 'canary-summary.tsv')
        require(len(groups) == 18, f'{path.name}: incomplete canary')
        return all(r['group_pass'] == 'True' for r in groups)

    if control.exists() or retry.exists():
        require(not passed(folder) and passed(control), 'Recovery requires a rejected initial canary and a passing control')
        require('sampled_profile_events=0' in (control / 'clock.txt').read_text().splitlines(),
                'Control ETL was not PMU-only')
        folder = retry
    require(passed(folder), f'{folder.name}: canary did not pass')
    require({r['window'] for r in rows(folder / 'caller-stacks.tsv') if r['verified'] == 'True'}
            == {'cpu-13', 'cpu-19'}, f'{folder.name}: missing targeted canary stacks')


def analyze(args):
    win = workload(args.windows, args.windows_plan, True)
    mac = workload(args.mac, args.mac_plan, False)
    require(win[2:] == mac[2:] and win[3] == ('25.0.5.0.2+1-LTS', 'Microsoft', 'aarch64'),
            'Different inventory, skips or fork JDK')
    pair, metrics, observations, operations = [], [], [], []
    for windows, root in ((True, args.windows), (False, args.mac)):
        side = 'Windows' if windows else 'Mac'
        probe = one(root, 'round-*/phaseclock*')
        pid, order, calls, ops = study(probe)
        order_config(probe)
        suite_order = re.findall(r'(?m)\[INFO\] Running ([\w.$]+)', (probe.parent / 'test.log').read_text(encoding='utf-8-sig', errors='replace'))
        require(suite_order, 'Missing actual Surefire suite order')
        pair.append((order, suite_order, [w['context'] for w in calls], coverage(probe)))
        mapping = CodeMap(probe, pid, calls)
        pmu = root / 'pmu-petclinic' if windows else probe
        counters = sorted(rows(pmu / 'hibernate-pmu.tsv'), key=lambda w: ns(w['start_utc']))
        require(len(counters) == 2, 'Missing second PMU row')
        for w, r in zip(calls, counters):
            require(all(w[k] == r[k] for k in ('pid', 'span_id', 'start_utc', 'end_utc')) and
                    (w['os_tid'] == r['tid' if windows else 'os_tid']), 'PMU row not for this build/caller')
            r['call'] = w['call']
            ms = float(r['covered_ms'] or 0) if windows else int(r['covered_ns'])/1e6
            cpu = int(w['thread_cpu_ns'])
            i = int(r['instructions']) if ms and r['instructions'] else None
            c = int(r['cycles']) if ms and r['cycles'] else None
            usable = (r['coverage_pass'] == 'True' if windows else
                      bool(cpu > 0 and i and c and ms >= 0.9*cpu/1e6))
            require(usable or w['call'] != 1, f'{side}: inadequate first-build counter coverage')
            metrics.append(dict(platform=side, call=w['call'], context=w['context'], wall_ms=int(w['wall_ns'])/1e6,
                jfr_cpu_ms=cpu/1e6, covered_ms=ms if c is not None else None,
                pct_jfr=ms*1e8/cpu if c is not None and cpu else None, accepted=r['accepted' if windows else 'intervals'],
                boundaries=r['boundaries' if windows else 'boundary_intervals'], coverage_gate=usable,
                covered_instructions=i, covered_cycles=c, cpi=c/i if i and c else None,
                instructions_per_covered_ms=i/ms if i else None, cycles_per_covered_ms=c/ms if c else None,
                effective_GHz=c/ms/1e6 if c else None))
        symbols = None
        intervals = defaultdict(list)
        if windows:
            verify_canary(root)
            module, = rows(pmu / 'jvm-image.tsv')
            require(int(module['pid']) == pid, 'Wrong JVM image owner')
            if args.image:
                symbols = HotSpotSymbols(module, args.image, args.pdb, args.pdbutil)
            clock = dict(s.split('=', 1) for s in (pmu / 'clock.txt').read_text().splitlines())
            require(clock['frequency'] == '10000000', 'Unknown QPC scale')
            offset = int(clock['filetime_minus_qpc'])*100 - 11644473600*10**9
            require(mapping.lo-1_000_000 <= offset <= mapping.hi+1_000_000, 'ETL QPC and fork native clock disagree')
            for r in rows(pmu / 'hibernate-intervals.tsv'):
                if r['reason'] == 'accepted':
                    n = int(r['window'].removeprefix('build-'))
                    require(r['tid'] == calls[n-1]['os_tid'], 'Wrong interval TID')
                    intervals[n].append((int(r['start_qpc'])*100+offset, int(r['end_qpc'])*100+offset,
                                         int(r['instructions']), int(r['cycles'])))
            raw = rows(pmu / 'caller-stacks.tsv')
            samples = []
            for r in raw:
                n = int(r['window'].removeprefix('build-'))
                require(n in (1, 2) and (r['pid'], r['tid']) == (calls[n-1]['pid'], calls[n-1]['os_tid']),
                        'Wrong sampled caller')
                t = int(r['qpc'])*100+offset
                require(ns(calls[n-1]['start_utc']) <= t < ns(calls[n-1]['end_utc']), 'Sample outside build')
                frames = [(int(pc, 16), '') for pc in r['frames'].split()] if r['verified'] == 'True' else []
                samples.append((n, t, frames))
        else:
            for r in rows(pmu / 'hibernate-intervals.tsv'):
                w, = [w for w in counters if (w['pid'], w['kernel_tid'], w['span_id']) ==
                      (r['pid'], r['kernel_tid'], r['span_id'])]
                intervals[w['call']].append(tuple(int(r[k]) for k in ('start_utc_ns', 'end_utc_ns', 'instructions', 'cycles')))
            samples = mac_samples(probe / 'time-profile.xml', one(root, '*.toc.xml'), counters)
        for w in counters:
            slices = sorted(intervals[w['call']])
            require(all(b > a and ns(w['start_utc']) <= a and b <= ns(w['end_utc']) for a, b, _, _ in slices)
                    and all(x[1] <= y[0] for x, y in zip(slices, slices[1:])), 'Overlapping/out-of-window PMU slices')
            require((len(slices), sum(s[2] for s in slices), sum(s[3] for s in slices)) ==
                    (int(w['accepted' if windows else 'intervals'] or 0), int(w['instructions'] or 0),
                     int(w['cycles'] or 0)), 'PMU ledger does not reproduce build totals')
        add_operation_counts(ops, intervals)
        operations.extend(dict(platform=side, **o) for o in ops)
        counts, mapped = Counter(), Counter()
        for call, t, frames in samples:
            counts[call] += bool(frames and frames[0][0])
            labels = []
            for depth, (pc, reported) in enumerate(frames):
                def label(a):
                    if symbols and (native := symbols.lookup(a)):
                        return 'PDB:'+native
                    return mapping.at_native(a, t-offset, t-offset) if windows else mapping.lookup(a, t, 1_000_000)
                symbol = label(pc) if pc else ''
                # ARM64 return addresses and Instruments normalization can straddle code ranges.
                if symbol and (depth or not windows) and label(pc-4) != symbol:
                    symbol = 'address boundary'
                labels.append(symbol or ('Instruments:'+reported if reported else '<unknown>'))
            if any(s.startswith('load:') for s in labels):
                mapped[call] += 1
            observations.append(dict(platform=side, call=call, utc_ns=t, reported_stack=bool(frames),
                                     pcs_leaf_first=' '.join(hex(pc) if pc else '?' for pc, _ in frames),
                                     symbols_leaf_first=' | '.join(labels)))
        require(counts[1] > 0, f'{side}: no verified caller stacks inside first build')
        print(f'{side} first build: {counts[1]} caller stacks, {mapped[1]} with a mapped nmethod. '
              'No mapped frames means the JIT-path question is unresolved.')
    args.out.mkdir(parents=True, exist_ok=False)
    save(args.out / 'builds.tsv', metrics)
    save(args.out / 'operations.tsv', operations)
    save(args.out / 'samples.tsv', observations)
    checks = ('executed test order', 'Surefire suite order', 'build contexts', 'application coverage')
    differences = [label for i, label in enumerate(checks) if pair[0][i] != pair[1][i]]
    require(not differences, f'Individual observations retained; no paired inference: {", ".join(differences)} differ')
    print(f'{args.out}: matched test order and contexts; counts are for complete covered intervals only.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for platform in ('windows', 'mac'):
        parser.add_argument('--'+platform, type=Path, required=True)
        parser.add_argument('--'+platform+'-plan', type=int, required=True)
    parser.add_argument('--out', type=Path, required=True)
    for name in ('image', 'pdb', 'pdbutil'):
        parser.add_argument('--'+name, type=Path)
    args = parser.parse_args()
    if len({bool(args.image), bool(args.pdb), bool(args.pdbutil)}) != 1:
        parser.error('Supply --image, --pdb and --pdbutil together for exact Windows native symbols')
    analyze(args)
