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
    prep_version = "10-optimized"
    resources = module + "_resources"


    # Set default parameters
    Params.setDefault(module, 'loops', '5')


    def setUp(self):
        # Get parameters
        self.platform = Params.get('global', 'platform')
        self.loops = Params.get(self.module, 'loops')

        experiment_root = f"{self.dut_exec_path}/petclinic-optimized-scripts"
        self.target = f"{experiment_root}/{self.resources}"

        # Test if already set up
        if (self.checkPrepStatus([self.module + self.prep_version])
                or not self._check_remote_file_exists(f"{self.target}/jdk.json", in_exec_path=False)):
            logging.info("Preparing for first use.")

            # Copy over resources to DUT
            logging.info(f"Uploading test files to {self.target}")
            self._remote_make_dir(experiment_root)
            self._upload(f"scenarios\\macos\\{self.module}\\{self.resources}", experiment_root)
            self._upload("scenarios\\common\\petclinic_baseline\\jdk.json", self.target, check_modified=False)

            # Excute prep script
            logging.info("Executing prep, this make take 10-15 minutes...")
            try:
                self._call(["zsh", f'"{self.target}/{self.module}_prep.sh"'], timeout=3600)
            finally:
                self._copy_data_from_remote(self.result_dir)
            self.createPrepStatusControlFile(self.prep_version)

        # Call base class setUp() to dump config, call tool callbacks, and start measurment
        core.app_scenario.Scenario.setUp(self)


    def runTest(self):
        for i in range(int(self.loops)):
            logging.info(f"Running loop {i + 1}")
            self._call(["zsh", f'"{self.target}/{self.module}_run.sh"'])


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

