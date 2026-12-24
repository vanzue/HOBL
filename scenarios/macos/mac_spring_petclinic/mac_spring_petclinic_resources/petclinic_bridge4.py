# Copyright (c) Microsoft. Licensed under the MIT license.
"""One Bridge4 qualification. Archive what Xcode actually returns, even if it is unusable.

An archive receipt is NOT a PMU pass. The switch boundary, event mapping, effective
privilege filter and per-window support are independently checked off the device.
"""
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

import petclinic_counters as pmc


EVENTS = {'INST_ALL': 8, 'CORE_ACTIVE_CYCLE': 17, 'ARM_BR_MIS_PRED': 16, 'ARM_L1D_CACHE_REFILL': 3}
KPEP = 'cpu_100000c_2_f76c5b1a.plist'
CATALOG_SHA = 'ee7fec284b4e19a4b0b55c6a582e98e02a21a02da2dc462996ca229cfc4fe15b'
DEFAULTS_SHA = '863c09e3d05a81a36362feef6f74bbe606c85f67794cb5a9207576cf209cada1'
OPTIONS = 'bridge4.json'
ROLES = {'build': 'package', 'test': 'fork'}


def require(condition, message):
    if not condition:
        raise RuntimeError('Bridge4: ' + message)


def write(path, value):
    with path.open('x', encoding='utf-8', newline='\n') as f:
        json.dump(value, f, indent=2, ensure_ascii=False)
        f.write('\n')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def event_entry(name, description):
    # Xcode 27's manual event list uses one archived descriptor per mnemonic, not bare strings.
    # Generate from local hardware definitions only; no imported template or formula evaluator.
    uid = plistlib.UID
    cls = 'XRCountersSetupEventOrFormula'
    fields = {'$class': uid(4), '_formulaEvaluator': uid(0), '_formulaText': uid(0),
              '_explanation': uid(3), '_mnemonic': uid(2), '_beingEdited': False,
              '_displayName': uid(2), '_aliasOrMnemonic': uid(2)}
    tree = {'$version': 100000, '$archiver': 'NSKeyedArchiver', '$top': {'root': uid(1)},
            '$objects': ['$null', fields, name, description, {'$classname': cls, '$classes': [cls, 'NSObject']}]}
    raw = plistlib.dumps(tree, fmt=plistlib.FMT_BINARY, sort_keys=False)
    require(plistlib.loads(raw) == tree, 'descriptor did not round-trip')
    return base64.b64encode(raw).decode('ascii')


def configuration(raw_defaults, cpu):
    config = json.loads(raw_defaults)
    canonical = json.dumps(config, sort_keys=True, separators=(',', ':')).encode('ascii')
    require(hashlib.sha256(canonical).hexdigest() == DEFAULTS_SHA, 'CPU Counters defaults changed')
    settings = config['CPU Counters']
    require(settings['countingLevel'] == 'EL0' and settings['sampleByTime'] and not settings['allEventsAndFormulas'],
            'unexpected counting domain, sample trigger or event list')
    del settings['selectedCountingMode'], settings['selectedCountingModeDisplayName']
    settings['configurationType'] = {'manual': {}}
    settings['pmiEventAliasOrMnemonic'] = 'CORE_ACTIVE_CYCLE'
    for name, number in EVENTS.items():
        info = cpu['events'][name]
        require(info['number'] == number and 'fixed_counter' not in info, 'event mismatch: ' + name)
        settings['allEventsAndFormulas'].append(event_entry(name, info['description']))
    return config


