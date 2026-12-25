"""Attach Instruments only to the package JVM or the Surefire fork of a diagnostic round."""
import ctypes
import gzip
import json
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


RESOURCES = Path(__file__).resolve().parent
COUNTERS = 'kdebug-counters-with-kdebug-sample'
SWITCH_TITLE = 'HOBL Bridge4 Boundaries'


def instruments():
    # The selected command-line tools may not be the installed full Xcode.
    apps = subprocess.run(['/usr/bin/mdfind', 'kMDItemCFBundleIdentifier == "com.apple.dt.Xcode"'],
                          capture_output=True, text=True, timeout=30).stdout.splitlines()
    for developer in [None, *(str(Path(app) / 'Contents/Developer') for app in apps)]:
        env = os.environ.copy()
        if developer:
            env['DEVELOPER_DIR'] = developer
        result = subprocess.run(['/usr/bin/xcrun', '--find', 'xctrace'], env=env,
                                capture_output=True, text=True, timeout=30)
        exe = result.stdout.strip()
        if result.returncode or not Path(exe).is_file():
            continue
        templates = subprocess.run([exe, 'list', 'templates'], env=env, capture_output=True, text=True, timeout=120)
        if not templates.returncode and 'CPU Counters' in {s.strip() for s in templates.stdout.splitlines()}:
            return exe, env
    raise RuntimeError('Full Xcode with the CPU Counters template is required for D1')


def recording_env(tmp, out, phase, role):
    jdk = Path(os.environ['JAVA_HOME']) / 'bin'
    manifest, jar = tmp / 'manifest', tmp / 'gate.jar'
    manifest.write_text('Premain-Class: PetClinicGate\n\n')
    subprocess.run([jdk / 'javac', '-d', tmp, RESOURCES / 'PetClinicGate.java'], check=True, timeout=60)
    subprocess.run([jdk / 'jar', '--create', '--file', jar, '--manifest', manifest, '-C', tmp, 'PetClinicGate.class'],
                   check=True, timeout=60)
    settings = RESOURCES / 'concurrency.jfc'
    options = (f'"-XX:StartFlightRecording=settings={settings},filename={out}/{phase}-%p.jfr,dumponexit=true,paired=true" '
               f'-Xlog:jfr+startup=off --enable-native-access=ALL-UNNAMED "-javaagent:{jar}={role}"')
    watch = os.environ.get('H1_WATCH_DIR')
    if watch and role == 'fork':
        if watch != '/Users/Shared/hobl_data/h1':
            raise ValueError('Unexpected H1 observer location')
        options += f' -javaagent:{watch}/watch.jar={watch}'
    return dict(os.environ, HOBL_PETCLINIC_GATE=str(tmp), JAVA_TOOL_OPTIONS=options)


