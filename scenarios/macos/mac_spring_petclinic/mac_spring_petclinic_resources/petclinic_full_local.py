import csv
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile


REV = '6feeae0f13e0e258eedc99832416b42bb13779b1'
BIN = Path('/Users/Shared/hobl_bin')
ROOT = BIN / 'petclinic-full-main-6feeae0'
SRC = ROOT / 'spring-petclinic'
DATA = Path('/Users/Shared/hobl_data')


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def output(*args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def paired_jdk(root, pin, prepare):
    dest = root / ('jdk-' + pin['runtime'])
    sha = pin['macos-aarch64.tar.gz']
    if prepare and not dest.exists():
        name = f"microsoft-jdk-{pin['package']}-macos-aarch64.tar.gz"
        with tempfile.TemporaryDirectory(dir=root, prefix='jdk-stage-') as tmp:
            archive = Path(tmp) / name
            subprocess.run(['/usr/bin/curl', '-fsSL', '--retry', '2', '--max-time', '600',
                            '-o', archive, 'https://aka.ms/download-jdk/' + name], check=True)
            digest = hashlib.sha256()
            with archive.open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(block)
            require(digest.hexdigest() == sha, f'SHA-256 mismatch: {name}')
            subprocess.run(['/usr/bin/tar', '-xzf', archive, '-C', tmp], check=True)
            home, = Path(tmp).glob('jdk-*/Contents/Home')
            require((home / 'bin/javac').is_file(), 'Invalid Apple Silicon JDK archive')
            (home / '.hobl-sha256').write_text(sha)
            home.rename(dest)
    require((dest / '.hobl-sha256').read_text().strip() == sha, f'Unverified paired JDK: {dest}')
    result = output(dest / 'bin/java', '-XshowSettings:properties', '-version', stderr=subprocess.STDOUT)
    settings = {}
    for line in result.splitlines():
        key, sep, value = line.partition(' = ')
        if sep:
            settings[key.strip()] = value.strip()
    check_fork_jdk(settings, pin)
    print(f"Paired JDK: {dest} (Microsoft {pin['runtime']}, aarch64; archive SHA-256 {sha})", flush=True)
    return dest


def check_fork_jdk(props, pin):
    for key, value in {'java.runtime.version': pin['runtime'], 'java.vendor': 'Microsoft', 'os.arch': 'aarch64'}.items():
        require(props.get(key) == value, f'Wrong paired JDK: {key}={props.get(key)}, expected {value}')


def timed(command, env, log, boundaries=None, parent_recorder=None):
    with log.open('wb') as stream:
        if parent_recorder:
            from petclinic_instruments import parent_command
            info = parent_command(parent_recorder, command[-1], command, env, SRC, stream, log.parent / 'parent-pmu')
            elapsed = info['command_wall_ns']
            boundaries.append((command[-1], info['command_start_utc_ns'] // 1_000_000,
                               info['command_end_utc_ns'] // 1_000_000, elapsed))
            return elapsed / 1e9
        if boundaries is not None:
            epoch = time.time_ns() // 1_000_000
        start = time.perf_counter_ns()
        result = subprocess.run(command, cwd=SRC, env=env, stdout=stream, stderr=subprocess.STDOUT)
        elapsed = time.perf_counter_ns() - start
        if boundaries is not None:
            boundaries.append((command[-1], epoch, time.time_ns() // 1_000_000, elapsed))
    if result.returncode:
        print(log.read_text(errors='replace')[-3500:], flush=True)
        result.check_returncode()
    return elapsed / 1e9


def main(mode, phase_probe=False, hibernate=False, mac_pmu=False, attribution=False, parent_pmu=False):
    require(platform.system() == 'Darwin' and platform.machine() == 'arm64', 'Native Apple Silicon required')
    require(not any(os.environ.get(k) for k in ('JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS', 'JDK_JAVA_OPTIONS',
                                                'MAVEN_OPTS', 'MAVEN_ARGS', 'MAVEN_EXT_CLASS_PATH')), 'Unexpected JVM/Maven overrides')
    device = output('/bin/df', '-P', BIN).splitlines()[-1].split()[0]
    require(device.startswith('/dev/'), 'Expected local disk')
    info = plistlib.loads(subprocess.check_output(['/usr/sbin/diskutil', 'info', '-plist', device]))
    require(info.get('FilesystemType', '').lower() == 'apfs', 'Expected APFS')
    if mode == 'prep':
        ROOT.mkdir(exist_ok=True)
        if not SRC.exists():
            subprocess.run(['git', 'clone', '--no-checkout', 'https://github.com/spring-projects/spring-petclinic.git', str(SRC)], check=True)
            subprocess.run(['git', '-C', SRC, 'checkout', '--detach', REV], check=True)
        for folder in ('home', 'tmp', 'm2', 'repository', 'logs'):
            (ROOT / folder).mkdir(exist_ok=True)
    pin = json.loads(Path(__file__).with_name('paired-jdk.json').read_text())
    jdk = paired_jdk(ROOT, pin, mode == 'prep')
    require(output('git', '-C', SRC, 'rev-parse', 'HEAD') == REV, 'Unexpected PetClinic revision')
    subprocess.run(['git', '-C', SRC, 'diff', '--quiet', 'HEAD', '--'], check=True)
    env = dict(os.environ, JAVA_HOME=str(jdk), HOBL_PAIRED_JAVA_RUNTIME=pin['runtime'],
               HOME=str(ROOT / 'home'), TMPDIR=str(ROOT / 'tmp'),
               MAVEN_USER_HOME=str(ROOT / 'm2'), MAVEN_SKIP_RC='1',
               JAVA_TOOL_OPTIONS=f'-Duser.home={ROOT}/home -Djava.io.tmpdir={ROOT}/tmp',
               PATH=f"{jdk}/bin:{os.environ['PATH']}")
    wrapper = str(SRC / 'mvnw')
    repo_arg = f'-Dmaven.repo.local={ROOT}/repository'
    src = Path(__file__).resolve().parent / 'phaseclock'
    if mode == 'prep':
        if attribution:
            from petclinic_instruments import resolve
            _, dev_env, _ = resolve(False, pmu=True)
            subprocess.run(['/usr/bin/xcrun', '--sdk', 'macosx', 'clang', '-arch', 'arm64', '-O2', '-dynamiclib',
                            '-I', jdk / 'include', '-I', jdk / 'include/darwin', src / 'jit-map.c',
                            '-o', ROOT / 'libhobl_jitmap.dylib'], check=True, env=dev_env)
        timed([wrapper, repo_arg, 'clean', 'verify'], env, ROOT / 'logs/prep.log')
        return
    number = int(mode)
    folder = DATA / f'round-{number}-{uuid.uuid4().hex}'
    folder.mkdir(parents=True)
    require(folder.stat().st_dev == ROOT.stat().st_dev, 'Output and workspace volumes differ')
    timed([wrapper, repo_arg, 'clean'], env, folder / 'clean.log')
    build_env = test_env = env
    parent_recorder = None
    if phase_probe:
        bundle = folder / ('phaseclock-' + uuid.uuid4().hex)
        java = jdk / 'bin/java'
        subprocess.run([java, src / 'BuildPhaseBundle.java', src, ROOT / 'repository', bundle], env=env, check=True)
        opts = env['JAVA_TOOL_OPTIONS'] + f' "-javaagent:{bundle}/phase-agent.jar=full:'
        build_env = dict(env, JAVA_TOOL_OPTIONS=opts + 'package"')
        test_env = dict(env, JAVA_TOOL_OPTIONS=opts + 'test"')
        if hibernate:
            test_env['JAVA_TOOL_OPTIONS'] += ' -Dhobl.hibernateProbe=true'
        if parent_pmu:
            from petclinic_instruments import resolve
            (folder / 'parent-pmu').mkdir()
            parent_recorder = resolve(False, pmu=True)
            build_env['JAVA_TOOL_OPTIONS'] += ' --enable-native-access=ALL-UNNAMED'
        if mac_pmu or parent_pmu:
            test_env['JAVA_TOOL_OPTIONS'] += ' --enable-native-access=ALL-UNNAMED -Dhobl.macPmu=true'
        if attribution:
            shutil.copyfile(ROOT / 'libhobl_jitmap.dylib', bundle / 'libhobl_jitmap.dylib')
            test_env['JAVA_TOOL_OPTIONS'] += ' ' + ' '.join((src / 'attribution.options').read_text().splitlines())
    boundaries = [] if phase_probe else None
    order = ['-Dsurefire.runOrder=alphabetical'] if attribution else []
    with (tempfile.TemporaryDirectory(prefix='hobl-maven-traces-') if parent_pmu else nullcontext()) as tmp:
        if parent_pmu:
            from petclinic_instruments import archive_parents
            parent_recorder = (*parent_recorder, Path(tmp))
        try:
            build = timed([wrapper, '-o', repo_arg, '-DskipTests', 'package'], build_env, folder / 'package.log', boundaries, parent_recorder)
            test = timed([wrapper, '-o', repo_arg, *order, 'test'], test_env, folder / 'test.log', boundaries, parent_recorder)
        finally:
            if parent_pmu:
                archive_parents(parent_recorder, folder / 'parent-pmu')
    if phase_probe:
        with (bundle / 'commands.csv').open('x', newline='') as stream:
            csv.writer(stream).writerows([('phase', 'start_utc_ms', 'end_utc_ms', 'wall_ns'), *boundaries])
    version = output(wrapper, '-v', cwd=SRC, env=env)
    require(f'Maven home: {ROOT}/m2/' in version and 'Apache Maven 3.9.11' in version, 'Unexpected Maven distribution')
    logs = (folder / 'test.log').read_text(errors='replace')
    require('Tests run: 56, Failures: 0, Errors: 0, Skipped: 2' in logs and 'BUILD SUCCESS' in logs, 'Unexpected test results')
    require(f'-javaagent:{ROOT}/repository/' in logs and 'org.jacoco.agent-0.8.13-runtime.jar' in logs
            and (SRC / 'target/jacoco.exec').stat().st_size > 0, 'Missing stock JaCoCo')
    reports = sorted((SRC / 'target/surefire-reports').glob('TEST-*.xml'))
    require(reports, 'Missing test reports')
    if phase_probe:
        for role in ('package', 'test', 'fork'):
            with (bundle / (role + '-spans.tsv')).open('x') as out:
                extra = ['--hibernate'] if hibernate and role == 'fork' else []
                if attribution and role == 'fork':
                    extra.append('--attribution')
                subprocess.run([java, '-cp', bundle / 'classes', 'ReadPhases', bundle / (role + '.jfr'), role, *extra],
                               env=env, stdout=out, check=True)
        with zipfile.ZipFile(bundle / 'tests.zip', 'x', compression=zipfile.ZIP_DEFLATED) as archive:
            for report in reports:
                archive.write(report, report.name)
        shutil.copyfile(SRC / 'target/jacoco.exec', bundle / 'jacoco.exec')
        if attribution:
            timed([wrapper, '-o', repo_arg, 'org.jacoco:jacoco-maven-plugin:0.8.13:report'], env, folder / 'coverage.log')
            shutil.copyfile(SRC / 'target/site/jacoco/jacoco.xml', bundle / 'jacoco.xml')
    for report in reports:
        suite = ET.parse(report)
        report_props = {p.get('name'): p.get('value') for p in suite.findall('./properties/property')}
        cases = list(suite.iter('testcase'))
        if (attribution or parent_pmu) and not report_props and cases and all(c.find('skipped') is not None for c in cases):
            continue
        props = report_props
        check_fork_jdk(props, pin)
        require(Path(props['java.home']).resolve() == jdk.resolve(), f'Unexpected fork home: {props["java.home"]}')
        for key in ('java.home', 'user.home', 'java.io.tmpdir', 'localRepository', 'basedir',
                    'java.class.path', 'surefire.test.class.path', 'surefire.real.class.path'):
            for entry in props[key].rstrip(':').split(':'):
                require(str(Path(entry).resolve()).startswith(str(ROOT) + '/'), f'Unexpected {key}: {entry}')
    evidence = dict(revision=REV, device=device, filesystem=info['FilesystemType'], maven=version,
                    java_runtime=props['java.runtime.version'], java_vendor=props['java.vendor'],
                    arch=props['os.arch'], reports=len(reports), workspace=str(SRC),
                    java_home=props['java.home'], local_repo=props['localRepository'], tmp=props['java.io.tmpdir'])
    (folder / 'placement.json').write_text(json.dumps(evidence, indent=2))
    for dest in (folder / 'metrics.csv', DATA / 'mac_spring_petclinic_results.csv'):
        with dest.open('w', newline='') as stream:
            csv.writer(stream).writerows((('build_time', build), ('test_time', test), ('scenario_runtime', build + test)))
    print(f'round={number} package={build:.3f} test={test:.3f} total={build + test:.3f}', flush=True)


if __name__ == '__main__':
    opts = sys.argv[2:]
    if not ((sys.argv[1] == 'prep' and opts in ([], ['--attribution'])) or
            (sys.argv[1].isdigit() and opts in ([], ['--phase-probe'], ['--phase-probe', '--hibernate'],
                ['--phase-probe', '--hibernate', '--mac-pmu'], ['--phase-probe', '--hibernate', '--attribution', '--mac-pmu'],
                ['--phase-probe', '--hibernate', '--parent-pmu']))):
        raise ValueError('Unexpected full-volume runner arguments')
    main(sys.argv[1], '--phase-probe' in opts, '--hibernate' in opts, '--mac-pmu' in opts, '--attribution' in opts,
         '--parent-pmu' in opts)
