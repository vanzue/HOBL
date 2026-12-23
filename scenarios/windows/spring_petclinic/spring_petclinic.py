# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

##
# Fast API building Workload
##

import logging
import os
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

        # Test if already set up
        if self.checkPrepStatus([self.module + self.prep_version]):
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
            source = os.path.join('scenarios', 'windows', self.module, self.resources)
            names = ['spring_petclinic_run.ps1']
            if self.foreground:
                names.extend(['spring_petclinic_foreground.ps1', 'PetClinicForeground.cs'])
            for name in names:
                self._upload(os.path.join(source, name), self.target, check_modified=False)
        if self.verify_cases:
            self._upload(r'scenarios\common\PetClinicCases.java', self.target, check_modified=False)

        # Call base class setUp() to dump config, call tool callbacks, and start measurment
        core.app_scenario.Scenario.setUp(self)


    def runTest(self):
        start_time = datetime.now().astimezone().isoformat()
        for loop in range(1, int(self.loops) + 1):
            logging.info(f"Running loop {loop}")
            cmd = f"{self.target}\\{self.module}_run.ps1"
            if self.foreground:
                cmd = f'-NoProfile -File "{self.target}\\{self.module}_foreground.ps1" -loop {loop}'
            if self.verify_cases:
                cmd += f' -evidenceLoop {loop}'
            output = self._call(['pwsh', f'{cmd} -startTime {start_time}'], fail_on_exception=False)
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

