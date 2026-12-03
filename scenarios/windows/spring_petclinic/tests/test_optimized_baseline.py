# Copyright (c) Microsoft. Licensed under the MIT license.
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[4]
MAC = ROOT / 'scenarios/macos/mac_spring_petclinic'
WINDOWS = ROOT / 'scenarios/windows/spring_petclinic'


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ScenarioTests(unittest.TestCase):
    def scenario(self, mac=False):
        core = types.ModuleType('core')
        app = types.ModuleType('core.app_scenario')
        app.Scenario = type('Scenario', (), {'setUp': lambda self: None})
        core.app_scenario = app
        params = types.ModuleType('core.parameters')
        values = {'platform': 'macos' if mac else 'windows', 'loops': '2', 'wrapper_shell': 'pwsh',
                  'workspace_drive': 'E:', 'workspace_filesystem': 'ReFS'}
        params.Params = type('Params', (), {'setDefault': Mock(), 'get': Mock(side_effect=lambda s, k: values[k])})
        path = MAC / 'mac_spring_petclinic.py' if mac else WINDOWS / 'spring_petclinic.py'
        with patch.dict(sys.modules, {'core': core, 'core.app_scenario': app, 'core.parameters': params}):
            module = load(path, path.stem)
        obj = module.MacSpringPetClinic() if mac else module.SpringPetClinic()
        obj.dut_exec_path = '/Users/Shared/hobl_bin' if mac else r'D:\hobl_bin'
        obj.result_dir = 'results'
        for key in ('_upload', '_call', '_copy_data_from_remote', '_remote_make_dir', 'createPrepStatusControlFile'):
            setattr(obj, key, Mock())
        obj.checkPrepStatus = Mock(return_value='missing')
        obj._check_remote_file_exists = Mock(return_value=True)
        return obj, values

    def test_prep_and_run_share_selected_configuration(self):
        obj, _ = self.scenario()
        obj.setUp()
        obj.runTest()
        self.assertIn('-workspaceDrive E', obj._call.call_args_list[0].args[0][1])
        for call in obj._call.call_args_list:
            command = call.args[0][1]
            self.assertIn('-expectedFilesystem ReFS', command)
            self.assertIn('-wrapperShell pwsh', command)
            self.assertNotIn('fail_on_exception', call.kwargs)
        obj.createPrepStatusControlFile.assert_called_once_with('11-optimized-E-ReFS')
        obj._upload.assert_any_call(r'scenarios\common\petclinic_baseline\jdk.json', obj.target, check_modified=False)

    def test_bad_drive_and_filesystem_fail_before_upload(self):
        for key, value in (('workspace_drive', 'E & whoami'), ('workspace_filesystem', 'unknown')):
            with self.subTest(key=key):
                obj, values = self.scenario()
                values[key] = value
                with self.assertRaises(ValueError):
                    obj.setUp()
                obj._upload.assert_not_called()

    def test_failure_does_not_mark_either_platform_prepared(self):
        for mac in (False, True):
            with self.subTest(mac=mac):
                obj, _ = self.scenario(mac)
                obj._call.side_effect = RuntimeError('prep failed')
                with self.assertRaises(RuntimeError):
                    obj.setUp()
                obj.createPrepStatusControlFile.assert_not_called()
                obj._copy_data_from_remote.assert_called_once()

    def test_reuses_prepared_artifacts_but_recovers_missing_manifest(self):
        for mac in (False, True):
            with self.subTest(mac=mac):
                obj, _ = self.scenario(mac)
                obj.checkPrepStatus.return_value = ''
                obj.setUp()
                obj._upload.assert_not_called()
                obj._check_remote_file_exists.assert_called_once_with(
                    f'{obj.target}/jdk.json' if mac else os.path.join(obj.target, 'jdk.json'), in_exec_path=False)
                obj._check_remote_file_exists.return_value = False
                obj.setUp()
                self.assertTrue(obj._upload.called)


class MacPinnedJdkTests(unittest.TestCase):
    def test_empty_java_property_does_not_break_pin_validation(self):
        runner = load(MAC / 'mac_spring_petclinic_resources/petclinic_baseline.py', 'baseline')
        pin = {'runtime': '25.0.5.0.2+1-LTS', 'macos-aarch64.tar.gz': 'test-digest'}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / ('jdk-' + pin['runtime'])
            dest.mkdir()
            (dest / '.hobl-sha256').write_text(pin['macos-aarch64.tar.gz'])
            for vendor in ('Microsoft', ''):
                settings = ('Property settings:\n    java.class.path = \n'
                            f"    java.runtime.version = {pin['runtime']}\n"
                            f'    java.vendor = {vendor}\n    os.arch = aarch64\n')
                with self.subTest(vendor=vendor), patch.object(runner, 'output', return_value=settings):
                    if vendor:
                        self.assertEqual(runner.pinned_jdk(root, pin, prepare=True), dest)
                    else:
                        with self.assertRaisesRegex(RuntimeError, 'Wrong JDK: java.vendor'):
                            runner.pinned_jdk(root, pin, prepare=True)


class MacRunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner = load(MAC / 'mac_spring_petclinic_resources/petclinic_baseline.py', 'baseline')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.src = self.root / 'spring-petclinic'
        self.reports = self.src / 'target/surefire-reports'
        self.reports.mkdir(parents=True)
        (self.src / 'target/jacoco.exec').write_bytes(b'execution data')
        self.jdk = self.root / 'jdk'
        self.pin = {'runtime': '25.0.5.0.2+1-LTS'}
        props = {'java.runtime.version': self.pin['runtime'], 'java.vendor': 'Microsoft', 'os.arch': 'aarch64',
                 'java.home': str(self.jdk)}
        for key in ('user.home', 'java.io.tmpdir', 'localRepository', 'basedir', 'java.class.path',
                    'surefire.test.class.path', 'surefire.real.class.path'):
            props[key] = str(self.root / key)
        self.props = props
        self.write_report()
        self.log = 'Tests run: 56, Failures: 0, Errors: 0, Skipped: 2'

    def write_report(self):
        suite = ET.Element('testsuite')
        properties = ET.SubElement(suite, 'properties')
        for key, value in self.props.items():
            ET.SubElement(properties, 'property', name=key, value=value)
        ET.SubElement(suite, 'testcase', name='test', classname='PetClinicTests')
        ET.ElementTree(suite).write(self.reports / 'TEST-executed.xml')

    def check(self):
        return self.runner.check_reports(self.src, self.root, self.jdk, self.pin, self.log)

    def test_accepts_matching_fork_and_fully_skipped_suite(self):
        (self.reports / 'TEST-skipped.xml').write_text('<testsuite><testcase><skipped/></testcase></testsuite>')
        self.assertEqual(len(self.check()), 2)

    def test_rejects_mismatched_runtime_or_external_paths(self):
        for key, value in (('java.runtime.version', '25+36-LTS'), ('java.vendor', 'Other'),
                           ('java.io.tmpdir', str(self.root.parent / 'external'))):
            with self.subTest(key=key):
                old = self.props[key]
                self.props[key] = value
                self.write_report()
                with self.assertRaises(RuntimeError):
                    self.check()
                self.props[key] = old

    def test_rejects_missing_coverage_and_changed_test_results(self):
        self.log = 'Tests run: 54, Failures: 0, Errors: 0, Skipped: 0'
        with self.assertRaises(RuntimeError):
            self.check()
        self.log = 'Tests run: 56, Failures: 0, Errors: 0, Skipped: 2'
        (self.src / 'target/jacoco.exec').unlink()
        with self.assertRaisesRegex(RuntimeError, 'JaCoCo'):
            self.check()

    def test_maven_failure_is_not_a_timing_result(self):
        with patch.object(self.runner.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'mvnw')):
            with self.assertRaises(subprocess.CalledProcessError):
                self.runner.maven(['mvnw', 'test'], self.src, {}, self.root / 'failed.log')

    def test_internal_jdk_symlinks_are_allowed_but_external_links_are_not(self):
        link = Mock()
        link.is_symlink.return_value = True
        with patch.object(Path, 'rglob', return_value=[link]):
            link.resolve.return_value = self.root / 'jdk/legal/java.base/LICENSE'
            self.runner.check_workspace(self.root)
            link.resolve.return_value = self.root.parent / 'external'
            with self.assertRaisesRegex(RuntimeError, 'Symlink leaves'):
                self.runner.check_workspace(self.root)


@unittest.skipUnless(sys.platform == 'win32', 'PowerShell evidence validation requires Windows')
class WindowsEvidenceTests(MacRunnerTests):
    test_internal_jdk_symlinks_are_allowed_but_external_links_are_not = None

    def check(self):
        helper = WINDOWS / 'spring_petclinic_resources/PetClinic-Environment.ps1'
        wrapper = self.root / 'mvnw.ps1'
        wrapper.write_text(
            'Write-Output "Apache Maven 3.9.11"\n'
            'Write-Output "Maven home: $env:MAVEN_USER_HOME\\wrapper\\dists\\maven"\n'
            f'$global:LASTEXITCODE = {getattr(self, "maven_exit", 0)}\n')
        (self.root / 'test.log').write_text(self.log)
        # The validator archives reports only after all guards have passed.
        archive = self.root / 'tests.zip'
        if archive.exists():
            archive.unlink()
        script = self.root / 'validate.ps1'
        script.write_text(
            'param($Helper, $Root)\n'
            '. $Helper\n'
            '$env:MAVEN_USER_HOME = "$Root\\m2"\n'
            '$context = @{ Root=$Root; Source="$Root\\spring-petclinic"; Jdk="$Root\\jdk"; '
            'Pin=@{runtime="25.0.5.0.2+1-LTS"}; Wrapper="$Root\\mvnw.ps1"; Repo="$Root\\m2\\repository" }\n'
            'Save-PetClinicEvidence $context $Root\n')
        result = subprocess.run(
            ['pwsh', '-NoProfile', '-File', str(script), str(helper), str(self.root)],
            text=True, capture_output=True)
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)
        self.assertTrue(archive.is_file())
        return list(self.reports.glob('TEST-*.xml'))

    def test_rejects_path_traversal_outside_workspace(self):
        self.props['java.io.tmpdir'] = str(self.root / '..' / 'external')
        self.write_report()
        with self.assertRaises(RuntimeError):
            self.check()

    def test_maven_failure_is_not_a_timing_result(self):
        self.maven_exit = 1
        with self.assertRaisesRegex(RuntimeError, 'Reading Maven version failed'):
            self.check()


if __name__ == '__main__':
    unittest.main()
