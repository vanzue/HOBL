"""Capture checks for operators=2 only. The offline scheduler/PMC gate is separate."""
import csv
import json
import re
from pathlib import Path
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
PIN = json.loads((HERE / 'pilot.json').read_text(encoding='utf-8'))
BASE = {'add1': 1048579, 'add8': 6291459, 'idx1': 262147, 'idx8': 2097155,
        'load_feedback': 4194307, 'load_duplicate': 4194307, 'load_bypass': 4194307}
PHASES = [('empty', 0), ('N', 1), ('2N', 2), ('4N', 4)]
BLOCKS = (1, 2)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def rows(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def verify_code(r):
    ref = PIN['kernels'][r['kernel']]
    require(int(r['code_bytes']) == ref['bytes'] and r['code_sha256'] == ref['sha256']
            and r['input_sha256'] == ref['input'] and int(r['pc'], 16) % 64 == 0
            and int(r['buffer'], 16) % 16384 == 0, 'Pilot kernel or input mismatch')


def verify_smoke(out):
    data = rows(out / 'smoke.csv')
    require(len(data) == 11 and {r['kernel'] for r in data} == PIN['kernels'].keys(), 'Incomplete pilot smoke')
    for r in data:
        verify_code(r)
        require(r['phase'] == 'smoke' and r['checksum'] == PIN['kernels'][r['kernel']]['check'], 'Bad smoke result')


def verify_block(folder, block, mac):
    data = rows(folder / 'windows.csv')
    order = list(BASE) if block == 1 else list(reversed(BASE))
    phases = PHASES if block == 1 else list(reversed(PHASES))
    require(block in BLOCKS and len(data) == 28, 'Missing pilot windows')
    require(len({(r['pid'], r['kernel_tid'], r['buffer'], r['ns_num'], r['ns_den']) for r in data}) == 1,
            'Inconsistent pilot clock/thread')
    total = 0.0
    for i, r in enumerate(data):
        pos, index = divmod(i, 4)
        name = order[pos]
        phase, scale = phases[index]
        n = scale * BASE[name]
        verify_code(r)
        require((int(r['block']), r['suite'], r['id'], r['kernel'], r['phase'], int(r['position'])) ==
                (block, 'pilot', name, name, phase, pos), 'Wrong pilot sequence')
        load = name.startswith('load_')
        require(int(r['iterations']) == n and int(r['operations']) == (n if load else 64*n)
                and int(r['model_instructions']) == ((12*n+18 if load else 66*n+21) if n else 0), 'Bad work model')
        require(r['ac_before'] == r['ac_after'] == '1', 'AC required')
        require(int(r['lead_iterations']) == (6291456 if mac else 65536), 'Warm burst changed')
        require(int(r['pre_tick']) < int(r['start_tick']) < int(r['body_start']) <= int(r['body_end'])
                <= int(r['end_tick']) < int(r['post_tick']), 'Bad marker order')
        if mac:
            require(all(int(r[k] or 0) > 0 for k in ('self_cycles', 'self_instructions')), 'No full counters')
            if n:
                require(all(int(r[k] or 0) > 0 for k in ('body_cycles', 'body_instructions')), 'No body counters')
        else:
            require(r['start_core'] == r['end_core'] == '19', 'CPU19 endpoints required')
        if n:
            total += (int(r['body_end']) - int(r['body_start'])) * int(r['ns_num']) / int(r['ns_den']) / 1e9
    return total


def verify_bursts(folder, block):
    data = rows(folder / 'windows.csv')
    require(block in BLOCKS and len(data) == 40, 'Expected five complete ADD bursts')
    require(len({(r['pid'], r['kernel_tid'], r['buffer'], r['ns_num'], r['ns_den']) for r in data}) == 1,
            'Unexpected thread or clock change')
    sequence = [(op, phase, scale) for op in ('add1', 'add8') for phase, scale in PHASES]
    total = 0.0
    previous = 0
    for rep in range(5):
        part = data[8*rep:8*rep+8]
        order = sequence[::-1] if (rep+block-1) % 2 else sequence
        keys = ('pre_tick', 'start_tick', 'end_tick', 'post_tick', 'pre_utc_ns', 'start_utc_ns',
                'end_utc_ns', 'post_utc_ns', 'self_cycles', 'self_instructions')
        require(len({tuple(r[k] for k in keys) for r in part}) == 1, 'Burst boundaries disagree')
        first = part[0]
        pre, start, end, post = [int(first[k]) for k in keys[:4]]
        require(previous < pre < start < end < post, 'Burst order')
        previous = start
        for i, (r, (op, phase, scale)) in enumerate(zip(part, order)):
            verify_code(r)
            n = scale * (BASE[op] if rep == 4 else {'add1': 65539, 'add8': 393219}[op])
            require((int(r['block']), int(r['position']), r['suite'], r['kernel'], r['id'], r['phase']) ==
                    (block, rep*8+i, 'burst', op, op, phase), 'Wrong ADD schedule')
            require((int(r['iterations']), int(r['lanes']), int(r['operations']), int(r['model_instructions'])) ==
                    (n, int(op[-1]), n*64, 66*n+21 if n else 0), 'Wrong ADD quantity')
            require(r['ac_before'] == r['ac_after'] == '1' and int(r['lead_iterations']) == 6291456,
                    'Power or warmup changed')
            a, b = int(r['body_start']), int(r['body_end'])
            require(previous <= a < b <= end, 'Missing or overlapping ADD interval')
            previous = b
            if n:
                require(int(r['body_cycles']) > 0 and int(r['body_instructions']) > 0, 'Missing self counts')
                total += (b-a) * int(r['ns_num']) / int(r['ns_den']) / 1e9
        for k in ('instructions', 'cycles'):
            require(int(first['self_'+k]) > sum(int(r['body_'+k]) for r in part), 'Invalid outer counter')
        previous = post
    return total


def verify_archive(root, mac, burst=False):
    require(not burst or mac, 'ADD burst mode is Mac-only')
    out = Path(root) / 'arm64-operators'
    verify_smoke(out)
    machine = json.loads((out / 'machine.json').read_text(encoding='utf-8-sig'))
    require(machine['os'] == ('Darwin' if mac else 'Windows'), 'Unexpected capture host')
    if not mac:
        cpu = {int(r['cpu']): r for r in rows(out / 'topology.csv')}
        require(set(cpu) == set(range(20)) and cpu[19]['efficiency'] == '1', 'Expected CPU19 X925')
        require(machine['overlay_before'] == machine['overlay_after'] == 'ded574b5-45a0-4f42-8737-46345c09c238',
                'Best Performance overlay not verified')
    total = 0.0
    for block in BLOCKS:
        folder = out / (('burst' if burst else 'pilot') + f'-{block:02d}')
        total += verify_bursts(folder, block) if burst else verify_block(folder, block, mac)
        if mac:
            trace = folder / 'operators.trace.zip'
            tables = {t.get('schema') for t in ET.parse(folder / 'toc.xml').iter('table')}
            require({'thread-info', 'CoreTypeByThread', 'kdebug-counters-with-kdebug-sample'} <= tables,
                    'Missing Instruments schema')
        else:
            trace = folder / 'operators.etl'
            during = (folder / 'sessions-during.txt').read_text(encoding='utf-8-sig')
            require(during.count('Logger Id') == 1 and sorted(re.findall(r'(\w+)\(\d+\)', during)) ==
                    ['CycleCount', 'InstructionRetired'], 'Unexpected PMC session')
        require(trace.stat().st_size > 0, 'Empty pilot trace')
    name = 'mac_arm64_compute' if mac else 'arm64_compute'
    key, seconds = (Path(root) / (name + '_results.csv')).read_text(encoding='utf-8-sig').strip().split(',')
    require(key == 'scenario_runtime' and abs(float(seconds) - total) < 1e-8, 'Pilot duration mismatch')
    return total