def capture(exe, env, tmp, trace, role, command, work_env, stream, child_log=None, *, options=None, progress=None,
            switch_package=None):
    if switch_package is not None and (role not in ('package', 'fork') or options is None
                                       or switch_package.name != 'Bridge4Switch.instrdst' or not switch_package.exists()):
        raise ValueError('Missing Bridge4 switch package or manual configuration')
    lib = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
    notice = 'hobl.petclinic.' + uuid.uuid4().hex
    token, state = ctypes.c_int(), ctypes.c_int()
    if lib.notify_register_check(notice.encode(), ctypes.byref(token)):
        raise RuntimeError('Cannot register for Instruments readiness')
    runner = recorder = None
    info = {} if progress is None else progress
    info['role'] = role
    try:
        if lib.notify_check(token, ctypes.byref(state)):
            raise RuntimeError('Cannot prime Instruments readiness')
        info.update(start_utc_ns=time.time_ns(), start_monotonic_ns=time.monotonic_ns())
        runner = subprocess.Popen(command, env=work_env, stdout=child_log,
                                  stderr=subprocess.STDOUT if child_log else None)
        deadline = time.monotonic() + 180
        while not (markers := list(tmp.glob(role + '-*'))):
            if runner.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError(f'No {role} JVM reached the Instruments gate')
            time.sleep(0.05)
        marker, = markers
        pid, java_tid, kernel_tid = map(int, marker.name.split('-')[1:])
        if min(pid, java_tid, kernel_tid) <= 0:
            raise RuntimeError('Invalid target JVM identity')
        info.update(pid=pid, java_tid=java_tid, kernel_tid=kernel_tid)
        args = [exe, 'record', '--no-prompt', '--template', 'CPU Counters']
        if switch_package is not None:
            args.extend(['--package', str(switch_package), '--instrument', SWITCH_TITLE])
            info.update(instrument=SWITCH_TITLE, package=switch_package.name)
        if options is not None:
            args.extend(['--recording-options', str(options)])
            info['record_options'] = options.name
        args.extend(['--attach', str(pid), '--output', trace, '--notify-tracing-started', notice])
        recorder = subprocess.Popen(args, env=env, stdout=stream, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 90
        while recorder.poll() is None and time.monotonic() < deadline:
            if lib.notify_check(token, ctypes.byref(state)):
                raise RuntimeError('Cannot read Instruments readiness')
            if state.value:
                break
            time.sleep(0.05)
        else:
            raise RuntimeError(f'Instruments did not attach to {role} PID {pid}')
        info.update(ready_utc_ns=time.time_ns(), ready_monotonic_ns=time.monotonic_ns())
        (tmp / 'ready').touch()
        if runner.wait(timeout=600):
            raise RuntimeError(f'{role} workload failed')
        info.update(end_utc_ns=time.time_ns(), end_monotonic_ns=time.monotonic_ns())
    finally:
        lib.notify_cancel(token)
        if runner and runner.poll() is None:
            (tmp / 'abort').touch()
            try:
                runner.wait(timeout=30)
            except subprocess.TimeoutExpired:
                runner.terminate()
                runner.wait(timeout=15)
        if recorder and recorder.poll() is None:
            recorder.send_signal(signal.SIGINT)
            try:
                recorder.wait(timeout=180)
            except subprocess.TimeoutExpired:
                recorder.kill()
                recorder.wait()
                raise RuntimeError('Instruments failed to finalize')
        if progress is not None:
            info.update(workload_exit=runner.returncode if runner else None,
                        recorder_exit=recorder.returncode if recorder else None)
    if recorder.returncode:
        raise RuntimeError(f'Instruments exited with {recorder.returncode}')
    return info


def verify(exe, env, trace, toc, info):
    subprocess.run([exe, 'export', '--input', trace, '--toc', '--output', toc], env=env, check=True, timeout=180)
    doc = ET.parse(toc)
    target, = doc.findall('.//run/info/target/process')
    if (target.get('type') != 'attached' or target.get('name') != 'java' or target.get('pid') != str(info['pid'])
            or not any(table.get('schema') == COUNTERS for table in doc.iter('table'))):
        raise RuntimeError('Wrong Instruments target or missing CPU Counters table')
    with tempfile.TemporaryFile() as rows:
        subprocess.run([exe, 'export', '--input', trace, '--xpath', f'/trace-toc/run/data/table[@schema="{COUNTERS}"]'],
                       env=env, stdout=rows, check=True, timeout=600)
        rows.seek(0)
        for _, node in ET.iterparse(rows):
            if node.tag == 'tid' and node.text == str(info['kernel_tid']):
                rows.seek(0)
                with gzip.open(toc.with_name(f'{info["role"]}.counters.xml.gz'), 'xb', compresslevel=1) as archive:
                    shutil.copyfileobj(rows, archive)
                return
            node.clear()
    raise RuntimeError('No CPU Counters rows for the target main thread')


def main(out, phase, command):
    if phase not in ('build', 'test') or not command:
        raise ValueError('Only the package and test commands can be profiled')
    intent = out / 'order-intent.txt'
    if intent.is_file():
        order = {'paired-D1': 'B', 'paired-D2': 'A', 'paired-D3': 'A', 'paired-D4': 'B'}.get(out.name)
        if (not order or intent.read_text().splitlines()[0] != order or os.environ.get('H1_WATCH_DIR')
                or command[:2] != ['/usr/bin/time', '-p'] or './mvnw' not in command):
            raise ValueError('Invalid order crossover round')
        opts = ['-DskipTests', 'package'] if phase == 'build' else [
            f'-Dmaven.test.additionalClasspath={out}/order-classes',
            '-Djunit.jupiter.testclass.order.default=hobl.order.PetClinicOrder',
            f'-Dhobl.petclinic.sequence={order}', 'test']
        if command[command.index('./mvnw') + 1:] != ['-o', '-Dmaven.repo.local=/Users/Shared/hobl_bin/m2-spring-petclinic', *opts]:
            raise ValueError('Unexpected order crossover Maven command')
    elif out.name != 'paired-D1':
        raise ValueError('Only D1 can be profiled outside the order crossover')
    role = 'package' if phase == 'build' else 'fork'
    exe, env = instruments()
    with tempfile.TemporaryDirectory(prefix='petclinic-') as folder, (out / f'{role}-xctrace.log').open('x') as stream:
        tmp = Path(folder)
        trace = tmp / f'{role}.trace'
        work_env = recording_env(tmp, out, phase, role)
        if intent.is_file():
            work_env['JAVA_TOOL_OPTIONS'] += (f' "-Xlog:gc+init,gc+task,gc,safepoint:file={out}/{phase}-%p.log:'
                                             'utc,uptimenanos,pid,tid,level,tags:filecount=0"')
        info = None
        try:
            info = capture(exe, env, tmp, trace, role, command, work_env, stream)
            (out / f'{role}-capture.json').write_text(json.dumps(info, indent=2))
        finally:
            if trace.is_dir():
                suffix = info['pid'] if info else 'partial'
                archive = out / f'{role}-{suffix}.trace.zip'
                subprocess.run(['/usr/bin/ditto', '-c', '-k', '--keepParent', trace, archive], check=True, timeout=600)
        verify(exe, env, trace, out / f'{role}.toc.xml', info)


if __name__ == '__main__':
    main(Path(sys.argv[1]), sys.argv[2], sys.argv[3:])
