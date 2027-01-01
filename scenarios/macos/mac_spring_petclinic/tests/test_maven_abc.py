# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / 'mac_spring_petclinic_resources/mac_spring_petclinic_run.sh'
SHELL = Path('C:/Program Files/Git/bin/bash.exe' if os.name == 'nt' else '/bin/zsh')
S = 'org.apache.maven.plugins:maven-surefire-plugin:3.6.1:test@default-test'
J = 'org.jacoco:jacoco-maven-plugin:0.8.16:prepare-agent@default'


@unittest.skipUnless(SHELL.is_file(), 'Requires zsh or Git Bash')
class MavenAbcArguments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src = SCRIPT.read_text(encoding='utf-8')
        select = src[src.index('ROUND_LABEL='):src.index('# Create log directory')]
        run = src[src.index('run_timed() {'):src.index('if [ -n "$ROUND_LABEL" ]; then\n    case "$ROUND_LABEL"')]
        before = src.index('        case "$ROUND_LABEL" in\n            L2|L3)')
        prior = src[before:src.index('        esac', before) + len('        esac')]
        goals = src[src.index('set -- test\n'):src.index('run_timed test /usr/bin/time')]
        clean = next(line for line in src.splitlines() if line.startswith('./mvnw ')).split(' > ')[0]
        phases = [line.split(' > ')[0] for line in src.splitlines() if line.startswith('run_timed ') and ' /usr/bin/time ' in line]
        # Execute the real token vectors with a function in place of time, never a real tool or wrapper.
        if len(phases) != 2 or '/usr/bin/python3' in goals or 'pmset' in select + goals + prior:
            raise ValueError('Cannot isolate the argument fixture')
        cls.body = '\n'.join([select, 'set -e', 'unset JAVA_TOOL_OPTIONS', 'LOG_DIR=.', 'BIN_DIR=bin',
                              'ROUND_DIR=paired-$ROUND_LABEL', 'RESOURCES=res', prior, run,
                              'fake() { printf "%s" "${JAVA_TOOL_OPTIONS-}"; printf "\\t%s" "$@"; printf "\\n"; }',
                              'fake ' + clean, phases[0].replace('/usr/bin/time', 'fake'), goals,
                              phases[1].replace('/usr/bin/time', 'fake'), '[ -z "${JAVA_TOOL_OPTIONS-}" ]'])

    def run_args(self, cwd, *args):
        flags = ['--noprofile', '--norc'] if os.name == 'nt' else ['-f']
        return subprocess.run([SHELL, *flags, '-s', '--', *args], input=self.body, text=True,
                              cwd=cwd, capture_output=True, timeout=15)

    def test_fixed_arguments_and_previous_receipt(self):
        with tempfile.TemporaryDirectory() as root:
            for i, expected in enumerate((['test'], ['process-test-classes', S], [J, S]), 1):
                label = f'L{i}'
                if i > 1:
                    self.assertNotEqual(self.run_args(root, label).returncode, 0)
                    prev = Path(root) / f'paired-L{i - 1}'
                    prev.mkdir()
                    (prev / 'abc-verified.txt').write_text('fixture', encoding='utf-8')
                output = self.run_args(root, label)
                self.assertEqual(output.returncode, 0, output.stderr)
                clean, build, test = [line.split('\t') for line in output.stdout.splitlines()]
                self.assertEqual(clean, ['', './mvnw', '-V', '-o', '-Dmaven.repo.local=bin/m2-spring-petclinic', 'clean'])
                for phase, cmd, suffix in [('build', build, ['-DskipTests', 'package']), ('test', test, expected)]:
                    self.assertEqual(cmd[0], f'-XX:StartFlightRecording=settings=res/maven-abc.jfc,filename=paired-{label}/{phase}-%p.jfr,dumponexit=true -Xlog:jfr+startup=off')
                    self.assertEqual(cmd[cmd.index('./mvnw'):], ['./mvnw', '-o', '-Dmaven.repo.local=bin/m2-spring-petclinic', *suffix])

    def test_reject_extra_arguments_and_preserve_other_goals(self):
        with tempfile.TemporaryDirectory() as root:
            for args in [('L0',), ('L4',), ('L01',), ('L1', ''), ('L1', 'order-A'), ('L1', 'bridge4'), ('L1', J, S)]:
                with self.subTest(args=args):
                    self.assertNotEqual(self.run_args(root, *args).returncode, 0)
            for label in ['S1', 'Q1', 'Q2', 'R1', 'R2', 'R3', 'R4', 'R5']:
                output = self.run_args(root, label)
                self.assertEqual(output.returncode, 0, output.stderr)
                test = output.stdout.splitlines()[-1].split('\t')
                self.assertEqual(test[test.index('./mvnw'):], ['./mvnw', '-o', '-Dmaven.repo.local=bin/m2-spring-petclinic', 'test'])
                self.assertEqual('-XX:CICompilerCount=4' in test[0], label in ('Q2', 'R3', 'R4'))
                self.assertNotIn('maven-abc.jfc', test[0])
