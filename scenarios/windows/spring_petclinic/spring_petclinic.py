# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

##
# Fast API building Workload
##

import logging
import re
import core.app_scenario
from core.parameters import Params
from datetime import datetime

class SpringPetClinic(core.app_scenario.Scenario):

    module = __module__.split('.')[-1]
    prep_version = "9"
    resources = module + "_resources"


    # Set default parameters
    Params.setDefault(module, 'loops', '5')
    Params.setDefault(module, 'foreground', '0')
    Params.setDefault(module, 'paired_ac', '0')
    Params.setDefault(module, 'concurrency_trace', '0')
    Params.setDefault(module, 'paired_pmu', '0')
    Params.setDefault(module, 'branchfetch_q0', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'datarefill_q0', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'stall4_q0', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'backendsplit_q0', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'order_cross', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'j4_q0', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'j4_order', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'maven_abc_q0', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'maven_abc_score', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'core_freq_unlock', '0')
    Params.setDefault(module, 'workspace_drive', '')
    Params.setDefault(module, 'workspace_filesystem', '')
    Params.setDefault(module, 'affinity_mask', '')
    Params.setDefault(module, 'thread_pin', '')
    Params.setDefault(module, 'h1', 'off', valOptions=['off', 'qualify', 'score', 'stateq', 'states'])


    def setUp(self):
        # Get parameters
        self.platform = Params.get('global', 'platform')
        self.loops = Params.get(self.module, 'loops')
        mode = Params.get(self.module, 'h1')
        self.state_replay = mode in ('stateq', 'states')
        self.h1 = {'stateq':'qualify', 'states':'score'}.get(mode, mode)
        if self.h1 not in ('off','qualify','score'):
            raise ValueError('Unexpected H1 stage')
        unlock = Params.get(self.module, 'core_freq_unlock').strip()
        if unlock not in ('0', '1'):
            raise ValueError('core_freq_unlock must be 0 or 1')
        self.core_freq_unlock = unlock == '1'
        affinity_mask = Params.get(self.module, 'affinity_mask').strip()
        if affinity_mask:
            if not re.fullmatch(r'(?:0[xX])?[0-9a-fA-F]{1,16}', affinity_mask):
                raise ValueError('affinity_mask must be a non-zero hex bitmask, e.g. 0xF8000')
            mask_value = int(affinity_mask, 16)
            if mask_value <= 0:
                raise ValueError('affinity_mask must be a non-zero hex bitmask, e.g. 0xF8000')
            affinity_mask = f'0x{mask_value:X}'
        self.affinity_arg = f' -affinityMask {affinity_mask}' if affinity_mask else ''
        thread_pin = Params.get(self.module, 'thread_pin').strip()
        if thread_pin:
            m = re.fullmatch(r'(\d{1,2}):(?:0[xX])?([0-9a-fA-F]{1,16})', thread_pin)
            if not m:
                raise ValueError('thread_pin must be <mainCore>:<otherHexMask>, e.g. 19:0x7FFFF')
            main_core = int(m[1])
            other_mask = int(m[2], 16)
            if main_core >= 64 or other_mask <= 0 or (other_mask & (1 << main_core)):
                raise ValueError('thread_pin requires 0<=mainCore<64 and non-zero otherMask disjoint from mainCore')
            thread_pin = f'{main_core}:0x{other_mask:X}'
        if affinity_mask and thread_pin:
            raise ValueError('affinity_mask and thread_pin are mutually exclusive')
        self.thread_pin = thread_pin
        self.thread_pin_arg = f' -threadPin {thread_pin}' if thread_pin else ''
        foreground = Params.get(self.module, 'foreground').strip().lower()
        if foreground not in ('0', '1', 'false', 'true'):
            raise ValueError('foreground must be 0/1 or false/true')
        self.foreground = foreground in ('1', 'true')
        trace = Params.get(self.module, 'concurrency_trace').strip()
        if trace not in ('0', '1'):
            raise ValueError('concurrency_trace must be 0 or 1')
        self.concurrency_trace = trace == '1'
        if self.concurrency_trace and (not self.foreground or Params.get('global', 'trace_filemode') != '1'):
            raise ValueError('concurrency_trace requires foreground=1 and global:trace_filemode=1')
        drive = Params.get(self.module, 'workspace_drive').strip()
        filesystem = Params.get(self.module, 'workspace_filesystem').strip().upper()
        if filesystem not in ('', 'REFS', 'NTFS'):
            raise ValueError('workspace_filesystem must be empty, ReFS or NTFS')
        if filesystem and not drive:
            raise ValueError('workspace_filesystem requires workspace_drive')

        paired = Params.get(self.module, 'paired_ac')
        if paired not in ('0', '1'):
            raise ValueError('paired_ac must be 0 or 1')
        self.paired_ac = paired == '1'
        pmu = Params.get(self.module, 'paired_pmu')
        if pmu not in ('0', '1') or (pmu == '1' and not (self.paired_ac and self.concurrency_trace)):
            raise ValueError('paired_pmu must be 0/1 and requires paired_ac=1 and concurrency_trace=1')
        self.paired_pmu = pmu == '1'
        ppm = 'ppm_core_parking_epp_sched'
        arm4a = Params.get(ppm, 'arm4a')
        if arm4a not in (None, '', '0', '1'):
            raise ValueError('arm4a must be 0 or 1')
        arms = {name: Params.get(self.module, name.lower() + '_q0')
                for name in ('BranchFetch', 'DataRefill', 'Stall4', 'BackendSplit')}
        enabled = [name for name, value in arms.items() if value == '1']
        if len(enabled) > 1 or any(value not in ('0', '1') for value in arms.values()):
            raise ValueError('Counter Q0 flags must be 0/1 and are mutually exclusive')
        self.counter_arm = enabled[0] if enabled else None
        order = Params.get(self.module, 'order_cross')
        if order not in ('0', '1'):
            raise ValueError('order_cross must be 0 or 1')
        self.order_cross = order == '1'
        j4 = Params.get(self.module, 'j4_q0')
        sequence = Params.get(self.module, 'j4_order')
        if (j4, sequence) not in (('0', '0'), ('1', '0'), ('0', '1')):
            raise ValueError('j4_q0 and j4_order must be mutually exclusive 0/1 flags')
        self.j4_order = sequence == '1'
        self.j4_arms = ('auto', 'j4') if j4 == '1' else ()
        if self.j4_order:
            self.j4_arms = ('auto', 'auto', 'j4', 'j4', 'auto')  # primer, AB, BA
        abc = Params.get(self.module, 'maven_abc_q0')
        score = Params.get(self.module, 'maven_abc_score')
        if (abc, score) not in (('0', '0'), ('1', '0'), ('0', '1')) or ('1' in (abc, score) and self.j4_arms):
            raise ValueError('Maven ABC qualification, scoring and J4 are mutually exclusive 0/1 flags')
        self.maven_abc = abc == '1'
        self.abc_score = score == '1'
        self.fixed_arms = 'ABC' if self.maven_abc else self.j4_arms
        if self.abc_score:
            self.fixed_arms = 'A' + 'ABCCABBCA' + 'ACBBACCBA'  # primer, then six balanced triples
        if self.fixed_arms and (self.platform.lower() != 'windows' or not self.paired_ac or self.loops != str(len(self.fixed_arms))
                                 or self.concurrency_trace or self.paired_pmu or self.order_cross or self.counter_arm
                                 or self.h1 != 'off' or self.core_freq_unlock or thread_pin or affinity_mask
                                 or arm4a != '1' or drive.rstrip(':').upper() != 'D' or Params.get(ppm, 'recover_22440') != '0'
                                 or Params.get('global', 'trace_filemode') != '0'):
            raise ValueError('J4 or Maven ABC requires its fixed unpinned D: Arm 4a paired sequence')
        if self.order_cross:
            self.order_host = Params.get('global', 'dut_name')
            if (self.platform.lower() != 'windows' or self.loops != '4' or self.counter_arm or self.h1 != 'off'
                    or self.core_freq_unlock or thread_pin or affinity_mask or arm4a != '1' or not self.paired_pmu
                    or drive.rstrip(':').upper() != 'D' or Params.get(ppm, 'recover_22440') != '0'
                    or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9-]{0,14}', self.order_host)):
                raise ValueError('Order crossover requires four unpinned D: Arm 4a Base diagnostics on the named DUT')
        self.stall_arg = ''
        if self.counter_arm in ('Stall4', 'BackendSplit'):
            host = Params.get('global', 'dut_name')
            if self.platform.lower() != 'windows' or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9-]{0,14}', host):
                raise ValueError(f'{self.counter_arm} requires a named Windows DUT')
            # D1 also checks the proposed D2 definitions without registering them.
            self.stall_arg = f' -stallHost {host} -stallProfile {self.counter_arm}'
        if self.counter_arm and (self.h1 != 'off' or arm4a != '1' or not self.paired_pmu or self.loops != '2'
                                 or drive.rstrip(':').upper() != 'D' or thread_pin or affinity_mask
                                 or Params.get(ppm, 'recover_22440') != '0'):
            raise ValueError('Counter Q0 requires two unpinned Arm 4a diagnostic rounds on D:, no H1 or repair')
        if self.h1 != 'off':
            if (arm4a != '1' or not self.paired_pmu or thread_pin or affinity_mask or
                    self.loops != ('1' if self.h1 == 'qualify' else '5') or
                    Params.get(ppm, 'recover_22440') != '0'):
                raise ValueError('H1 requires unpinned Arm 4a, final PMU, and one qualifying or five scoring rounds')
        if arm4a == '1':
            if not self.paired_ac or self.core_freq_unlock or affinity_mask:
                raise ValueError('Arm 4a requires paired_ac without core_freq_unlock or affinity_mask')
            if thread_pin and (self.concurrency_trace or thread_pin not in ('19:0x7FFFF', '19:0x783E0')):
                raise ValueError('Arm 4a thread_pin is limited to untraced CPU19 scoring arms 1A and 1B')
            if not self.order_cross and self.h1 == 'off' and self.concurrency_trace and (not self.paired_pmu or self.loops != '2'):
                raise ValueError('Arm 4a diagnostics require loops=2 and paired_pmu=1')
        if self.core_freq_unlock:
            if self.paired_ac or self.concurrency_trace or affinity_mask or thread_pin:
                raise ValueError('core_freq_unlock cannot be combined with paired_ac, concurrency_trace, affinity_mask or thread_pin')
            self.drive_arg = ''
            self.target = f"{self.dut_exec_path}\\{self.resources}"
            self._remote_make_dir(self.target, False)
            for name in ('core_freq_kernels.asm', 'core_freq_sweep.c', 'core_freq_ppm.wprp', 'core_freq_unlock.ps1'):
                self._upload(f"scenarios\\windows\\{self.module}\\{self.resources}\\{name}",
                             self.target, check_modified=False)
            return super().setUp()
        if self.paired_ac:
            if (Params.get('global', 'iterations') != '1' or Params.get('global', 'attempts') != '1'
                    or (not self.fixed_arms and not self.order_cross and self.h1 == 'off' and self.loops not in (('1', '2') if self.concurrency_trace else ('5',)))):
                raise ValueError('paired_ac requires one iteration and attempt: 5 scoring loops or 1-2 diagnostic loops')
            if not self.foreground or filesystem != 'REFS':
                raise ValueError('paired_ac requires foreground=1 and a verified ReFS workspace')
            tools = set(Params.get('global', 'tools').split())
            if tools - {'display', 'audio_volume', 'run_report', 'power_mode', ppm} or Params.getCalculated('trace_providers'):
                raise ValueError('paired_ac requires no plan-wide trace, power_light or auto_recharge; replace global:tools')
            if (not {'power_mode', ppm} <= tools or Params.get('power_mode', 'mode').lower() != 'best performance'
                    or [Params.get(ppm, key) for key in ('cp_min_cores', 'epp', 'sched_policy')] != ['100', '0', '2']):
                raise ValueError('paired_ac requires Best Performance and AC PPM 100/0/2')

        self.drive_arg = ''
        prep_suffix = self.prep_version
        receipt = None
        receipt_arg = ''
        if drive:
            if not re.fullmatch(r'[A-Za-z]:?', drive):
                raise ValueError('workspace_drive must be a local drive letter, e.g. E')
            drive = drive[:1].upper()
            identity = self._call(['pwsh', f'-NoProfile -Command "(Get-Volume -DriveLetter {drive} -ErrorAction Stop).Path"']).strip()
            match = re.fullmatch(r'\\\\\?\\Volume\{([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\}\\', identity, re.I)
            if not match:
                raise RuntimeError(f'Cannot identify PetClinic volume {drive}: {identity!r}')
            volume_id = match[1].lower()
            self.drive_arg = f' -workspaceDrive {drive} -expectedVolumeId {volume_id}'
            if filesystem:
                self.drive_arg += f' -expectedFileSystem {filesystem}'
            prep_suffix = f'{self.prep_version}-volume-{drive}-{volume_id}'
            receipt_name = f'{self.module}{prep_suffix}.ready'
            receipt = fr'{drive}:\hobl-petclinic-volume\{receipt_name}'
            receipt_arg = f' -prepReceipt {receipt_name}'

        self.target = f"{self.dut_exec_path}\\{self.resources}"

        # Test if already set up
        needs_prep = self.checkPrepStatus([self.module + prep_suffix]) or (
            receipt is not None and self.prep_status_enable and
            not self._check_remote_file_exists(receipt, in_exec_path=False)
        )
        if self.fixed_arms and (needs_prep or not self.prep_status_enable):
            raise RuntimeError('Fixed paired sequence requires cached prep and a verified ReFS receipt')
        if (self.stall_arg or self.order_cross) and (needs_prep or not self.prep_status_enable):
            raise RuntimeError(f'{self.counter_arm or "Order crossover"} requires the prepared ReFS checkout; no extra prep run')
        if needs_prep:
            logging.info("Preparing for first use.")

            # Copy over resources to DUT
            logging.info(f"Uploading test files to {self.target}")
            self._upload(f"scenarios\\windows\\{self.module}\\{self.resources}", self.dut_exec_path)

            # Excute prep script
            logging.info("Executing prep, this make take 10-15 minutes...")
            try:
                # Passing CrashController tests print an expected Java exception.
                self._call(["pwsh", f"{self.target}\\{self.module}_prep.ps1{self.drive_arg}{receipt_arg}"],
                           fail_on_exception=False, expected_exit_code="0", timeout=3600)
            finally:
                self._copy_data_from_remote(self.result_dir)
            if receipt is not None and not self._check_remote_file_exists(receipt, in_exec_path=False):
                raise RuntimeError(f'Missing PetClinic prep receipt: {receipt}')
            self.createPrepStatusControlFile(prep_suffix)
        elif self.foreground:
            # A cached prep can predate the foreground runner and its phase checks.
            files = ['spring_petclinic_run.ps1', 'spring_petclinic_foreground.ps1', 'PetClinicForeground.cs']
            if self.concurrency_trace or self.j4_arms:
                files.append('concurrency.jfc')
            if self.stall_arg or self.order_cross:
                files.append('StallCounters.ps1')
            if self.thread_pin:
                files.append('PetClinicPinAgent.java')
            for name in files:
                self._upload(f"scenarios\\windows\\{self.module}\\{self.resources}\\{name}",
                             self.target, check_modified=False)
        elif self.thread_pin:
            for name in ('spring_petclinic_run.ps1', 'PetClinicPinAgent.java'):
                self._upload(f"scenarios\\windows\\{self.module}\\{self.resources}\\{name}",
                             self.target, check_modified=False)

        if self.paired_ac:
            if self.h1 != 'off':
                inputs = ('prefix.tsv', 'prefix.sha') if self.state_replay else ()
                for name in ('H1Watch.java', 'H1Replay.java', 'H1Prefix.java', 's14.tsv', 'expected.sha') + inputs:
                    self._upload(fr'scenarios\common\petclinic_trace\h1\{name}', self.target, check_modified=False)
                self._upload(fr'scenarios\windows\{self.module}\{self.resources}\H1.ps1', self.target, check_modified=False)
            self._upload(r'scenarios\common\petclinic_trace\PetClinicEvidence.java', self.target, check_modified=False)
            if self.concurrency_trace:
                self._upload(r'providers\petclinic_arm64_concurrency.wprp', self.target, check_modified=False)
            if self.order_cross:
                for name in ('PetClinicOrder.java', 'petclinic_order.tsv'):
                    self._upload(fr'scenarios\common\petclinic_trace\{name}', self.target, check_modified=False)
            if self.counter_arm:
                self._upload(fr'providers\Cpi{self.counter_arm}.wprp', self.target, check_modified=False)
            if self.maven_abc or self.abc_score:
                self._upload(r'scenarios\common\petclinic_trace\MavenAbc.java', self.target, check_modified=False)
            if self.maven_abc:
                self._upload(r'scenarios\common\petclinic_trace\maven-abc.jfc', self.target, check_modified=False)
            if self.counter_arm or self.order_cross or self.fixed_arms:
                self._upload(fr'scenarios\windows\{self.module}\{self.resources}\spring_petclinic_volume.ps1',
                             self.target, check_modified=False)
            # The diagnostic runner owns one named WPR session, not HOBL's whole-plan collector.
            return super().setUp()

        if not self.concurrency_trace:
            return super().setUp()

        # Share HOBL's WPR session with the baseline power tools.
        previous = Params.getCalculated('trace_providers')
        Params.setCalculated('trace_providers', previous + ' petclinic_arm64_concurrency.wprp')
        try:
            super().setUp()
        finally:
            Params.setCalculated('trace_providers', previous)
        if not self.trace_started or 'petclinic_arm64_concurrency.wprp' not in self.trace_providers.split():
            raise RuntimeError('PetClinic concurrency trace did not start')


    def runTest(self):
        if self.core_freq_unlock:
            logging.info("Running ARM64 core frequency unlock matrix (6 arms + Kernel-Processor-Power ETW)")
            self._call(["pwsh", f'-NoProfile -File "{self.target}\\core_freq_unlock.ps1"'],
                       fail_on_exception=False, expected_exit_code="0", timeout=900)
            return
        start_time = datetime.now().astimezone().isoformat()
        if self.fixed_arms:
            if self.abc_score:
                mode, prefix, flag = 'MAVEN SCORE', 'M', '-mavenAbcScore'
            elif self.maven_abc:
                mode, prefix, flag = 'MAVEN ABC', 'L', '-mavenAbcQ0'
            else:
                mode = 'J4'
                prefix, flag = ('R', '-j4Order') if self.j4_order else ('Q', '-j4Q0')
            try:
                for loop, arm in enumerate(self.fixed_arms, 1):
                    if self.abc_score:
                        label = f'M{loop - 1:02d}'
                        logging.info('%s %s: %s (%s)', mode, label, arm, 'primer' if loop == 1 else 'untraced')
                    else:
                        label = f'{prefix}{loop}'
                        logging.info('%s qualification %s: %s (JFR only, not scored)', mode, label, arm)
                    cmd = (f'-NoProfile -File "{self.target}\\{self.module}_foreground.ps1" -loop {loop} '
                           f'-pairedAC 1 {flag} 1 -startTime {start_time}{self.drive_arg}')
                    out = self._call(['pwsh', cmd], fail_on_exception=False, timeout=1800)
                    required = {f'FOREGROUND VALID loop={loop}', f'{mode} VERIFIED {label} {arm}'}
                    if not isinstance(out, str) or not required <= set(out.splitlines()):
                        raise RuntimeError(f'{mode} missing receipt: {label} {arm}')
                return
            except Exception:
                try:
                    self._copy_data_from_remote(self.result_dir)
                except Exception:
                    logging.exception('%s partial results copy failed', mode)
                raise
        if self.counter_arm or self.order_cross:
            try:
                arms = ('Base',) * 4 if self.order_cross else ('Base', self.counter_arm)
                for loop, arm in enumerate(arms, 1):
                    extra = self.stall_arg
                    if self.order_cross:
                        order = 'ABBA'[loop - 1]
                        extra = f' -orderArm {order} -orderHost {self.order_host}'
                        logging.info('Order crossover D%d: %s', loop, order)
                    else:
                        logging.info('%s Q0 diagnostic D%d: %s', self.counter_arm, loop, arm)
                    cmd = (f'-NoProfile -File "{self.target}\\{self.module}_foreground.ps1" -loop {loop} '
                           f'-pairedAC 1 -concurrencyTrace 1 -pairedPmu 1 -counterArm {arm}{extra} '
                           f'-startTime {start_time}{self.drive_arg}')
                    out = self._call(['pwsh', cmd], fail_on_exception=False, timeout=1800)
                    if (not isinstance(out, str) or f'FOREGROUND VALID loop={loop}' not in out.splitlines()
                            or f'COUNTERS COMPLETE D{loop} {arm}' not in out.splitlines()):
                        raise RuntimeError(f'{self.counter_arm or "Order crossover"} Q0 missing receipt: D{loop} {arm}')
                    if self.order_cross and f'ORDER VERIFIED D{loop} {order}' not in out.splitlines():
                        raise RuntimeError(f'Order crossover missing receipt: D{loop} {order}')
                return
            except Exception:
                try:
                    self._copy_data_from_remote(self.result_dir)
                except Exception:
                    logging.exception('%s partial results copy failed', self.counter_arm)
                raise
        if self.h1 != 'off':
            try:
                state_flag = ' -StateReplay' if self.state_replay else ''
                self._call(['pwsh', f'-NoProfile -File "{self.target}\\H1.ps1" -Stage compile{self.drive_arg}{state_flag}'])
                steps = ['anchor', 'qualify'] if self.h1 == 'qualify' else ['score']
                for loop, step in enumerate(steps, 1):
                    cmd = (f'-NoProfile -File "{self.target}\\{self.module}_foreground.ps1" -loop {loop} '
                           f'-h1 {step} -startTime {start_time}{self.drive_arg}')
                    if step == 'anchor':
                        cmd += ' -pairedAC 1 -concurrencyTrace 1 -pairedPmu 1'
                    out = self._call(['pwsh', cmd], fail_on_exception=False, timeout=2400)
                    if not isinstance(out, str) or f'FOREGROUND VALID loop={loop}' not in out.splitlines():
                        raise RuntimeError(f'H1 missing foreground receipt: {step}')
                    if step != 'anchor' and f'H1 COMPLETE {step}' not in out:
                        raise RuntimeError(f'H1 missing completion: {step}')
                return
            except Exception:
                try:
                    self._copy_data_from_remote(self.result_dir)
                except Exception:
                    logging.exception('H1 partial results copy failed')
                raise
        for loop in range(1, int(self.loops) + 1):
            logging.info(f"Running loop {loop}")
            cmd = f"{self.target}\\{self.module}_run.ps1"
            if self.foreground:
                cmd = f'-NoProfile -File "{self.target}\\{self.module}_foreground.ps1" -loop {loop}'
                if self.paired_ac:
                    cmd += ' -pairedAC 1'
                if self.concurrency_trace and (not self.paired_ac or loop == int(self.loops)):
                    cmd += ' -concurrencyTrace 1'
                    if self.paired_pmu:
                        cmd += ' -pairedPmu 1'
            output = self._call(["pwsh", f"{cmd} -startTime {start_time}{self.drive_arg}{self.affinity_arg}{self.thread_pin_arg}"], fail_on_exception=False)
            if self.foreground and (not isinstance(output, str) or
                                    f'FOREGROUND VALID loop={loop}' not in output.splitlines()):
                raise RuntimeError(f'Missing foreground confirmation for loop {loop}')


    def tearDown(self):
        logging.info("Performing teardown.")
        # Call base class tearDown() to stop measurment, copy back data from DUT, and call tool callbacks
        core.app_scenario.Scenario.tearDown(self)


    def kill(self):
        try:
            logging.debug("Killing powershell shell")
            self._kill("pwsh.exe")
        except:
            pass

