# Copyright (c) Microsoft. Licensed under the MIT license.
import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile


REV = '6feeae0f13e0e258eedc99832416b42bb13779b1'
ROOT = Path('/Users/Shared/hobl_bin/petclinic-optimized')
DATA = Path('/Users/Shared/hobl_data')
OVERRIDES = ('JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS', 'JDK_JAVA_OPTIONS', 'MAVEN_OPTS',
             'MAVEN_ARGS', 'MAVEN_EXT_CLASS_PATH', 'MVNW_REPOURL')


def require(ok, message):
    if not ok:
        raise RuntimeError(' ERROR - ' + message)


def output(*args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def check_jdk(props, pin):
    for key, value in {'java.runtime.version': pin['runtime'], 'java.vendor': 'Microsoft',
                       'os.arch': 'aarch64'}.items():
        require(props.get(key) == value, f'Wrong JDK: {key}={props.get(key)}, expected {value}')


def check_workspace(root):
    require(root.resolve() == root.absolute(), 'Redirected APFS workspace root')
    for path in root.rglob('*'):
        if path.is_symlink():
            require(str(path.resolve()).startswith(str(root.resolve()) + os.sep),
                    f'Symlink leaves APFS workspace: {path}')


def pinned_jdk(root, pin, prepare):
    dest = root / ('jdk-' + pin['runtime'])
    sha = pin['macos-aarch64.tar.gz']
    if prepare and not dest.exists():
        name = f"microsoft-jdk-{pin['package']}-macos-aarch64.tar.gz"
        with tempfile.TemporaryDirectory(dir=root, prefix='jdk-stage-') as tmp:
            archive = Path(tmp) / name
            subprocess.run(['/usr/bin/curl', '-fsSL', '--retry', '2', '--max-time', '600',
                            '-o', str(archive), 'https://aka.ms/download-jdk/' + name], check=True)
            digest = hashlib.sha256()
            with archive.open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(block)
            require(digest.hexdigest() == sha, f'JDK SHA-256 mismatch: {name}')
            subprocess.run(['/usr/bin/tar', '-xzf', str(archive), '-C', tmp], check=True)
            homes = list(Path(tmp).glob('jdk-*/Contents/Home'))
            require(len(homes) == 1 and (homes[0] / 'bin/javac').is_file(), 'Invalid JDK archive')
            (homes[0] / '.hobl-sha256').write_text(sha)
            homes[0].rename(dest)
    require((dest / '.hobl-sha256').is_file()
            and (dest / '.hobl-sha256').read_text().strip() == sha, f'Unverified JDK at {dest}; re-prep')
    settings = output(str(dest / 'bin/java'), '-XshowSettings:properties', '-version', stderr=subprocess.STDOUT)
    props = {}
    for line in settings.splitlines():
        key, separator, value = line.partition(' = ')
        if separator:
            props[key.strip()] = value.strip()
    check_jdk(props, pin)
    print(f"Pinned JDK: {dest} (Microsoft {pin['runtime']}, aarch64)", flush=True)
    return dest


def check_reports(src, root, jdk, pin, log):
    require('Tests run: 56, Failures: 0, Errors: 0, Skipped: 2' in log, 'Unexpected test results')
    reports = sorted((src / 'target/surefire-reports').glob('TEST-*.xml'))
    require(reports, 'Missing test reports')
    require((src / 'target/jacoco.exec').is_file() and (src / 'target/jacoco.exec').stat().st_size > 0,
            'Missing stock JaCoCo execution data')
    forks = 0
    for report in reports:
        suite = ET.parse(report)
        props = {p.get('name'): p.get('value') for p in suite.findall('./properties/property')}
        cases = list(suite.iter('testcase'))
        if not props and cases and all(c.find('skipped') is not None for c in cases):
            continue
        forks += 1
        check_jdk(props, pin)
        require(Path(props.get('java.home', '')).resolve() == jdk.resolve(), 'Wrong actual Surefire java.home')
        for key in ('java.home', 'user.home', 'java.io.tmpdir', 'localRepository', 'basedir',
                    'java.class.path', 'surefire.test.class.path', 'surefire.real.class.path'):
            require(props.get(key), f'Missing fork property: {key}')
            for entry in props[key].rstrip(os.pathsep).split(os.pathsep):
                require(str(Path(entry).resolve()).startswith(str(root.resolve()) + os.sep),
                        f'{key} is outside the APFS workspace: {entry}')
    require(forks, 'No executed Surefire fork evidence')
    return reports


def maven(command, src, env, log, clock=None):
    with log.open('wb') as stream:
        args = command if clock is None else ['/usr/bin/time', '-p', '-o', str(clock), *command]
        start = time.perf_counter()
        subprocess.run(args, cwd=src, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True)
        elapsed = time.perf_counter() - start
    if clock is None:
        return elapsed, {}
    values = dict(line.split() for line in clock.read_text().splitlines() if len(line.split()) == 2)
    return float(values['real']), {key: float(values[key]) for key in ('user', 'sys')}


def main(mode):
    require(platform.system() == 'Darwin' and platform.machine() == 'arm64', 'Native Apple Silicon required')
    require(not any(os.environ.get(key) for key in OVERRIDES), 'Unexpected JVM/Maven overrides')
    require(shutil.which('git'), 'Git must be installed before prep')
    device = output('/bin/df', '-P', str(ROOT.parent)).splitlines()[-1].split()[0]
    require(device.startswith('/dev/'), 'Expected a local disk')
    info = plistlib.loads(subprocess.check_output(['/usr/sbin/diskutil', 'info', '-plist', device]))
    require(info.get('FilesystemType', '').lower() == 'apfs', 'Expected APFS workspace')
    require(ROOT.parent.resolve() == ROOT.parent.absolute(), 'Redirected APFS workspace parent')
    marker = ROOT / '.hobl-optimized-v1'
    if mode == 'prep' and not ROOT.exists():
        ROOT.mkdir()
        marker.write_text(REV)
    require(marker.is_file() and marker.read_text().strip() == REV, f'Unrecognized workspace: {ROOT}; re-prep')
    check_workspace(ROOT)
    pin = json.loads(Path(__file__).with_name('jdk.json').read_text())
    jdk = pinned_jdk(ROOT, pin, mode == 'prep')
    src = ROOT / 'spring-petclinic'
    env = dict(os.environ, JAVA_HOME=str(jdk), HOME=str(ROOT / 'home'),
               TMPDIR=str(ROOT / 'tmp'), MAVEN_USER_HOME=str(ROOT / 'm2'), MAVEN_SKIP_RC='1',
               JAVA_TOOL_OPTIONS=f'"-Duser.home={ROOT}/home" "-Djava.io.tmpdir={ROOT}/tmp"',
               GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=str(ROOT / 'home/.gitconfig'),
               PATH=f"{jdk}/bin:{os.environ['PATH']}")
    if mode == 'prep':
        for folder in ('home', 'tmp', 'm2/repository', 'logs'):
            (ROOT / folder).mkdir(parents=True, exist_ok=True)
        if not src.exists():
            subprocess.run(['git', 'clone', '--no-checkout', 'https://github.com/spring-projects/spring-petclinic.git',
                            str(src)], env=env, check=True)
            subprocess.run(['git', '-C', str(src), 'checkout', '--detach', REV], env=env, check=True)
    require(output('git', '-C', str(src), 'rev-parse', 'HEAD', env=env) == REV, 'Unexpected PetClinic revision')
    subprocess.run(['git', '-C', str(src), 'diff', '--quiet', 'HEAD', '--'], env=env, check=True)
    require(not output('git', '-C', str(src), 'status', '--porcelain', '--untracked-files=normal', env=env),
            'Unexpected files in PetClinic checkout')
    for folder in ('home', 'tmp', 'm2/repository', 'logs'):
        require((ROOT / folder).is_dir(), f'Missing prep artifact: {folder}; re-prep')
    wrapper = str(src / 'mvnw')
    repo = f'-Dmaven.repo.local={ROOT}/m2/repository'
    DATA.mkdir(exist_ok=True)
    if mode == 'prep':
        maven([wrapper, repo, '-DskipTests', 'dependency:go-offline'], src, env, DATA / 'mac_spring_petclinic_maven_warm.log')
        maven([wrapper, repo, 'clean', 'verify'], src, env, DATA / 'mac_spring_petclinic_maven_verify.log')
        return
    folder = ROOT / 'logs' / ('round-' + uuid.uuid4().hex)
    folder.mkdir()
    try:
        maven([wrapper, '-o', repo, 'clean'], src, env, folder / 'clean.log')
        build, build_cpu = maven([wrapper, '-o', repo, '-DskipTests', 'package'], src, env, folder / 'package.log',
                                 folder / 'build-time.txt')
        test, test_cpu = maven([wrapper, '-o', repo, 'test'], src, env, folder / 'test.log', folder / 'test-time.txt')
        reports = check_reports(src, ROOT, jdk, pin, (folder / 'test.log').read_text(errors='replace'))
        version = output(wrapper, '-v', cwd=src, env=env, stderr=subprocess.STDOUT)
        require('Apache Maven 3.9.11' in version and f'Maven home: {ROOT}/m2/' in version, 'Unexpected Maven distribution')
        evidence = dict(revision=REV, device=device, filesystem=info['FilesystemType'], maven=version,
                        java_runtime=pin['runtime'], java_home=str(jdk), workspace=str(src),
                        local_repository=str(ROOT / 'm2/repository'), home=env['HOME'], temp=env['TMPDIR'])
        (folder / 'placement.json').write_text(json.dumps(evidence, indent=2))
        with zipfile.ZipFile(folder / 'tests.zip', 'x', compression=zipfile.ZIP_DEFLATED) as archive:
            for report in reports:
                archive.write(report, report.name)
        shutil.copyfile(src / 'target/jacoco.exec', folder / 'jacoco.exec')
        metrics = [('scenario_runtime', round(build + test, 2)), ('build_time', build), ('test_time', test),
                   ('build_real', build), ('test_real', test), ('architecture', 'ARM64'),
                   ('java_runtime', pin['runtime']), ('filesystem', info['FilesystemType'])]
        for phase, cpu in (('build', build_cpu), ('test', test_cpu)):
            metrics.extend([(phase + '_user', cpu['user']), (phase + '_sys', cpu['sys']),
                            (phase + '_cputime', cpu['user'] + cpu['sys'])])
        for dest in (folder / 'metrics.csv', DATA / 'mac_spring_petclinic_results.csv'):
            with dest.open('w', newline='') as stream:
                csv.writer(stream).writerows(metrics)
        print(f'Spring PetClinic Metrics Summary: build_time={build}s test_time={test}s scenario_runtime={build + test:.2f}s',
              flush=True)
    finally:
        shutil.copytree(folder, DATA / folder.name)


if __name__ == '__main__':
    require(len(sys.argv) == 2 and sys.argv[1] in ('prep', 'run'), 'Expected prep or run')
    main(sys.argv[1])
