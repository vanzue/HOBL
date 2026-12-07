# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

##
# Fast API building Workload
##

import logging
import os
from pathlib import Path
import core.app_scenario
from core.parameters import Params
from datetime import datetime

class SpringPetClinic(core.app_scenario.Scenario):

    module = __module__.split('.')[-1]
    prep_version = "9"
    resources = module + "_resources"


    # Set default parameters
    Params.setDefault(module, 'loops', '5')
    Params.setDefault(module, 'paired_trace', '0')
    Params.setDefault(module, 'clean_baseline', '0')
    Params.setDefault(module, 'ppm_unpark', '0')
    Params.setDefault(module, 'core_freq_sweep', '0')
    Params.setDefault(module, 'hibernate_probe', '0')
    Params.setDefault(module, 'hibernate_pmu', '0')
    Params.setDefault(module, 'hibernate_attribution', '0')
    Params.setDefault(module, 'pmu_mode', '')
    Params.setDefault(module, 'pmc_profile', 'default')
    Params.setDefault(module, 'pin_core', '')
    Params.setDefault(module, 'pin_exclusive', '0')
    Params.setDefault(module, 'pin_scope', 'package')
    Params.setDefault(module, 'package_gc', 'default')
    Params.setDefault(module, 'workspace_drive', '')
    Params.setDefault(module, 'lookup_control', '0')


    def setUp(self):
        # Get parameters
        self.platform = Params.get('global', 'platform')
        self.loops = Params.get(self.module, 'loops')

        self.target = f"{self.dut_exec_path}\\{self.resources}"
        self.paired = Params.get(self.module, 'paired_trace') == '1'
        clean_bl = Params.get(self.module, 'clean_baseline')
        if clean_bl not in ('0', '1'):
            raise ValueError('clean_baseline must be 0 or 1')
        self.clean_baseline = clean_bl == '1'
        ppm_unpark = Params.get(self.module, 'ppm_unpark')
        if ppm_unpark not in ('0', '1'):
            raise ValueError('ppm_unpark must be 0 or 1')
        self.ppm_unpark = ppm_unpark == '1'
        if self.ppm_unpark and not self.clean_baseline:
            raise ValueError('ppm_unpark=1 requires clean_baseline=1')
        cfs = Params.get(self.module, 'core_freq_sweep')
        if cfs not in ('0', '1'):
            raise ValueError('core_freq_sweep must be 0 or 1')
        self.core_freq_sweep = cfs == '1'
        if self.core_freq_sweep:
            source = Path('scenarios', 'windows', self.module, self.resources)
            for name in ('core_freq_kernels.asm', 'core_freq_sweep.c', 'core_freq_sweep.ps1'):
                self._upload(str(source / name), self.dut_exec_path, check_modified=False)
            self.core_freq_runner = f'{self.dut_exec_path}\\core_freq_sweep.ps1'
            core.app_scenario.Scenario.setUp(self)
            return
        focus = Params.get(self.module, 'hibernate_probe')
        pmu = Params.get(self.module, 'hibernate_pmu')
        mode = Params.get(self.module, 'pmu_mode')
        self.validated_pmu = mode == 'validated'
        self.pmc_profile = Params.get(self.module, 'pmc_profile') or 'default'
        if self.pmc_profile not in ('default', 'cpi'):
            raise ValueError('pmc_profile must be default or cpi')
        pin_core = Params.get(self.module, 'pin_core').strip()
        if pin_core:
            if not pin_core.isdigit() or not (0 <= int(pin_core) < 64):
                raise ValueError('pin_core must be an integer in 0..63')
        self.pin_core = pin_core
        pin_exclusive = Params.get(self.module, 'pin_exclusive')
        if pin_exclusive not in ('0', '1'):
            raise ValueError('pin_exclusive must be 0 or 1')
        self.pin_exclusive = pin_exclusive == '1'
        if self.pin_exclusive and not self.pin_core:
            raise ValueError('pin_exclusive requires pin_core')
        self.pin_scope = (Params.get(self.module, 'pin_scope') or 'package').strip()
        if self.pin_scope not in ('package', 'test', 'all'):
            raise ValueError('pin_scope must be package, test, or all')
        if self.pin_scope != 'package' and not self.pin_core:
            raise ValueError('pin_scope requires pin_core')
        self.package_gc = (Params.get(self.module, 'package_gc') or 'default').strip()
        if self.package_gc not in ('default', 'epsilon', 'serial'):
            raise ValueError('package_gc must be default, epsilon, or serial')
        attrib = Params.get(self.module, 'hibernate_attribution')
        self.attribution = attrib == '1'
        lookup = Params.get(self.module, 'lookup_control')
        if lookup not in ('0', '1'):
            raise ValueError('lookup_control must be 0 or 1')
        self.lookup = lookup == '1'
        if self.lookup:
            drive = Params.get(self.module, 'workspace_drive').upper().rstrip(':')
            if (self.loops != '1' or Params.get('global', 'iterations') != '1' or drive != 'E'
                    or self.paired or focus != '0' or pmu != '0' or mode or attrib != '0'
                    or self.training_mode == '1' or self.collection_enabled == '0'
                    or 'power_mode' not in self.tools.split() or Params.get('power_mode', 'mode') != 'best performance'
                    or set(self.tools.split()) - {'auto_recharge','display','audio_volume','run_report','power_mode'}
                    or Params.getCalculated('trace_providers').strip()):
                raise ValueError('lookup_control requires one standalone ReFS/best-performance iteration, with exclusive PMCs')
            source = Path('scenarios', 'windows', self.module, self.resources)
            common = Path('scenarios', 'common', 'petclinic_trace')
            inputs = self.dut_exec_path + '\\petclinic_lookup_inputs'
            self._remote_make_dir(inputs)
            for name in ('Lookup.java', 'lookup.c', 'reference.inc', 'jars.tsv'):
                self._upload(str(common / 'lookup' / name), inputs, check_modified=False)
            for path in (common / 'paired-jdk.json', source / 'paired-jdk.ps1', source / 'lookup-stage.ps1',
                         source / 'build-lookup.ps1', source / 'capture-pmu.ps1',
                         source / 'lookup-canary.asm', source / 'lookup-canary.c',
                         source / 'lookup-stacks.wprp', Path('providers', 'petclinic_arm64_pmc.wprp')):
                self._upload(str(path), self.dut_exec_path, check_modified=False)
            self.lookup_cmd = f'"{self.dut_exec_path}\\lookup-stage.ps1" -workspaceDrive {drive}'
            self.lookup_canary = f'"{self.dut_exec_path}\\capture-pmu.ps1" -workspaceDrive {drive} -Stage lookup-canary'
            self._call(['pwsh', self.lookup_cmd + ' -Mode Prepare'], fail_on_exception=False, timeout=900)
            super().setUp()
            if self.trace_started:
                raise RuntimeError('Unexpected framework trace in lookup mode')
            return
        if attrib not in ('0', '1') or (self.attribution and not self.validated_pmu):
            raise ValueError('hibernate_attribution requires pmu_mode=validated')
        if self.pmc_profile != 'default' and not self.validated_pmu:
            raise ValueError('pmc_profile requires pmu_mode=validated')
        if (self.pin_core or self.pin_exclusive or self.pin_scope != 'package' or self.package_gc != 'default') and not (self.validated_pmu or self.clean_baseline):
            raise ValueError('pin_core, pin_exclusive, pin_scope, and package_gc require pmu_mode=validated or clean_baseline=1')
        if self.clean_baseline:
            if self.paired or focus != '0' or pmu != '0' or mode or self.attribution or self.lookup:
                raise ValueError('clean_baseline=1 cannot be combined with paired_trace, hibernate_probe, hibernate_pmu, pmu_mode, attribution, or lookup_control')
            if Params.getCalculated('trace_providers').strip():
                raise ValueError('clean_baseline=1 requires no trace_providers (zero ETW/WPR)')
            drive = Params.get(self.module, 'workspace_drive').upper()
            if drive not in ('E', 'E:'):
                raise ValueError('clean_baseline=1 requires workspace_drive=E (local ReFS)')
            self.paired_runner = f'{self.dut_exec_path}\\spring_petclinic_full.ps1'
            self.paired_args = f'-workspaceDrive {drive[0]} -NoTrace'
            if self.pin_core:
                self.paired_args += f' -PinCore {self.pin_core}'
            if self.pin_exclusive:
                self.paired_args += ' -PinExclusive'
            if self.pin_scope != 'package':
                self.paired_args += f' -PinScope {self.pin_scope}'
            if self.package_gc != 'default':
                self.paired_args += f' -PackageGc {self.package_gc}'
            source = Path('scenarios', 'windows', self.module, self.resources)
            for name in ('spring_petclinic_full.ps1', 'paired-jdk.ps1'):
                self._upload(str(source / name), self.dut_exec_path, check_modified=False)
            if self.ppm_unpark:
                self._upload(str(source / 'ppm_tune.ps1'), self.dut_exec_path, check_modified=False)
                self.ppm_tuner = f'{self.dut_exec_path}\\ppm_tune.ps1'
            self._upload(os.path.join('scenarios', 'common', 'petclinic_trace', 'paired-jdk.json'),
                         self.dut_exec_path, check_modified=False)
            self._upload(os.path.join('scenarios', 'common', 'petclinic_trace', 'phaseclock'), self.dut_exec_path)
            self._call(['pwsh', f'"{self.paired_runner}" -workspaceDrive {drive[0]} -Mode Prep'],
                       fail_on_exception=False, timeout=3600)
            core.app_scenario.Scenario.setUp(self)
            if getattr(self, 'trace_started', False):
                raise RuntimeError('Unexpected framework trace in clean_baseline mode')
            return
        if mode not in ('', 'validated') or (self.validated_pmu and (
                not self.paired or focus != '1' or pmu != '1' or self.loops != '1'
                or Params.get('global', 'iterations') != '1' or 'power_mode' not in self.tools.split()
                or Params.get('power_mode', 'mode') != 'best performance'
                or set(self.tools.split()) - {'auto_recharge', 'display', 'audio_volume', 'run_report', 'power_mode'}
                or Params.getCalculated('trace_providers').strip())):
            raise ValueError('pmu_mode=validated needs one paired Hibernate PMC iteration, best performance, '
                             'and no other trace tools (omit power_light and etl_trace)')
        if pmu not in ('0', '1') or (pmu == '1' and not self.paired):
            raise ValueError('hibernate_pmu requires paired_trace=1')
        if focus not in ('0', '1') or (focus == '1' and not self.paired):
            raise ValueError('hibernate_probe must be 0 or 1 and requires paired_trace=1 when enabled')
        if self.paired:
            drive = Params.get(self.module, 'workspace_drive').upper()
            if drive not in ('E', 'E:'):
                raise ValueError('paired_trace requires workspace_drive=E (local ReFS)')
            if (self.training_mode == '1' or self.collection_enabled == '0'
                    or Params.get('global', 'trace_filemode') != '1'):
                raise ValueError('paired_trace requires collection in WPR file mode outside training')
            self.paired_runner = f'{self.dut_exec_path}\\spring_petclinic_full.ps1'
            self.paired_args = f'-workspaceDrive {drive[0]}'
            if focus == '1':
                self.paired_args += ' -HibernateProbe'
            source = Path('scenarios', 'windows', self.module, self.resources)
            for name in ('spring_petclinic_full.ps1', 'paired-jdk.ps1'):
                self._upload(str(source / name), self.dut_exec_path, check_modified=False)
            self._upload(os.path.join('scenarios', 'common', 'petclinic_trace', 'paired-jdk.json'),
                         self.dut_exec_path, check_modified=False)
            self._upload(os.path.join('scenarios', 'common', 'petclinic_trace', 'phaseclock'), self.dut_exec_path)
            if self.validated_pmu:
                wprp_name = 'petclinic_arm64_pmc_cpi.wprp' if self.pmc_profile == 'cpi' else 'petclinic_arm64_pmc.wprp'
                for path in (source / 'PmuCanary.cs', source / 'capture-pmu.ps1',
                             Path('providers', wprp_name)):
                    self._upload(str(path), self.dut_exec_path, check_modified=False)
                self.pmu_capture = f'"{self.dut_exec_path}\\capture-pmu.ps1" -workspaceDrive {drive[0]} -PmcProfile {self.pmc_profile}'
                if self.attribution:
                    self._upload(str(source / 'build-jitmap.ps1'), self.dut_exec_path, check_modified=False)
                    self.paired_args += ' -Attribution'
                super().setUp()
                if self.trace_started:
                    raise RuntimeError('Unexpected framework trace in exclusive PMC mode')
                return
            self._call(['pwsh', f'"{self.paired_runner}" {self.paired_args} -Mode Prep'],
                       fail_on_exception=False, timeout=3600)
            # Use HOBL's single WPR session; keep other requested providers.
            previous = Params.getCalculated('trace_providers')
            providers = previous + ' petclinic_cpu_file.wprp'
            if pmu == '1':
                providers += ' petclinic_arm64_pmc.wprp'
            Params.setCalculated('trace_providers', providers)
            try:
                super().setUp()
            finally:
                Params.setCalculated('trace_providers', previous)
            if not self.trace_started:
                raise RuntimeError('PetClinic ETL recording did not start')
            return

        # Test if already set up
        if self.checkPrepStatus([self.module + self.prep_version]):
            logging.info("Preparing for first use.")

            # Copy over resources to DUT
            logging.info(f"Uploading test files to {self.target}")
            self._upload(f"scenarios\\windows\\{self.module}\\{self.resources}", self.dut_exec_path)
            self._upload(os.path.join('scenarios', 'common', 'petclinic_trace'), self.dut_exec_path)

            # Excute prep script
            logging.info("Executing prep, this make take 10-15 minutes...")
            try:
                # Passing PetClinic tests deliberately print Java exception traces.
                self._call(["pwsh", f"{self.target}\\{self.module}_prep.ps1"], fail_on_exception=False, timeout=3600)
            finally:
                self._copy_data_from_remote(self.result_dir)
            self.createPrepStatusControlFile(self.prep_version)
        else:
            # Refresh only diagnostic code; keep the classpath and offline cache from prep.
            self._upload(os.path.join('scenarios', 'windows', self.module, self.resources,
                                      self.module + '_run.ps1'), self.target, check_modified=False)
            self._upload(os.path.join('scenarios', 'common', 'petclinic_trace'), self.dut_exec_path)

        # Call base class setUp() to dump config, call tool callbacks, and start measurment
        core.app_scenario.Scenario.setUp(self)


    def runTest(self):
        if getattr(self, 'core_freq_sweep', False):
            self._call(['pwsh', f'"{self.core_freq_runner}"'], fail_on_exception=False, timeout=600)
            return
        if self.lookup:
            from .pmu_audit import audit
            try:
                self._call(['pwsh', self.lookup_canary], timeout=600)
            finally:
                self._copy_data_from_remote(self.result_dir)
            audit(Path(self.result_dir), 'lookup-canary')
            self._call(['pwsh', self.lookup_cmd + ' -Mode Record'], fail_on_exception=False, timeout=3600)
            self.lookup_recorded = True
            return
        if self.validated_pmu:
            from .pmu_audit import audit
            result = Path(self.result_dir)
            phase = 'canary'
            try:
                try:
                    self._call(['pwsh', f'{self.pmu_capture} -Stage canary'], timeout=600)
                finally:
                    self._copy_data_from_remote(self.result_dir)
                audit(result, 'canary')
                phase = 'prep'
                self._call(['pwsh', f'"{self.paired_runner}" {self.paired_args} -Mode Prep'],
                           fail_on_exception=False, timeout=3600)
                phase = 'petclinic'
                extra = ' -Attribution' if self.attribution else ''
                if self.pin_core:
                    extra += f' -PinCore {self.pin_core}'
                if self.pin_exclusive:
                    extra += ' -PinExclusive'
                if self.pin_scope != 'package':
                    extra += f' -PinScope {self.pin_scope}'
                if self.package_gc != 'default':
                    extra += f' -PackageGc {self.package_gc}'
                self._call(['pwsh', f'{self.pmu_capture} -Stage petclinic{extra}'], fail_on_exception=False, timeout=3600)
                self.pmu_captured = True
            except Exception as exc:
                (result / 'pmu-outcome.txt').write_text(f'{phase} failed: {exc}\n'
                    + ('PetClinic was not started.\n' if phase == 'canary' else ''), encoding='utf-8')
                raise
            return
        start_time = datetime.now().astimezone().isoformat()
        ppm_applied = False
        try:
            if getattr(self, 'ppm_unpark', False):
                self._call(['pwsh', f'"{self.ppm_tuner}" -Action Apply'], fail_on_exception=True, timeout=120)
                ppm_applied = True
            for i in range(int(self.loops)):
                logging.info(f"Running loop {i + 1}")
                if self.paired or self.clean_baseline:
                    self._call(['pwsh', f'"{self.paired_runner}" {self.paired_args} -Mode Run'],
                               fail_on_exception=False, timeout=3600)
                    continue
                args = f"{self.target}\\{self.module}_run.ps1 -startTime {start_time}"
                self._call(["pwsh", args], fail_on_exception=False, timeout=3600)
        finally:
            if ppm_applied:
                self._call(['pwsh', f'"{self.ppm_tuner}" -Action Restore'], fail_on_exception=False, timeout=120)


    def tearDown(self):
        logging.info("Performing teardown.")
        # Call base class tearDown() to stop measurment, copy back data from DUT, and call tool callbacks
        core.app_scenario.Scenario.tearDown(self)
        if getattr(self, 'lookup_recorded', False):
            from scenarios.common.petclinic_trace.lookup.lookup_audit import audit_lookup
            audit_lookup(Path(self.result_dir) / 'lookup', 'Windows')
        if getattr(self, 'pmu_captured', False):
            from .pmu_audit import audit
            try:
                audit(Path(self.result_dir), 'petclinic')
            except Exception as exc:
                (Path(self.result_dir) / 'pmu-outcome.txt').write_text(f'PetClinic: {exc}\n', encoding='utf-8')
                raise
            (Path(self.result_dir) / 'pmu-outcome.txt').write_text(
                'Passed PMU-only canary; first build met coverage gate. Windows native stacks not collected.\n',
                encoding='utf-8')


    def kill(self):
        try:
            logging.debug("Killing powershell shell")
            self._kill("pwsh.exe")
        except:
            pass

