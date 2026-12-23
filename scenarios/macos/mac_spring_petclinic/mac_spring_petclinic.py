# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

##
# Fast API building Workload
##

import logging
import os
import core.app_scenario
from core.parameters import Params
import time

class MacSpringPetClinic(core.app_scenario.Scenario):

    module = __module__.split('.')[-1]
    prep_version = "10"
    resources = module + "_resources"


    # Set default parameters
    Params.setDefault(module, 'loops', '5')
    Params.setDefault(module, 'verify_cases', '0')


    def setUp(self):
        # Get parameters
        self.platform = Params.get('global', 'platform')
        self.loops = Params.get(self.module, 'loops')
        self.verify_cases = Params.get(self.module, 'verify_cases') == '1'

        self.target = f"{self.dut_exec_path}/{self.resources}"

        # Test if already set up
        if self.checkPrepStatus([self.module + self.prep_version]):
            logging.info("Preparing for first use.")

            # Copy over resources to DUT
            logging.info(f"Uploading test files to {self.target}")
            self._upload(f"scenarios\\MacOS\\{self.module}\\{self.resources}", self.dut_exec_path)

            # Excute prep script
            logging.info("Executing prep, this make take 10-15 minutes...")
            try:
                self._call(["zsh", f"{self.target}/{self.module}_prep.sh"], fail_on_exception=False)
            finally:
                self._copy_data_from_remote(self.result_dir)
            self.createPrepStatusControlFile(self.prep_version)

        if self.verify_cases:
            # Refresh individual scripts, not the directory containing the prepared JDK.
            run = os.path.join('scenarios', 'macos', self.module, self.resources, f'{self.module}_run.sh')
            for path in (run, r'scenarios\common\PetClinicCases.java'):
                self._upload(path, self.target, check_modified=False)

        # Call base class setUp() to dump config, call tool callbacks, and start measurment
        core.app_scenario.Scenario.setUp(self)


    def runTest(self):
        for i in range(int(self.loops)):
            logging.info(f"Running loop {i + 1}")
            cmd = f'{self.target}/{self.module}_run.sh'
            if self.verify_cases:
                cmd += f' S{i + 1}'
            output = self._call(['zsh', cmd], fail_on_exception=False)
            if self.verify_cases and (not isinstance(output, str) or f'CASES VALID S{i + 1}' not in output.splitlines()):
                raise RuntimeError(f'Missing test evidence for loop {i + 1}')


    def tearDown(self):
        logging.info("Performing teardown.")
        # Call base class tearDown() to stop measurment, copy back data from DUT, and call tool callbacks
        core.app_scenario.Scenario.tearDown(self)


    def kill(self):
        return
        try:
            logging.debug("Killing command shell")
            # self._kill("zsh")
        except:
            pass

