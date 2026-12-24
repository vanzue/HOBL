# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

##
# Fast API building Workload
##

import logging
import os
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
    Params.setDefault(module, 'verify_cases', '0')
    Params.setDefault(module, 'paired_change', 'off', desc='Lab only: off, wrapper, realpath, combined or rebuilt; loops per arm.')
    Params.setDefault(module, 'workload_drive', '', desc='Use devdrive to stage the pinned workload on a trusted ReFS volume.')
    Params.setDefault(module, 'foreground', '0', desc='Verify a visible foreground console for each Maven run.')


    def setUp(self):
        # Get parameters
        self.platform = Params.get('global', 'platform')
        self.loops = Params.get(self.module, 'loops')
        foreground = Params.get(self.module, 'foreground').strip().lower()
        if foreground not in ('0', '1', 'false', 'true'):
            raise ValueError('spring_petclinic:foreground must be 0/1 or false/true')
        self.foreground = foreground in ('1', 'true')
        self.verify_cases = Params.get(self.module, 'verify_cases') == '1'

        self.target = f"{self.dut_exec_path}\\{self.resources}"

        source = os.path.join('scenarios', 'windows', self.module, self.resources)
        selection = Params.get(self.module, 'workload_drive').strip().lower()
        self.drive_arg = ''
        self.paired_change = Params.get(self.module, 'paired_change').strip().lower()
        if self.paired_change not in ('off', 'wrapper', 'realpath', 'combined', 'rebuilt'):
            raise ValueError('Choose one supported paired_change')
        count = 7 if self.paired_change in ('combined', 'rebuilt') else 5
        if self.paired_change != 'off' and not (self.foreground and self.verify_cases and
                                                 selection == 'devdrive' and int(self.loops) == count):
            raise ValueError(f'Paired runs require foreground, verify_cases, devdrive and {count} runs per arm')
        if selection:
            if selection != 'devdrive':
                raise ValueError('This experiment accepts only workload_drive=devdrive')
            # #245 layout, with #267's pinned JDK and source. Never use the default prep marker for this arm.
            self._remote_make_dir(self.target)
            files = ['spring_petclinic_workload.ps1', 'spring_petclinic_run.ps1']
            if self.foreground:
                files += ['spring_petclinic_foreground.ps1', 'PetClinicForeground.cs']
            if self.paired_change != 'off':
                files.append('PetClinicPair.ps1')
                if self.paired_change in ('wrapper', 'combined', 'rebuilt'):
                    files.append('PetClinicCacheHit.cmd')
                if self.paired_change in ('realpath', 'combined', 'rebuilt'):
                    files.append('CheckRealPath.java')
                if self.paired_change == 'rebuilt':
                    files += ['PetClinicImages.ps1', 'cds25-images.json']
            for name in files:
                self._upload(os.path.join(source, name), self.target, check_modified=False)
            helper = f'{self.target}\\spring_petclinic_workload.ps1'
            result = self._call(['pwsh', f'-NoProfile -NonInteractive -File "{helper}" -DiscoverDevDrive'])
            drive = result.strip() if isinstance(result, str) else ''
            if not re.fullmatch(r'[A-Z]:', drive):
                raise RuntimeError('Expected exactly one trusted ReFS Dev Drive')
            self.drive_arg = f' -WorkloadDrive {drive}'
            logging.info('PetClinic selected Windows Dev Drive %s', drive)
            suffix = f'{self.prep_version}_drive_{drive[0]}_verified'
            if self.checkPrepStatus([self.module + suffix]) or not self._check_remote_file_exists(
                    fr'{drive}\hobl_workloads\spring_petclinic\jdk\bin\java.exe', in_exec_path=False):
                stage = 'spring_petclinic_stage.ps1'
                self._upload(os.path.join(source, stage), self.target, check_modified=False)
                try:
                    output = self._call(['pwsh', f'-NoProfile -File "{self.target}\\{stage}"{self.drive_arg}'],
                                        fail_on_exception=False, timeout=3600)
                    if not isinstance(output, str) or f'STAGED {drive}' not in output.splitlines():
                        raise RuntimeError('Missing Dev Drive staging confirmation')
                finally:
                    self._copy_data_from_remote(self.result_dir)
                self.createPrepStatusControlFile(suffix)
        elif self.checkPrepStatus([self.module + self.prep_version]):
            logging.info("Preparing for first use.")

            # Copy over resources to DUT
            logging.info(f"Uploading test files to {self.target}")
            self._upload(f"scenarios\\windows\\{self.module}\\{self.resources}", self.dut_exec_path)

            # Excute prep script
            logging.info("Executing prep, this make take 10-15 minutes...")
            try:
                self._call(["pwsh", f"{self.target}\\{self.module}_prep.ps1"], fail_on_exception=False, timeout=3600)
            finally:
                self._copy_data_from_remote(self.result_dir)
            self.createPrepStatusControlFile(self.prep_version)
        elif self.foreground or self.verify_cases:
            # A cached prep may predate the monitor. Do not reinstall the JDK or Maven cache.
            names = ['spring_petclinic_run.ps1']
            if self.foreground:
                names.extend(['spring_petclinic_foreground.ps1', 'PetClinicForeground.cs'])
            for name in names:
                self._upload(os.path.join(source, name), self.target, check_modified=False)
        if self.verify_cases:
            self._upload(r'scenarios\common\PetClinicCases.java', self.target, check_modified=False)
        if self.paired_change == 'rebuilt':
            # Private artifacts live outside the Git deployment. Stage only this trial's archives.
            checkout = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
            bundle = os.path.join(os.path.dirname(checkout), 'petclinic-jdks', 'cds25-82a97be0-1224')
            for arm in 'AB':
                archive = os.path.join(bundle, f'cds25-{arm}.zip')
                if not os.path.isfile(archive):
                    raise RuntimeError(f'Missing lab archive {arm}')
                self._upload(archive, self.target, check_modified=False)
            result = self._call(['pwsh', f'-NoProfile -File "{self.target}\\PetClinicImages.ps1" -Stage{self.drive_arg}'],
                                timeout=1200)
            if not isinstance(result, str) or 'CDS IMAGES READY' not in result.splitlines():
                raise RuntimeError('Missing JDK image verification')

        # Call base class setUp() to dump config, call tool callbacks, and start measurment
        core.app_scenario.Scenario.setUp(self)


    def runTest(self):
        start_time = datetime.now().astimezone().isoformat()
        # One warm-up per arm, then four balanced pairs: AB, BA, AB, BA.
        paired = self.paired_change != 'off'
        width = 2
        arms = 'AB' + 'ABBA' * 2 if paired else '-' * int(self.loops)
        if self.paired_change in ('combined', 'rebuilt'):
            # Warm up each arm once, then balance positions and order across all six permutations.
            width = 3
            arms = 'ABC' + ''.join(('ABC', 'BCA', 'CAB', 'CBA', 'ACB', 'BAC'))
            if self.paired_change == 'rebuilt':
                arms = arms.translate(str.maketrans('ABC', 'RAB'))
        for loop, arm in enumerate(arms, 1):
            logging.info(f"Running loop {loop}")
            cmd = f"{self.target}\\{self.module}_run.ps1"
            if self.foreground:
                cmd = f'-NoProfile -File "{self.target}\\{self.module}_foreground.ps1" -loop {loop}'
            if self.verify_cases:
                cmd += f' -evidenceLoop {loop}'
            if paired:
                pair = (loop - 1) // width
                logging.info('PetClinic %s pair=%d arm=%s', self.paired_change, pair, arm)
                cmd += f' -experiment {self.paired_change} -arm {arm}'
            output = self._call(['pwsh', f'{cmd} -startTime {start_time}{self.drive_arg}'], fail_on_exception=False)
            if paired and (not isinstance(output, str) or
                           f'PAIR VALID {self.paired_change} {loop} {arm}' not in output.splitlines()):
                raise RuntimeError(f'Missing verified arm for loop {loop}')
            if self.verify_cases and (not isinstance(output, str) or f'CASES VALID S{loop}' not in output.splitlines()):
                raise RuntimeError(f'Missing test evidence for loop {loop}')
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

