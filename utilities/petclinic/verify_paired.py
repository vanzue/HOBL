"""Verify a single archived diagnostic pair on a Windows analysis host with xperf."""
import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET
import zipfile


def require(ok, message):
    if not ok:
        raise ValueError(message)


def one(root, pattern):
    paths = list(root.glob(pattern))
    require(len(paths) == 1, f'{root}: expected exactly one {pattern}, found {len(paths)}')
    return paths[0]


def workload(root, plan, windows):
    require((root / '.PASS').exists(), f'{root}: no PASS marker')
    log = (root / 'hobl.log').read_text(encoding='utf-8-sig', errors='replace')
    require(re.search(rf'dashboard_plan_id\s*=\s*{plan}\b', log) and 'Posting status PASS' in log,
            f'{root}: wrong plan or workload did not pass')
    round_dir = one(root, 'round-*')
    probe = one(round_dir, 'phaseclock*')
    with (probe / 'commands.csv').open(encoding='utf-8-sig') as f:
        clocks = list(csv.DictReader(f))
    require([c['phase'] for c in clocks] == ['package', 'test'] and all(
        int(c['wall_ns']) > 0 and int(c['start_utc_ms']) < int(c['end_utc_ms']) for c in clocks),
        f'{probe}: incomplete phase clocks')
    pids = []
    operations = set()
    for role in ('package', 'test', 'fork'):
        with (probe / (role + '.jfr')).open('rb') as f:
            require(f.read(4) == b'FLR\0', f'{probe}: invalid {role}.jfr')
        with (probe / (role + '-spans.tsv')).open(encoding='utf-8-sig') as f:
            ids = {int(r['pid']) for r in csv.DictReader(f, delimiter='\t') if r['role'] == role}
        require(len(ids) == 1, f'{probe}: missing or mixed {role} PID')
        with (probe / (role + '-file-io.tsv')).open(encoding='utf-8-sig') as f:
            found = {r['event'] for r in csv.DictReader(f, delimiter='\t')
                     if r['role'] == role and int(r['pid']) in ids and r['path'] and int(r['bytes']) > 0}
        require(found, f'{probe}: no named file activity for {role}')
        operations.update(found)
        pids.extend(ids)
    require({'jdk.FileRead', 'jdk.FileWrite'} <= operations, f'{probe}: missing workload reads or writes')
    require((probe / 'jacoco.exec').stat().st_size > 0, f'{probe}: empty JaCoCo data')
    if windows:
        placement = dict(line.split('=', 1) for line in (round_dir / 'placement.txt').read_text(
            encoding='utf-8-sig').splitlines() if '=' in line)
        require(placement.get('filesystem') == 'ReFS' and all(placement.get(k, '').upper().startswith('E:\\')
                for k in ('workspace', 'localRepository', 'java.home', 'user.home', 'java.io.tmpdir')),
                f'{round_dir}: incomplete E: ReFS placement')
        runtime = tuple(placement[k] for k in ('java.runtime.version', 'java.vendor', 'os.arch'))
    else:
        import json
        placement = json.loads((round_dir / 'placement.json').read_text())
        require(placement['filesystem'].lower() == 'apfs', f'{round_dir}: not APFS')
        runtime = tuple(placement[k] for k in ('java_runtime', 'java_vendor', 'arch'))
    with zipfile.ZipFile(probe / 'tests.zip') as archive:
        suites = [ET.fromstring(archive.read(p)) for p in archive.namelist() if p.endswith('.xml')]
    cases = sorted((t.get('classname'), t.get('name'), tuple(x.tag for x in t if x.tag in
                    ('skipped', 'failure', 'error'))) for s in suites for t in s.iter('testcase'))
    require(len(cases) == 56 and sum('skipped' in status for _, _, status in cases) == 2 and
            all(not {'failure', 'error'}.intersection(status) for _, _, status in cases), 'Unexpected test suite')
    require(placement.get('revision') == '6feeae0f13e0e258eedc99832416b42bb13779b1', 'Unexpected revision')
    return clocks, pids, cases, runtime


def verify_etl(etl, clocks, pids):
    def report(*args):
        return subprocess.check_output(['xperf', '-i', str(etl), '-a', *args], text=True, errors='replace')

    times = report('tracestats')
    for name in ('Events', 'Buffers'):
        require(re.search(rf'Total # Lost {name}\s*:\s*0\b', times), f'ETL lost {name.lower()}')
    def utc_ms(label):
        m = re.search(rf'{label} time \(UTC\)\s*:\s*(\d{{4}}/\d\d/\d\d:\d\d:\d\d:\d\d\.\d+)', times)
        require(m, f'Missing {label} timestamp in ETL')
        utc = datetime.strptime(m[1][:26], '%Y/%m/%d:%H:%M:%S.%f').replace(tzinfo=timezone.utc)
        return utc.timestamp() * 1000
    require(utc_ms('Start') <= int(clocks[0]['start_utc_ms']) and
            utc_ms('End') >= int(clocks[-1]['end_utc_ms']), 'ETL does not cover both measured commands')
    inventory = report('tracestats', '-detail', 'stack')
    for event in ('Sampled Profile', 'Thread: CSwitch', 'Thread: ReadyThread', 'FileIo: Read', 'FileIo: Write'):
        require(re.search(rf'\b{re.escape(event)}\s+[1-9]\d*\s*$', inventory, re.I | re.M),
                f'ETL missing {event} with stacks')
    samples = report('profile', '-detail')
    for pid in pids:
        require(re.search(rf'java\.exe\s*\(\s*{pid}\s*\),.*\bjvm\.dll', samples, re.I),
                f'No JVM CPU samples in ETL for PID {pid}')


def main(args):
    win = workload(args.windows, args.windows_plan, True)
    mac = workload(args.mac, args.mac_plan, False)
    require(win[2] == mac[2], 'Windows/macOS case manifests differ')
    require(win[3] == mac[3], f'Fork JDK/vendor/architecture mismatch: Windows={win[3]}, Mac={mac[3]}')
    verify_etl(one(args.windows, '*.etl'), *win[:2])
    trace = one(args.mac, 'petclinic-*.trace.zip')
    require(zipfile.is_zipfile(trace), 'Invalid Instruments archive')
    with zipfile.ZipFile(trace) as z:
        require(any('.trace/' in f.filename and f.file_size for f in z.infolist()) and z.testzip() is None,
                'Empty or damaged Instruments archive')
    toc = trace.with_suffix('').with_suffix('.toc.xml')
    require(toc.is_file() and next(ET.parse(toc).iter('table'), None) is not None, 'Missing Instruments table inventory')
    evidence = trace.with_suffix('').with_suffix('.tables.txt').read_text().splitlines()
    require(any(s.startswith('CPU=') for s in evidence) and any(s.startswith('file I/O=') for s in evidence),
            'No verified CPU/file I/O tables')
    for label, (clocks, pids, _, runtime) in [('Windows', win), ('macOS', mac)]:
        print(label, {r['phase']: int(r['wall_ns']) / 1e9 for r in clocks}, runtime, 'JVM PIDs:', *pids)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for platform in ('windows', 'mac'):
        parser.add_argument('--' + platform, type=Path, required=True)
        parser.add_argument('--' + platform + '-plan', type=int, required=True)
    main(parser.parse_args())
