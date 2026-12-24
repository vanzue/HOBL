# Copyright (c) Microsoft. Licensed under the MIT license.
"""Build one temporary, single-target Instruments add-on, then run Bridge4 exactly once."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

import petclinic_counters as pmc
from petclinic_bridge4 import EVENTS, require, sha, write


DATA = Path('/Users/Shared/hobl_data')
SOURCE = pmc.RESOURCES / 'Bridge4Switch.instrpkg'
DIST = 'Bridge4Switch.instrdst'
CODES = ['0xc,0x5,0x1', '0xc,0x1,0x1']


def validate(source):
    doc = ET.parse(source)
    instrument, = doc.findall('instrument')
    table, = doc.findall('.//create-table')
    require(doc.findall('import-schema')[0].text == table.findtext('schema-ref') == pmc.COUNTERS
            and instrument.findtext('title') == pmc.SWITCH_TITLE, 'unexpected switch instrument')
    fields = table.findall('attribute')
    attrs = {a.findtext('name'): a for a in fields}
    require(len(fields) == 3 and set(attrs) == {'target', 'codes', 'pmc-events'}, 'unexpected switch attributes')
    require(attrs['target'].findtext('string') == 'SINGLE', 'single-process targeting is mandatory')
    for name, expected in [('codes', CODES), ('pmc-events', list(EVENTS))]:
        require([x.text for x in attrs[name].findall('array/string')] == expected, 'wrong ' + name)


def fingerprint(path):
    require(path.exists() and not path.is_symlink(), 'missing instrument distribution')
    files = [path] if path.is_file() else sorted(p for p in path.rglob('*') if p.is_file())
    require(files and all(not p.is_symlink() for p in files), 'empty or linked instrument distribution')
    items = [(p.relative_to(path.parent).as_posix(), sha(p)) for p in files]
    return hashlib.sha256(json.dumps(items, separators=(',', ':')).encode('utf-8')).hexdigest()


def checked_package(data):
    ready = json.loads((data / 'switch-ready.json').read_bytes())
    require(re.fullmatch(r'bridge4-[a-z0-9_]+', ready['directory']) and ready['source_sha256'] == sha(SOURCE),
            'invalid switch package receipt')
    folder = data / ready['directory']
    require(not folder.is_symlink() and folder.parent == data, 'invalid temporary directory')
    package = folder / DIST
    require(fingerprint(package) == ready['fingerprint'], 'switch package changed')
    return package


def run(data):
    require(not (data / 'paired-D1').exists() and not (data / 'switch-ready.json').exists(), 'existing attempt')
    validate(SOURCE)
    env = dict(os.environ, DEVELOPER_DIR='/Applications/Xcode.app/Contents/Developer')
    version = subprocess.check_output(['/usr/bin/xcodebuild', '-version'], text=True, env=env, timeout=30)
    require(version.splitlines() == ['Xcode 27.2', 'Build version 27B52'], 'unexpected Xcode version')
    source = sha(SOURCE)
    status = dict(source_sha256=source, driver_sha256=sha(Path(__file__)), version=version.splitlines(),
                  target='SINGLE', codes=CODES, events=EVENTS, title=pmc.SWITCH_TITLE, workload_started=False)
    with tempfile.TemporaryDirectory(prefix='bridge4-', dir=data) as directory:
        folder = Path(directory)
        package = folder / DIST
        try:
            with (data / 'instrumentbuilder.log').open('xb') as log:
                build = subprocess.run(['/usr/bin/xcrun', 'instrumentbuilder', '-o', package, '-l', 'ktrace', SOURCE],
                                       env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                       timeout=120)
            status['build_exit'] = build.returncode
            require(build.returncode == 0, 'instrumentbuilder failed; not starting the application')
            status.update(directory=folder.name, fingerprint=fingerprint(package))
            write(data / 'switch-ready.json', status)
            require(checked_package(data) == package, 'unverified build')
            print('BRIDGE4 SWITCH BUILT', flush=True)
            status['workload_started'] = True
            result = subprocess.run(['/bin/zsh', pmc.RESOURCES / 'mac_spring_petclinic_run.sh', 'D1', 'bridge4-switch'],
                                    timeout=3420, stdin=subprocess.DEVNULL)
            status['workload_exit'] = result.returncode
            require(result.returncode == 0, 'single diagnostic failed')
            for role in ('package', 'fork'):
                info = json.loads((data / 'paired-D1' / (role + '-capture.json')).read_bytes())
                require(info.get('instrument') == pmc.SWITCH_TITLE and info.get('package') == DIST and info['completed'],
                        'missing switch request for ' + role)
        finally:
            write(data / 'switch-status.json', status)
    require(not folder.exists(), 'temporary package not removed')
    print('BRIDGE4 SWITCH COMPLETE D1', flush=True)


if __name__ == '__main__':
    require(sys.platform == 'darwin' and platform.machine() == 'arm64' and platform.mac_ver()[0] == '27.2.1'
            and len(sys.argv) == 1, 'expected macOS ARM64 switch qualification')
    run(DATA)
