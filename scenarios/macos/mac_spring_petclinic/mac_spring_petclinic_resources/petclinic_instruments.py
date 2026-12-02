"""Prepare Instruments outside measurement; record CPU and named file I/O in one pass."""
import ctypes
import csv
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET


def query(args, env=None):
    p = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    return p.stdout.strip() if p.returncode == 0 else ''


def developer_dirs():
    selected = query(['/usr/bin/xcode-select', '-p'])
    found = query(['/usr/bin/mdfind', 'kMDItemCFBundleIdentifier == "com.apple.dt.Xcode"']).splitlines()
    apps = [Path(p) for p in found]
    for base in (Path('/Applications'), Path.home() / 'Applications'):
        apps.extend(sorted(base.glob('Xcode*.app')))
    return list(dict.fromkeys(filter(None, [os.environ.get('DEVELOPER_DIR'), selected,
                                            *(str(p / 'Contents/Developer') for p in apps)])))


def resolve(prepare, preflight=False):
    dirs = developer_dirs()
    full = [d for d in dirs if (Path(d) / 'usr/bin/xcodebuild').is_file()
            and (Path(d).parent / 'Info.plist').is_file()]
    if not full and prepare:
        # Use the signed-in lab account. Never run a discovered Homebrew program as root.
        if os.geteuid() == 0:
            raise RuntimeError('Provision Xcode through MDM or run prep as the signed-in lab user')
        if preflight:
            print('No full Xcode found; checking existing noninteractive sudo authorization', flush=True)
            status = subprocess.run(['/usr/bin/sudo', '-n', '-v'], stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=15)
            if status.returncode:
                raise RuntimeError('Cannot validate sudo noninteractively. No install attempted. '
                                   'Provision full Xcode through lab management.')
        mas = shutil.which('mas')
        if not mas:
            brew = shutil.which('brew') or next((p for p in ('/opt/homebrew/bin/brew', '/usr/local/bin/brew')
                                                 if os.access(p, os.X_OK)), None)
            if not brew:
                raise RuntimeError('No Homebrew/mas: provision full Xcode through lab management')
            prefix = Path(subprocess.check_output([brew, '--prefix'], text=True).strip())
            mas = prefix / 'bin/mas'
            if not mas.is_file():
                subprocess.run([brew, 'install', 'mas'], check=True, timeout=600, stdin=subprocess.DEVNULL,
                               env=dict(os.environ, NONINTERACTIVE='1', HOMEBREW_NO_AUTO_UPDATE='1'))
        print('Installing full Xcode before benchmark measurement', flush=True)
        subprocess.run([mas, 'install', '497799835'], stdin=subprocess.DEVNULL, check=True, timeout=3600)
        full = developer_dirs()
    for dev in full:
        env = dict(os.environ, DEVELOPER_DIR=dev)
        if not (Path(dev) / 'usr/bin/xcodebuild').is_file():
            continue
        if prepare:
            ready = subprocess.run(['/usr/bin/xcodebuild', '-checkFirstLaunchStatus'], env=env,
                                   stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
            if ready.returncode:
                # Requires an authorized installation; do not accept licenses or change global selection.
                subprocess.run(['/usr/bin/xcodebuild', '-runFirstLaunch'], env=env, check=True,
                               stdin=subprocess.DEVNULL, timeout=900)
        exe = query(['/usr/bin/xcrun', '--find', 'xctrace'], env)
        if not exe:
            continue
        templates = {s.strip() for s in query([exe, 'list', 'templates'], env).splitlines()}
        tools = {s.strip() for s in query([exe, 'list', 'instruments'], env).splitlines()}
        for cpu in ('Time Profiler', 'CPU Profiler'):
            if 'File Activity' in templates and cpu in tools:
                return exe, env, ['--template', 'File Activity', '--instrument', cpu]
        if 'Time Profiler' in templates and 'File Activity' in tools:
            return exe, env, ['--template', 'Time Profiler', '--instrument', 'File Activity']
    raise RuntimeError('Full Xcode with both CPU profiling and File Activity is required. '
                       'Verify lab App Store authorization, first-launch setup and Instruments permissions.')


def capture(exe, env, instruments, path, command):
    lib = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
    notice = 'hobl.petclinic.' + uuid.uuid4().hex
    token, state = ctypes.c_int(), ctypes.c_int()
    if lib.notify_register_check(notice.encode(), ctypes.byref(token)):
        raise RuntimeError('Cannot register Instruments readiness notification')
    try:
        if lib.notify_check(token, ctypes.byref(state)):
            raise RuntimeError('Cannot prime Instruments readiness notification')
        rec = subprocess.Popen([exe, 'record', '--no-prompt', *instruments, '--all-processes',
                                '--output', path, '--notify-tracing-started', notice], env=env)
        try:
            deadline = time.monotonic() + 90
            while rec.poll() is None and time.monotonic() < deadline:
                if lib.notify_check(token, ctypes.byref(state)):
                    raise RuntimeError('Instruments readiness check failed')
                if state.value:
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError('Instruments did not start; workload not launched')
            subprocess.run(command, check=True)
            if rec.poll() is not None:
                raise RuntimeError('Recording ended before workload completion')
        finally:
            if rec.poll() is None:
                rec.send_signal(signal.SIGINT)
                try:
                    rec.wait(timeout=180)
                except subprocess.TimeoutExpired:
                    rec.kill()
                    rec.wait()
                    raise RuntimeError('Instruments did not finalize trace')
    finally:
        lib.notify_cancel(token)


def verify_tables(exe, env, trace, toc, pmu=False):
    schemas = {t.get('schema', '') for t in ET.parse(toc).iter('table')}
    verified = []
    checks = [
        ('CPU', sorted(s for s in schemas if s in ('time-profile', 'cpu-profile', 'time-sample'))),
        ('file I/O', sorted(s for s in schemas if 'file' in s and any(
            tag in s for tag in ('activ', 'access', 'operation', 'read', 'write', 'event', 'io')))),
    ]
    if pmu:
        checks.append(('PMU', sorted(s for s in schemas if 'counter' in s or 'pmc' in s)))
    for label, candidates in checks:
        for schema in candidates:
            xpath = f'/trace-toc/run/data/table[@schema="{schema}"]'
            with tempfile.TemporaryFile() as output:
                subprocess.run([exe, 'export', '--input', trace, '--xpath', xpath], env=env,
                               stdout=output, check=True, timeout=600)
                output.seek(0)
                if any(node.tag == 'row' for _, node in ET.iterparse(output, events=('start',))):
                    print(f'{label} evidence: {schema}', flush=True)
                    verified.append(f'{label}={schema}')
                    break
        else:
            raise RuntimeError(f'Missing nonempty {label} table; see {toc}')
    return verified


def pmu_smoke(java, data):
    if not java.is_file():
        raise RuntimeError(f'Missing PetClinic JDK: {java}')
    exe = query(['/usr/bin/xcrun', '--find', 'xctrace'])
    if not exe or 'CPU Counters' not in {t.strip() for t in query([exe, 'list', 'templates']).splitlines()}:
        raise RuntimeError('Built-in CPU Counters template unavailable to the HOBL account')
    out = data / ('pmu-smoke-' + uuid.uuid4().hex)
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / 'java.trace'
        subprocess.run([exe, 'record', '--no-prompt', '--template', 'CPU Counters', '--output', trace,
                        '--launch', '--', java, '-Xshare:off', '-Xcomp', '-version'], check=True, timeout=120)
        subprocess.run(['/usr/bin/ditto', '-c', '-k', '--keepParent', trace, out / 'java.trace.zip'],
                       check=True, timeout=120)
        toc = out / 'toc.xml'
        subprocess.run([exe, 'export', '--input', trace, '--toc', '--output', toc], check=True, timeout=120)
        schemas = sorted({t.attrib['schema'] for t in ET.parse(toc).iter('table') if t.get('schema')})
        if not schemas:
            raise RuntimeError('CPU Counters trace exported no table schemas')
        for i, schema in enumerate(schemas):
            if any(k in schema.lower() for k in ('counter', 'pmc', 'cpc', 'cycle', 'instruction')):
                subprocess.run([exe, 'export', '--input', trace, '--xpath',
                                f'/trace-toc/run/data/table[@schema="{schema}"]',
                                '--output', out / f'table-{i}.xml'], check=True, timeout=120)
        print('CPU Counters discovery only; inspect exported rows before attributing counts to threads. '
              'Schemas: ' + ', '.join(schemas), flush=True)


def main(args):
    if sys.platform == 'darwin' and args == ['pmu-smoke']:
        pmu_smoke(Path(__file__).resolve().parent / 'petclinic-full-main-6feeae0/jdk/bin/java',
                  Path('/Users/Shared/hobl_data'))
        return
    pmu = args[-1:] == ['--pmu']
    if pmu:
        args = args[:-1]
    preparing = args in (['prepare'], ['prepare-only'])
    if sys.platform != 'darwin' or not (preparing or
            len(args) >= 3 and args[0] == 'record' and args[3:] in ([], ['--hibernate'])):
        raise ValueError('On macOS use prepare, or record RUNNER LOOP')
    exe, env, instruments = resolve(preparing, preflight=args == ['prepare-only'])
    if pmu:
        template = 'CPU Counters'
        if template not in (line.strip() for line in query([exe, 'list', 'templates'], env).splitlines()):
            raise RuntimeError(f'Missing built-in {template} Instruments template')
        # Preserve the paired CPU and file activity instruments when changing the base template.
        instruments = ['--template', template, '--instrument', instruments[1], '--instrument', instruments[3]]
    print(f"Instruments: {exe}; {' '.join(instruments)}", flush=True)
    if preparing:
        if args == ['prepare-only']:
            templates = query([exe, 'list', 'templates'], env).splitlines()
            print('Built-in CPU Counters template listed:',
                  any(t.strip() == 'CPU Counters' for t in templates), flush=True)
        return
    data = Path('/Users/Shared/hobl_data')
    name = 'petclinic-' + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix=name) as tmp:
        trace = Path(tmp) / (name + '.trace')
        focus_pmu = pmu and '--hibernate' in args[3:]
        pattern = f'round-{int(args[2])}-*/phaseclock-*/hibernate-windows.tsv'
        existing = set(data.glob(pattern)) if focus_pmu else set()
        capture(exe, env, instruments, trace, [sys.executable, args[1], args[2], '--phase-probe', *args[3:],
                                                *(['--mac-pmu'] if focus_pmu else [])])
        # Preserve bundle internals and long filenames when transferred by the Windows controller.
        subprocess.run(['/usr/bin/ditto', '-c', '-k', '--keepParent', trace, data / (name + '.trace.zip')], check=True)
        toc = data / (name + '.toc.xml')
        subprocess.run([exe, 'export', '--input', trace, '--toc', '--output', toc], env=env, check=True)
        if focus_pmu:
            from petclinic_pmu import counter_windows, utc_ns
            windows_file, = set(data.glob(pattern)) - existing
            with windows_file.open() as stream:
                windows = list(csv.DictReader(stream, delimiter='\t'))
            with windows_file.with_name('fork-spans.tsv').open() as stream:
                tids = {(r['pid'], r['os_tid'], r['id']): int(r['item'][8:])
                        for r in csv.DictReader(stream, delimiter='\t') if r['item'].startswith('mac_tid=')}
            for w in windows:
                w['kernel_tid'] = tids[w['pid'], w['os_tid'], w['span_id']]
            raw = Path(tmp) / 'switches.xml'
            subprocess.run([exe, 'export', '--input', trace, '--xpath',
                            '/trace-toc/run/data/table[@schema="kdebug-counters-with-kdebug-sample"]',
                            '--output', raw], env=env, check=True, timeout=600)
            counter_windows(raw, utc_ns(ET.parse(toc).findtext('.//start-date')), windows,
                            windows_file.with_name('hibernate-pmu.tsv'))
        tables = verify_tables(exe, env, trace, toc, pmu)
        (data / (name + '.tables.txt')).write_text('\n'.join(tables) + '\n')


if __name__ == '__main__':
    main(sys.argv[1:])
