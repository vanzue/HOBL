import csv
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import sys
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


def timed(command, env, log, boundaries=None):
    with log.open('wb') as stream:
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


def main(mode, phase_probe=False, hibernate=False, mac_pmu=False):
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
        if not (ROOT / 'jdk').exists():
            homes = list(Path('/Library/Java/JavaVirtualMachines').glob('*/Contents/Home'))
            homes += list((BIN / 'mac_spring_petclinic_resources').glob('microsoft-jdk-*/Contents/Home'))
            candidates = []
            for home in homes:
                release = (home / 'release').read_text() if (home / 'release').is_file() else ''
                if 'IMPLEMENTOR="Microsoft"' in release and re.search(r'JAVA_VERSION="25[."]', release) and 'OS_ARCH="aarch64"' in release:
                    candidates.append((not bool(re.search(r'JAVA_RUNTIME_VERSION="25(?:\.0\.0)?\+36', release)), str(home), home))
            require(candidates, 'No Microsoft ARM64 JDK 25')
            shutil.copytree(min(candidates)[2], ROOT / 'jdk', symlinks=True)
        for folder in ('home', 'tmp', 'm2', 'repository', 'logs'):
            (ROOT / folder).mkdir(exist_ok=True)
    require(output('git', '-C', SRC, 'rev-parse', 'HEAD') == REV, 'Unexpected PetClinic revision')
    subprocess.run(['git', '-C', SRC, 'diff', '--quiet', 'HEAD', '--'], check=True)
    env = dict(os.environ, JAVA_HOME=str(ROOT / 'jdk'), HOME=str(ROOT / 'home'), TMPDIR=str(ROOT / 'tmp'),
               MAVEN_USER_HOME=str(ROOT / 'm2'), MAVEN_SKIP_RC='1',
               JAVA_TOOL_OPTIONS=f'-Duser.home={ROOT}/home -Djava.io.tmpdir={ROOT}/tmp',
               PATH=f"{ROOT}/jdk/bin:{os.environ['PATH']}")
    wrapper = str(SRC / 'mvnw')
    repo_arg = f'-Dmaven.repo.local={ROOT}/repository'
    if mode == 'prep':
        timed([wrapper, repo_arg, 'clean', 'verify'], env, ROOT / 'logs/prep.log')
        return
    number = int(mode)
    folder = DATA / f'round-{number}-{uuid.uuid4().hex}'
    folder.mkdir(parents=True)
    require(folder.stat().st_dev == ROOT.stat().st_dev, 'Output and workspace volumes differ')
    timed([wrapper, repo_arg, 'clean'], env, folder / 'clean.log')
    build_env = test_env = env
    if phase_probe:
        src = Path(__file__).resolve().parent / 'phaseclock'
        bundle = folder / ('phaseclock-' + uuid.uuid4().hex)
        java = ROOT / 'jdk/bin/java'
        subprocess.run([java, src / 'BuildPhaseBundle.java', src, ROOT / 'repository', bundle], env=env, check=True)
        opts = env['JAVA_TOOL_OPTIONS'] + f' "-javaagent:{bundle}/phase-agent.jar=full:'
        build_env = dict(env, JAVA_TOOL_OPTIONS=opts + 'package"')
        test_env = dict(env, JAVA_TOOL_OPTIONS=opts + 'test"')
        if hibernate:
            test_env['JAVA_TOOL_OPTIONS'] += ' -Dhobl.hibernateProbe=true'
        if mac_pmu:
            test_env['JAVA_TOOL_OPTIONS'] += ' --enable-native-access=ALL-UNNAMED -Dhobl.macPmu=true'
    boundaries = [] if phase_probe else None
    build = timed([wrapper, '-o', repo_arg, '-DskipTests', 'package'], build_env, folder / 'package.log', boundaries)
    test = timed([wrapper, '-o', repo_arg, 'test'], test_env, folder / 'test.log', boundaries)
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
                subprocess.run([java, '-cp', bundle / 'classes', 'ReadPhases', bundle / (role + '.jfr'), role, *extra],
                               env=env, stdout=out, check=True)
        with zipfile.ZipFile(bundle / 'tests.zip', 'x', compression=zipfile.ZIP_DEFLATED) as archive:
            for report in reports:
                archive.write(report, report.name)
        shutil.copyfile(SRC / 'target/jacoco.exec', bundle / 'jacoco.exec')
    for report in reports:
        props = {p.get('name'): p.get('value') for p in ET.parse(report).findall('./properties/property')}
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
    if sys.argv[2:] not in ([], ['--phase-probe'], ['--phase-probe', '--hibernate'],
                            ['--phase-probe', '--hibernate', '--mac-pmu']):
        raise ValueError('Unexpected full-volume runner arguments')
    main(sys.argv[1], bool(sys.argv[2:]), '--hibernate' in sys.argv[2:], '--mac-pmu' in sys.argv[2:])
