# Copyright (c) Microsoft. Licensed under the MIT license.
"""Read-only Mac PMU capabilities. No recording, framework calls, workload or configuration writes."""
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import subprocess
import sys


OUTPUT = Path('/Users/Shared/hobl_data/pmu-inventory.json')
KPEP = Path('/usr/share/kpep')
INFO = ('hw.cpufamily', 'hw.cputype', 'hw.cpusubtype', 'hw.cpusubfamily', 'hw.logicalcpu',
        'hw.physicalcpu', 'hw.nperflevels', 'hw.model', 'hw.targettype', 'machdep.cpu.brand_string')
EVENT = re.compile(r'INST|RETIR|CYCL|BRANCH|MISP|PRED|CACHE|L1[DI]|L2|L3|LLC|REFILL|MISS|TLB|STALL|UOP|FETCH|FLUSH|FRONT.?END|BACK.?END', re.I)
COUNTER = re.compile(r'CPU|counter|bottleneck|PMU|PMC|cache|branch|instruction|processor trace|cycle|hardware event', re.I)
XCODE = re.compile(r'/Applications/Xcode[^/]*\.app/Contents/Developer')


def query(args, developer=None, seconds=15):
    env = dict(os.environ, LC_ALL='C', LANG='C')
    if developer:
        env['DEVELOPER_DIR'] = developer
    try:
        result = subprocess.run(args, env=env, capture_output=True, text=True, errors='replace',
                                timeout=seconds, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as error:
        return type(error).__name__, ''
    return result.returncode, (result.stdout + '\n' + result.stderr).strip()


def hardware():
    fields = {}
    for key in INFO + tuple('hw.perflevel%d.%s' % (n, k) for n in range(4)
                            for k in ('name', 'logicalcpu', 'physicalcpu', 'l1icachesize', 'l1dcachesize', 'l2cachesize')):
        status, value = query(['/usr/sbin/sysctl', '-n', key])
        if status == 0 and len(value) < 128:
            fields[key] = value
    return fields


def as_json(value, depth=0):
    if isinstance(value, bytes):
        return {'length':len(value), 'hex':value.hex() if len(value) <= 32 else None}
    if depth > 6:
        return '<nested>'
    if isinstance(value, dict):
        return {str(k):as_json(v, depth+1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [as_json(v, depth+1) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)[:200]


def summarize_catalog(raw, name):
    result = dict(file=name, size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    catalog = plistlib.loads(raw)
    if not isinstance(catalog, dict):
        return dict(result, status='unexpected-root')
    result['keys'] = list(catalog)
    meta, targets = {}, []
    for key, value in catalog.items():
        # Hardware definitions only; never copy entire system files or embedded binaries.
        if key.lower() not in ('events', 'event_list', 'eventlist', 'pmu_events'):
            obj = as_json(value)
            if len(json.dumps(obj)) <= 8192:
                meta[key] = obj
            continue
        if isinstance(value, dict):
            records = value.items()
        elif isinstance(value, list):
            records = enumerate(value)
        else:
            continue
        result['event_count'] = len(value)
        for index, item in records:
            info = as_json(item)
            if EVENT.search(str(index)) or EVENT.search(json.dumps(info)):
                targets.append(dict(key=index, definition=info))
    result.update(status='parsed', metadata=meta, candidates=targets)
    return result


def catalogs(folder):
    try:
        entries = sorted(folder.iterdir())
    except OSError as exc:
        return dict(status=type(exc).__name__, catalogs=[])
    items = []
    for path in entries:
        # Only Apple ARM event catalogs and the corresponding index in this directory.
        if not re.fullmatch(r'[a-zA-Z0-9_.+-]+\.plist', path.name) or path.is_symlink() or not path.is_file():
            continue
        if not re.match(r'(?i)^(?:a\d|m\d|t\d|apple|arm|cpu|index|kpep|events|default|famil)', path.name):
            items.append(dict(file=path.name, status='name-only'))
            continue
        try:
            if path.stat().st_size > 8*1024*1024:
                items.append(dict(file=path.name, status='oversize'))
                continue
            items.append(summarize_catalog(path.read_bytes(), path.name))
        except (OSError, ValueError, TypeError, plistlib.InvalidFileException) as exc:
            items.append(dict(file=path.name, status=type(exc).__name__))
    return dict(status='listed', catalogs=items)


def instruments():
    choices = [None]
    for app in sorted(Path('/Applications').glob('Xcode*.app')):
        dev = str(app/'Contents/Developer')
        if XCODE.fullmatch(dev) and app.is_dir() and not app.is_symlink():
            choices.append(dev)
    reports = []
    used = set()
    for developer in choices:
        rc, location = query(['/usr/bin/xcrun','--no-cache','--find','xctrace'], developer)
        paths = [v.strip() for v in location.splitlines() if v.startswith('/Applications/') and v.endswith('/xctrace')]
        if rc or len(paths) != 1:
            continue
        location = paths[0]
        exe = Path(location)
        dev = location.partition('/Contents/Developer/')[0] + '/Contents/Developer'
        if not XCODE.fullmatch(dev) or not exe.is_file() or exe.name != 'xctrace' or dev in used:
            continue
        used.add(dev)
        tool = dict(bundle=Path(dev).parents[1].name, queries={})
        for topic in ('version', 'overview', 'list', 'record', 'export', 'templates', 'instruments'):
            if topic == 'version':
                args = ['/usr/bin/xcodebuild','-version']
            elif topic == 'overview':
                args = [location, 'help']
            elif topic in ('templates','instruments'):
                args = [location,'list',topic]
            else:
                args = [location,'help',topic]
            rc, result = query(args, dev, seconds=90)
            # Help only: no 'record' invocation, no device enumeration or bundle paths from user locations.
            lines = [v.strip() for v in result.splitlines() if v.strip() and '/Users/' not in v]
            if topic in ('templates', 'instruments'):
                lines = [x for x in lines if COUNTER.search(x)]
            tool['queries'][topic] = dict(status=rc, lines=lines[:170])
        reports.append(tool)
    return reports


def main():
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        raise RuntimeError('Expected native macOS ARM64')
    report = dict(schema=1, os=platform.mac_ver()[0], hardware=hardware(),
                  source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    report['kpep'] = catalogs(KPEP)
    report['xcode'] = instruments()
    with OUTPUT.open('x', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print('PMU INVENTORY COMPLETE', flush=True)


if __name__ == '__main__':
    main()