def prepare(exe, env, out, role):
    def read(*args, stderr=None):
        return subprocess.check_output(args, env=env, text=True, timeout=90, stdin=subprocess.DEVNULL, stderr=stderr)

    require(exe.startswith('/Applications/Xcode.app/Contents/Developer/'), 'unexpected Xcode path')
    env['DEVELOPER_DIR'] = '/Applications/Xcode.app/Contents/Developer'
    version = read('/usr/bin/xcodebuild', '-version').splitlines()
    require(version == ['Xcode 27.2', 'Build version 27B52'], 'unexpected Xcode version')
    ids = [int(read('/usr/sbin/sysctl', '-n', 'hw.' + key)) & 0xffffffff
           for key in ('cputype', 'cpusubtype', 'cpufamily')]
    cpu_name = read('/usr/sbin/sysctl', '-n', 'machdep.cpu.brand_string').strip()
    catalog = Path('/usr/share/kpep') / ('cpu_%x_%x_%x.plist' % tuple(ids))
    require(cpu_name == 'Apple M5 Pro' and catalog.name == KPEP and not catalog.is_symlink(), 'unexpected CPU')
    raw = catalog.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == CATALOG_SHA, 'changed hardware definitions')
    cpu = plistlib.loads(raw)['system']['cpu']
    defaults = out / 'bridge4-defaults.json'
    options = out / OPTIONS
    if role == 'package':
        help_text = read(exe, 'help', 'record', stderr=subprocess.STDOUT)
        require('When --show-recording-options is provided, no recording is started' in help_text
                and '--recording-options <file>' in help_text, 'CLI does not advertise display-only options')
        with defaults.open('x', encoding='utf-8') as f:
            f.write(read(exe, 'record', '--template', 'CPU Counters', '--show-recording-options'))
    desired = configuration(defaults.read_text(encoding='utf-8'), cpu)
    if role == 'package':
        write(options, desired)
    require(json.loads(options.read_bytes()) == desired, 'recording options changed')
    request = dict(role=role, host_cpu=cpu_name, os=platform.mac_ver()[0], xcode=version, catalog=catalog.name,
                   catalog_sha256=CATALOG_SHA, template='CPU Counters', requested=EVENTS, options_sha256=sha(options),
                   script_sha256=sha(Path(__file__)), recorder_sha256=sha(Path(pmc.__file__)))
    write(out / (role + '-request.json'), request)
    return options


def schemas(doc):
    # The manual instrument may expose only counters-profile or timer samples. Index the
    # actual schema for each file; never label a time-only export as switch evidence.
    found = {t.get('schema', '') for t in doc.iter('table')}
    priority = [pmc.COUNTERS, 'counters-profile', 'kdebug-counters-with-time-sample']
    other = sorted(s for s in found - set(priority) if re.fullmatch(r'(?:kdebug-counters-|counters-|pmc-)[\w-]+', s))
    return [s for s in priority if s in found] + other


def export(exe, env, trace, out, info, stream):
    role = info['role']
    toc = out / f'{role}.toc.xml'
    entries = []
    index = dict(role=role, pid=info.get('pid'), tables=entries, complete=False)
    base = [exe, 'export', '--input', trace]
    try:
        subprocess.run(base + ['--toc', '--output', toc], env=env, check=True, timeout=180,
                       stdout=stream, stderr=subprocess.STDOUT)
        doc = ET.parse(toc)
        target, = doc.findall('.//run/info/target/process')
        require(target.get('name') == 'java' and target.get('type') == 'attached'
                and target.get('pid') == str(info['pid']), 'wrong trace target')
        index['template'] = doc.findtext('.//template-name')
        for i, name in enumerate(schemas(doc)):
            filename = f'{role}.counters.xml.gz' if i == 0 else f'{role}.{name}.xml.gz'
            # A command-scoped instrument can add another table with the same schema.
            # Export all matching nodes and preserve the TOC selectors, not just the first.
            row = dict(schema=name, file=filename,
                       selectors=[t.get('codes', '') for t in doc.iter('table') if t.get('schema') == name])
            entries.append(row)
            xpath = f'/trace-toc/run/data/table[@schema="{name}"]'
            with tempfile.TemporaryFile() as xml:
                try:
                    task = subprocess.run(base + ['--xpath', xpath], env=env, stdout=xml, stderr=stream, timeout=600)
                    row['exit'] = task.returncode
                finally:
                    row['bytes'] = xml.tell()
                    if row['bytes']:
                        xml.seek(0)
                        with gzip.open(out / filename, 'xb', compresslevel=1) as saved:
                            shutil.copyfileobj(xml, saved, length=1024 * 1024)
        index['complete'] = True
    finally:
        write(out / f'{role}-exports.json', index)


