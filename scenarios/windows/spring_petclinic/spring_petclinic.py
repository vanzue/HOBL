# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

##
# Fast API building Workload
##

import base64
import logging
import re
import core.app_scenario
from core.parameters import Params
from datetime import datetime
from pathlib import Path

class SpringPetClinic(core.app_scenario.Scenario):

    module = __module__.split('.')[-1]
    prep_version = "10"
    resources = module + "_resources"


    # Set default parameters
    Params.setDefault(module, 'loops', '5')
    Params.setDefault(module, 'workspace_drive', 'E')
    Params.setDefault(module, 'defender_exclude', 'false')
    Params.setDefault(module, 'cpu_affinity', '')
    Params.setDefault(module, 'mvnw_fast', 'false')
    Params.setDefault(module, 'java_tool_options', '')
    Params.setDefault(module, 'foreground', 'false')
    Params.setDefault(module, 'default_jvm', '0', desc='Matched ARM64 baseline with Microsoft JDK 25+36 and default JIT/GC')
    Params.setDefault(module, 'icache_arm', '', desc='Windows ARM64: A official, B local original, C batch off, D batch on')


    def _configure_icache(self):
        self.icache_arm = str(Params.get(self.module, 'icache_arm') or '').strip().upper()
        if not self.icache_arm:
            return
        if self.icache_arm not in ('A', 'B', 'C', 'D'):
            raise ValueError('icache_arm must be A, B, C, D or empty')
        self.foreground = True
        baseline = '-XX:TieredStopAtLevel=1 -XX:CICompilerCount=2 -XX:+UseSerialGC'
        if self.java_tool_options and self.java_tool_options.split() != baseline.split():
            raise ValueError(f'icache_arm requires empty java_tool_options or: {baseline}')
        self.java_tool_options = baseline + ' -XX:+UnlockDiagnosticVMOptions'
        if self.icache_arm in ('C', 'D'):
            sign = '+' if self.icache_arm == 'D' else '-'
            self.java_tool_options += f' -XX:{sign}BatchNMethodICacheFlushes'


    def _upload_icache(self):
        helper = Path(__file__).with_name(self.resources) / 'spring_petclinic_icache.ps1'
        self._upload(str(helper), self.target, check_modified=False)
        if self.icache_arm == 'A':
            return
        name = 'jdk-original' if self.icache_arm == 'B' else 'jdk-batch'
        marker = fr'{self.workspace_drive}:\hobl-petclinic-volume\{name}\.hobl-icache.sha256'
        if not self._check_remote_file_exists(marker, in_exec_path=False):
            # Keep the two JDKs next to the host checkout, never in the repository.
            archive = Path(__file__).resolve().parents[4] / 'petclinic-jdks' / f'{name}.zip'
            if not archive.is_file():
                raise FileNotFoundError(f'Missing PetClinic JDK: {archive}')
            self._upload(str(archive), self.target, check_modified=False)


    def _parse_bool(self, raw, name):
        val = str(raw).strip().lower()
        if val in ('', '0', 'false', 'off', 'no', 'none'):
            return False
        if val in ('1', 'true', 'on', 'yes'):
            return True
        raise ValueError(f"{name} must be true/false, got '{raw}'")


    def _parse_cpu_affinity(self, raw):
        val = str(raw).strip()
        if not val or val.lower() in ('0', 'none', 'false', 'off'):
            return None
        try:
            mask = int(val, 0)
        except ValueError:
            raise ValueError(f"cpu_affinity must be a positive integer or hex mask (e.g. 0xF8000), got '{raw}'")
        if mask <= 0:
            raise ValueError(f"cpu_affinity must be > 0, got '{raw}'")
        return mask


    def _parse_defender_exclude(self, raw):
        val = str(raw).strip().lower()
        if val in ('', '0', 'false', 'off', 'no', 'none'):
            return None
        if val in ('1', 'true', 'on', 'yes', 'path'):
            return 'path'
        if val == 'all':
            return 'all'
        raise ValueError("defender_exclude must be false, true/path, or all")


    def _restore_defender_exclude(self):
        if not getattr(self, '_defender_exclude_applied', False):
            return
        logging.info("defender_exclude: restoring Defender exclusions")
        try:
            self._call(
                ["pwsh", f"-NoProfile -ExecutionPolicy Bypass -File \"{self._defender_script}\" -Action Restore"],
                fail_on_exception=False,
            )
        finally:
            self._defender_exclude_applied = False


    def setUp(self):
        # Get parameters
        self.platform = Params.get('global', 'platform')
        self.loops = Params.get(self.module, 'loops')
        drive = Params.get(self.module, 'workspace_drive')
        if not re.fullmatch(r'[A-Za-z]:?', drive):
            raise ValueError('workspace_drive must be a local drive letter, e.g. E')
        drive = drive[:1].upper()
        self.workspace_drive = drive
        self.drive_arg = f' -workspaceDrive {drive}'
        prep_suffix = f'{self.prep_version}-volume-{drive}'

        self.defender_exclude_mode = self._parse_defender_exclude(Params.get(self.module, 'defender_exclude'))
        self.cpu_affinity_mask = self._parse_cpu_affinity(Params.get(self.module, 'cpu_affinity'))
        self.mvnw_fast = self._parse_bool(Params.get(self.module, 'mvnw_fast'), 'mvnw_fast')
        self.foreground = self._parse_bool(Params.get(self.module, 'foreground'), 'foreground')
        self.java_tool_options = str(Params.get(self.module, 'java_tool_options') or '').strip()
        self.default_jvm = self._parse_bool(Params.get(self.module, 'default_jvm'), 'default_jvm')
        self._configure_icache()
        if self.default_jvm:
            if self.java_tool_options or self.icache_arm or self.cpu_affinity_mask or self.defender_exclude_mode:
                raise ValueError('default_jvm requires no java_tool_options, icache_arm, cpu_affinity or defender_exclude')
            if int(self.loops) < 1:
                raise ValueError('default_jvm requires at least one loop')
            self.mvnw_fast = self.foreground = True
        self.mvnw_fast_arg = ' -mvnwFast' if self.mvnw_fast else ''
        self.foreground_arg = ' -foreground' if self.foreground else ''
        if self.java_tool_options:
            if not re.fullmatch(r'[A-Za-z0-9_\-=+:.,/\s]+', self.java_tool_options):
                raise ValueError(f"java_tool_options contains unsupported characters: '{self.java_tool_options}'")
            b64 = base64.b64encode(self.java_tool_options.encode('utf-8')).decode('ascii')
            self.java_tool_options_arg = f' -javaToolOptionsB64 {b64}'
            logging.info("java_tool_options: will set JAVA_TOOL_OPTIONS=%s", self.java_tool_options)
        else:
            self.java_tool_options_arg = ''
        self.run_args = self.drive_arg + self.mvnw_fast_arg + self.foreground_arg + self.java_tool_options_arg
        if self.icache_arm:
            self.run_args += f' -icacheArm {self.icache_arm}'
        if self.cpu_affinity_mask is not None:
            logging.info("cpu_affinity: will pin workload process tree to mask 0x%X", self.cpu_affinity_mask)
        if self.mvnw_fast:
            logging.info("mvnw_fast: enabled pure-cmd cache-hit Maven wrapper fast path")
        if self.foreground:
            logging.info("foreground: requiring a focused console throughout each Maven phase")
        self._defender_exclude_applied = False
        self._defender_script = f"{self.dut_exec_path}\\defender_exclude.ps1"

        self.target = f"{self.dut_exec_path}\\{self.resources}"

        # Test if already set up
        if self.checkPrepStatus([self.module + prep_suffix]):
            logging.info("Preparing for first use.")

            # Copy over resources to DUT
            logging.info(f"Uploading test files to {self.target}")
            self._upload(f"scenarios\\windows\\{self.module}\\{self.resources}", self.dut_exec_path)

            # Excute prep script
            logging.info("Executing prep, this make take 10-15 minutes...")
            try:
                prep_args = self.drive_arg + (' -defaultJvm' if self.default_jvm else '')
                self._call(["pwsh", f"{self.target}\\{self.module}_prep.ps1{prep_args}"], fail_on_exception=False, timeout=3600)
            finally:
                self._copy_data_from_remote(self.result_dir)
            self.createPrepStatusControlFile(prep_suffix)

        if self.icache_arm:
            self._upload_icache()
        if self.default_jvm:
            volume = Path(__file__).with_name(self.resources) / 'spring_petclinic_volume.ps1'
            self._upload(str(volume), self.target, check_modified=False)
            self._upload(r"utilities\open_source\PetClinicBaseline.java", self.target, check_modified=False)
        if self.mvnw_fast or self.java_tool_options or self.foreground:
            logging.info("Uploading updated spring_petclinic_run.ps1 to %s", self.target)
            self._upload(
                f"scenarios\\windows\\{self.module}\\{self.resources}\\spring_petclinic_run.ps1",
                self.target,
                check_modified=False,
            )
        if self.mvnw_fast:
            logging.info("mvnw_fast: uploading mvnw_fast.cmd to %s", self.target)
            self._upload(
                f"scenarios\\windows\\{self.module}\\{self.resources}\\mvnw_fast.cmd",
                self.target,
                check_modified=False,
            )

        if self.defender_exclude_mode:
            logging.info(
                "defender_exclude: uploading helper and applying exclusion (drive=%s, mode=%s)",
                self.workspace_drive,
                self.defender_exclude_mode,
            )
            self._upload(
                f"scenarios\\windows\\{self.module}\\{self.resources}\\defender_exclude.ps1",
                self.dut_exec_path,
                check_modified=False,
            )
            self._defender_exclude_applied = True
            try:
                self._call([
                    "pwsh",
                    f"-NoProfile -ExecutionPolicy Bypass -File \"{self._defender_script}\" -Action Apply -WorkspaceDrive {self.workspace_drive} -Mode {self.defender_exclude_mode}",
                ])
                # Call base class setUp() to dump config, call tool callbacks, and start measurment
                core.app_scenario.Scenario.setUp(self)
            except Exception:
                self._restore_defender_exclude()
                raise
        else:
            # Call base class setUp() to dump config, call tool callbacks, and start measurment
            core.app_scenario.Scenario.setUp(self)


    def runTest(self):
        if self.default_jvm and self.trace_providers:
            raise ValueError('Disable trace collection for default_jvm scoring')
        start_time = datetime.now().astimezone().isoformat()
        for i in range(int(self.loops)):
            logging.info(f"Running loop {i + 1}")
            if self.default_jvm:
                cmd = (f'-NoProfile -File "{self.target}\\{self.module}_run.ps1" -startTime {start_time}'
                       f'{self.run_args} -defaultJvmLoop {i + 1}')
                self._call(["pwsh", cmd], fail_on_exception=False)
                evidence = fr'{self.dut_data_path}\default-jvm-{i + 1}\phase-times.tsv'
                if not self._check_remote_file_exists(evidence, in_exec_path=False):
                    raise RuntimeError(f'Missing verified baseline timings: {evidence}')
            elif self.cpu_affinity_mask is not None:
                mask_hex = f"0x{self.cpu_affinity_mask:X}"
                cmd = (
                    f"-NoProfile -Command \""
                    f"[System.Diagnostics.Process]::GetCurrentProcess().ProcessorAffinity = [IntPtr]{mask_hex}; "
                    f"Write-Host ('cpu_affinity: applied mask 0x{{0:X}}' -f ([System.Diagnostics.Process]::GetCurrentProcess().ProcessorAffinity.ToInt64())); "
                    f"& '{self.target}\\{self.module}_run.ps1' -startTime '{start_time}'{self.run_args}; "
                    f"exit $LASTEXITCODE\""
                )
                self._call(["pwsh", cmd], fail_on_exception=False)
            else:
                self._call(["pwsh", f"{self.target}\\{self.module}_run.ps1 -startTime {start_time}{self.run_args}"], fail_on_exception=False)


    def tearDown(self):
        logging.info("Performing teardown.")
        # Call base class tearDown() to stop measurment, copy back data from DUT, and call tool callbacks
        try:
            core.app_scenario.Scenario.tearDown(self)
        finally:
            self._restore_defender_exclude()


    def kill(self):
        try:
            logging.debug("Killing powershell shell")
            self._kill("pwsh.exe")
        except:
            pass

