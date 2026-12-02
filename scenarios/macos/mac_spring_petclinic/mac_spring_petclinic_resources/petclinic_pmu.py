import csv
from datetime import datetime
import re
import xml.etree.ElementTree as ET


def utc_ns(value):
    match = re.fullmatch(r'(.{19})(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)', value)
    if not match:
        raise ValueError('Invalid trace timestamp: ' + value)
    whole, fraction, zone = match.groups()
    sec = int(datetime.fromisoformat(whole + zone.replace('Z', '+00:00')).timestamp())
    return sec * 1_000_000_000 + int((fraction or '').ljust(9, '0'))


def counter_windows(xml, origin, windows, output, intervals_file=None):
    # xctrace's exported UTC start-date has millisecond precision.
    margin = 1_000_000
    windows = sorted(windows, key=lambda w: utc_ns(w['start_utc']))
    targets = {}
    accepted = []
    for w in windows:
        key = int(w['pid']), int(w['kernel_tid'])
        targets.setdefault(key, []).append((w, utc_ns(w['start_utc']) - origin, utc_ns(w['end_utc']) - origin))
        w.update(intervals=0, boundary_intervals=0, covered_ns=0, instructions=0, cycles=0)
    refs, active = {}, {}
    def value(el):
        if el is None:
            return '0'
        return refs[el.get('ref')] if 'ref' in el.attrib else refs.get(el.get('id'), el.text)
    selected = {'event-time', 'core', 'thread', 'tid', 'process', 'pid', 'kdebug-class',
                'kdebug-subclass', 'kdebug-code', 'kdebug-arg'}
    parents = []
    for event, el in ET.iterparse(xml, events=('start', 'end')):
        if event == 'start':
            parents.append(el)
            continue
        parents.pop()
        if el.tag in selected and 'id' in el.attrib:
            if el.tag == 'thread':
                refs[el.get('id')] = (value(el.find('process')), value(el.find('tid')))
            elif el.tag == 'process':
                refs[el.get('id')] = value(el.find('pid'))
            else:
                refs[el.get('id')] = el.text
        if el.tag != 'row':
            continue
        def field(name):
            node = el.find(name)
            return refs[node.get('id')] if node.get('id') else value(node)
        if (field('kdebug-class'), field('kdebug-code')) == ('12', '1'):
            sub = field('kdebug-subclass')
            if sub in ('1', '5'):
                core = field('core')
                thread = tuple(map(int, field('thread')))
                t = int(field('event-time'))
                # XNU recount_log_switch_thread[_on]: arg1 = insns, arg2 = cycles.
                ins, cyc = (int(value(a)) for a in el.findall('kdebug-arg')[:2])
                previous = active.pop(core, None)
                if sub == '5' and thread in targets:
                    active[core] = (thread, t, ins, cyc)
                elif sub == '1' and previous and previous[0] == thread:
                    _, start, before_ins, before_cyc = previous
                    for w, lo, hi in targets[thread]:
                        if start >= hi + margin or t <= lo - margin:
                            continue
                        if start < lo + margin or t > hi - margin:
                            w['boundary_intervals'] += 1
                            continue
                        if t <= start or cyc <= before_cyc or ins < before_ins:
                            raise ValueError('Invalid same-core counter interval')
                        w['intervals'] += 1
                        w['covered_ns'] += t - start
                        w['instructions'] += ins - before_ins
                        w['cycles'] += cyc - before_cyc
                        if intervals_file is not None:
                            accepted.append((w['pid'], w['kernel_tid'], w['span_id'], core, origin+start,
                                             origin+t, ins-before_ins, cyc-before_cyc))
        parents[-1].remove(el)
    with output.open('x', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(windows[0]), delimiter='\t')
        writer.writeheader()
        if intervals_file is not None:
            for w in windows:
                if not w['intervals']:
                    w['instructions'] = w['cycles'] = None
        writer.writerows(windows)
    if intervals_file is not None:
        with intervals_file.open('x', newline='') as stream:
            ledger = csv.writer(stream, delimiter='\t')
            ledger.writerow(('pid', 'kernel_tid', 'span_id', 'core', 'start_utc_ns', 'end_utc_ns', 'instructions', 'cycles'))
            ledger.writerows(accepted)
    if not windows[0]['instructions']:
        raise RuntimeError('No attributable instructions inside first Hibernate window')