def run_phase(out, phase, command, switch=False):
    role = ROLES[phase]
    package = None
    if switch:
        from petclinic_switch import checked_package
        package = checked_package(out.parent)
    elif (out.parent / 'switch-ready.json').exists():
        raise RuntimeError('Bridge4 switch mode cannot fall back to plain Bridge4')
    require(command[:2] == ['/usr/bin/time', '-p'] and './mvnw' in command and '-o' in command[command.index('./mvnw'):]
            and command[-1] == ('package' if phase == 'build' else 'test'), 'unexpected command')
    require(not os.environ.get('H1_WATCH_DIR'), 'H1 must be disabled')
    exe, env = pmc.instruments()
    options = prepare(exe, env, out, role)
    with tempfile.TemporaryDirectory(prefix='petclinic-') as folder, (out / f'{role}-xctrace.log').open('x') as log:
        tmp = Path(folder)
        trace = tmp / f'{role}.trace'
        work = pmc.recording_env(tmp, out, phase, role)
        work['JAVA_TOOL_OPTIONS'] += (f' "-Xlog:gc+init,gc+task,gc,safepoint:file={out}/{phase}-%p.log:'
                                      'utc,uptimenanos,pid,tid,level,tags:filecount=0"')
        info = dict(role=role)
        complete = False
        try:
            pmc.capture(exe, env, tmp, trace, role, command, work, log, options=options, progress=info,
                        switch_package=package)
            complete = True
        finally:
            info['completed'] = complete
            write(out / f'{role}-capture.json', info)
            if trace.is_dir():
                suffix = info.get('pid', 'partial')
                archive = out / f'{role}-{suffix}.trace.zip'
                subprocess.run(['/usr/bin/ditto', '-c', '-k', '--keepParent', trace, archive], check=True, timeout=600)
                # Extract even incomplete recordings. An export error must not erase the original
                # application or the independent second phase; archive validation happens last.
                try:
                    export(exe, env, trace, out, info, log)
                except (OSError, subprocess.SubprocessError, ET.ParseError, RuntimeError, ValueError, KeyError) as err:
                    print('Bridge4 export error:', err, file=log, flush=True)
    require(complete and sha(options) == json.loads((out / f'{role}-request.json').read_bytes())['options_sha256'],
            'incomplete capture or changed options')


def check(out):
    for role in ROLES.values():
        info = json.loads((out / f'{role}-capture.json').read_bytes())
        index = json.loads((out / f'{role}-exports.json').read_bytes())
        require(info['completed'] and info['record_options'] == OPTIONS and info['pid'] == index['pid']
                and info['workload_exit'] == info['recorder_exit'] == 0, 'capture identity or status')
        require(index['complete'] and index['tables'] and all(
            t.get('exit') == 0 and t['bytes'] and (out / t['file']).stat().st_size for t in index['tables']),
            'missing counter XML')
    recordings = list(out.glob('*.jfr'))
    require(len(recordings) >= 3 and all(p.with_suffix('.log').stat().st_size for p in recordings), 'missing JVM logs')


def main(out, phase, command):
    require(sys.platform == 'darwin' and platform.machine() == 'arm64' and platform.mac_ver()[0] == '27.2.1',
            'expected macOS 27.2.1 ARM64')
    require(out == Path('/Users/Shared/hobl_data/paired-D1'), 'not a single application diagnostic')
    if phase == 'check' and not command:
        check(out)
        return
    switch = phase.startswith('switch-')
    if switch:
        phase = phase[len('switch-'):]
    require(phase in ROLES and command, 'unknown phase')
    run_phase(out, phase, command, switch=switch)


if __name__ == '__main__':
    main(Path(sys.argv[1]), sys.argv[2], sys.argv[3:])
