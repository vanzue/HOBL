"""Standalone, warmed lookup control. Never run or time Maven in this lane."""
import csv
import json
import os
from pathlib import Path
import platform
import plistlib
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from petclinic_full_local import ROOT, DATA, SRC, REV, paired_jdk
from petclinic_instruments import resolve, PMU_SCHEMA
from petclinic_pmu import counter_windows, utc_ns


def stamp(raw):
    s, ns = divmod(int(raw), 1_000_000_000)
    return datetime.fromtimestamp(s, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S') + f'.{ns:09d}Z'


def main(mode):
    if mode not in ('prepare', 'record') or platform.machine() != 'arm64' or sys.platform != 'darwin':
        raise ValueError('Expected native macOS ARM64 lookup preparation or recording')
    if any(os.getenv(k) for k in ('_JAVA_OPTIONS', 'JAVA_TOOL_OPTIONS', 'JDK_JAVA_OPTIONS')):
        raise ValueError('Unexpected fork options')
    here = Path(__file__).resolve().parent
    jdk = paired_jdk(ROOT, json.loads((here / 'paired-jdk.json').read_text()), mode == 'prepare')
    exe, env, template = resolve(False, pmu=True)
    java = jdk / 'bin/java'
    out, src, repo = DATA / 'lookup', here / 'petclinic_lookup_inputs', ROOT / 'repository'
    if mode == 'prepare':
        device = subprocess.check_output(['/bin/df', '-P', ROOT], text=True).splitlines()[-1].split()[0]
        fs = plistlib.loads(subprocess.check_output(['/usr/sbin/diskutil', 'info', '-plist', device]))
        if (not device.startswith('/dev/') or fs.get('FilesystemType', '').lower() != 'apfs' or
                subprocess.check_output(['git', '-C', SRC, 'rev-parse', 'HEAD'], text=True).strip() != REV):
            raise ValueError('Expected the paired local APFS PetClinic workspace')
        out.mkdir()
        (out / 'classes').mkdir()
        subprocess.run(['/usr/bin/xcrun', '--sdk', 'macosx', 'clang', '-arch', 'arm64', '-O2', '-std=c11',
                        '-dynamiclib', '-I'+str(jdk/'include'), '-I'+str(jdk/'include/darwin'), src/'lookup.c',
                        src/'reference.S', '-o', out/'liblookup.dylib'], check=True, env=env)
        subprocess.run([jdk/'bin/javac', '-proc:none', '-d', out/'classes', src/'Lookup.java'], check=True)
        agent = repo / 'org/jacoco/org.jacoco.agent/0.8.13/org.jacoco.agent-0.8.13-runtime.jar'
        subprocess.run([java, '-cp', out/'classes', 'Lookup', 'prepare', src, repo, out, agent], check=True)
        (out/'passes.txt').write_text('131072\n')
        (out/'workspace.txt').write_text(f'revision={REV}\ncache={repo}\nfilesystem=apfs\n')
        return
    for i in range(8):
        folder = out / f'fork-{i}'
        with (folder / 'java.log').open('x') as log:
            subprocess.run([java, '@' + str(folder / 'java.args')], stdout=log, stderr=subprocess.STDOUT,
                           check=True, timeout=300)
    folder = out / 'fork-8'
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / 'lookup.trace'
        try:
            with (folder / 'record.log').open('x') as log:
                subprocess.run([exe, 'record', '--no-prompt', *template, '--time-limit', '60s', '--output', trace,
                                '--launch', '--', java, '@' + str(folder / 'java.args')], env=env,
                               stdout=log, stderr=subprocess.STDOUT, check=True, timeout=300)
        finally:
            if trace.is_dir():
                subprocess.run(['/usr/bin/ditto', '-c', '-k', '--keepParent', trace, folder / 'lookup.trace.zip'],
                               check=True)
        with (folder / 'identity.tsv').open() as f:
            ident, = csv.DictReader(f, delimiter='\t')
        with (folder / 'blocks.tsv').open() as f:
            windows = [dict(pid=ident['pid'], kernel_tid=r['kernel_tid'], span_id='-'.join((r['phase'], r['arm'], r['shape'])),
                            start_utc=stamp(r['pre_utc_ns']), end_utc=stamp(r['post_utc_ns']))
                       for r in csv.DictReader(f, delimiter='\t') if r['phase'] in ('half', 'measure')]
        if len(windows) != 9:
            raise ValueError('Incomplete Instruments fork; raw trace retained')
        toc, raw = folder / 'toc.xml', Path(tmp) / 'switches.xml'
        subprocess.run([exe, 'export', '--input', trace, '--toc', '--output', toc], env=env, check=True)
        subprocess.run([exe, 'export', '--input', trace, '--xpath', f'/trace-toc/run/data/table[@schema="{PMU_SCHEMA}"]',
                        '--output', raw], env=env, check=True, timeout=300)
        counter_windows(raw, utc_ns(ET.parse(toc).findtext('.//start-date')), windows,
                        folder / 'switch-pmu.tsv', folder / 'switch-intervals.tsv')
        subprocess.run([exe, 'export', '--input', trace, '--xpath', '/trace-toc/run/data/table[@schema="time-profile"]',
                        '--output', folder / 'time-profile.xml'], env=env, check=True, timeout=300)


if __name__ == '__main__':
    main(sys.argv[1])
