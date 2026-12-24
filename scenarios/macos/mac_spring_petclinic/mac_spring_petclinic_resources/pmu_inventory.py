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
EVENT_KEYS = ('events', 'event_list', 'eventlist', 'pmu_events')
COUNTER = re.compile(r'CPU|counter|bottleneck|PMU|PMC|cache|branch|instruction|processor trace|cycle|hardware event', re.I)
XCODE = re.compile(r'/Applications/Xcode[^/]*\.app/Contents/Developer')


def run_query(args, developer=None, seconds=15):
    env = dict(os.environ, LC_ALL='C', LANG='C')
    if developer:
        env['DEVELOPER_DIR'] = developer
    try:
        result = subprocess.run(args, env=env, capture_output=True, text=True, errors='replace',
                                timeout=seconds, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as error:
        return type(error).__name__, '', ''
    return result.returncode, result.stdout, result.stderr


def query(args, developer=None, seconds=15):
    rc, out, err = run_query(args, developer, seconds)
    return rc, (out + '\n' + err).strip()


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
    result.update(keys=list(catalog), catalog_name=catalog.get('name'),
                  version=as_json(catalog.get('version')), internal=catalog.get('internal'))
    system = catalog.get('system')
    cpu = system.get('cpu') if isinstance(system, dict) else None
    # Do not filter by name or by the size of the enclosing 'system' dictionary.
    # Fixed counters, unnumbered entries, masks and aliases matter as much as numbered events.
    for prefix, section in (('system.cpu.', cpu), ('', catalog)):
        if not isinstance(section, dict):
            continue
        for key in EVENT_KEYS:
            events = section.get(key)
            if not isinstance(events, (list, dict)) or not events:
                continue
            metadata = {k: as_json(v) for k, v in section.items() if k not in EVENT_KEYS and k != 'system'}
            return dict(result, status='parsed', source=prefix + key, metadata=metadata,
                        event_count=len(events), events=as_json(events))
    return dict(result, status='no-event-list', cpu_keys=list(cpu) if isinstance(cpu, dict) else [])


def catalog_name(hw):
    fields = ('hw.cputype', 'hw.cpusubtype', 'hw.cpufamily')
    return 'cpu_' + '_'.join(format(int(hw[key]) & 0xffffffff, 'x') for key in fields) + '.plist'


def host_catalog(folder, hw):
    try:
        name = catalog_name(hw)
    except (KeyError, TypeError, ValueError):
        return dict(status='unknown-cpu')
    path = folder / name
    try:
        if path.is_symlink() or not path.is_file():
            return dict(file=name, status='not-regular-file')
        if path.stat().st_size > 1024 * 1024:
            return dict(file=name, status='oversize')
        return summarize_catalog(path.read_bytes(), name)
    except (OSError, ValueError, TypeError, plistlib.InvalidFileException) as exc:
        return dict(file=name, status=type(exc).__name__)


def cpu_options(location, developer, queries):
    # Accept only a documented, targetless display query. No recording fallback or retry.
    help_text = ' '.join(queries['record']['lines'])
    if (queries['record']['status'] != 0 or queries['templates']['status'] != 0
            or 'When --show-recording-options is provided, no recording is started' not in help_text
            or 'CPU Counters' not in queries['templates']['lines']):
        return dict(status='not-queried', reason='required help text or template missing')
    args = ['record', '--template', 'CPU Counters', '--show-recording-options']
    rc, out, err = run_query([location, *args], developer, seconds=60)
    # Keep JSON separate from warnings. Even an empty or non-JSON reply is useful evidence.
    result = dict(status=rc, args=args)
    for key, data in (('stdout', out), ('stderr', err)):
        data = data.replace('\\/', '/') if '\\/Users\\/' in data else data
        if '/Users/' in data:
            result[key + '_redacted'] = True
            data = re.sub(r'/Users/[^\s"\']+', '<user-path>', data)
        result[key + '_truncated'] = len(data) > 1024 * 1024
        result[key] = data[:1024 * 1024]
    return result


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
            # Only version, help and lists here; no device enumeration or user paths.
            lines = [v.strip() for v in result.splitlines() if v.strip() and '/Users/' not in v]
            if topic in ('templates', 'instruments'):
                lines = [x for x in lines if COUNTER.search(x)]
            tool['queries'][topic] = dict(status=rc, lines=lines[:170])
        if tool['bundle'] == 'Xcode.app':
            tool['cpu_options'] = cpu_options(location, dev, tool['queries'])
        reports.append(tool)
    return reports


def main():
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        raise RuntimeError('Expected native macOS ARM64')
    if OUTPUT.exists():
        raise FileExistsError('Inventory output already exists')
    report = dict(schema=2, os=platform.mac_ver()[0], hardware=hardware(),
                  source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    report['kpep'] = host_catalog(KPEP, report['hardware'])
    report['xcode'] = instruments()
    with OUTPUT.open('x', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print('PMU INVENTORY COMPLETE', flush=True)


if __name__ == '__main__':
    main()
