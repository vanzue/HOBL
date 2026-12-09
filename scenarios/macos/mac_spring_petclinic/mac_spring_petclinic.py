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
import time

class MacSpringPetClinic(core.app_scenario.Scenario):

    module = __module__.split('.')[-1]
    prep_version = "10"
    resources = module + "_resources"


    # Set default parameters
    Params.setDefault(module, 'loops', '5')
    Params.setDefault(module, 'java_tool_options', '')


    def setUp(self):
        # Get parameters
        self.platform = Params.get('global', 'platform')
        self.loops = Params.get(self.module, 'loops')
        self.java_tool_options = str(Params.get(self.module, 'java_tool_options') or '').strip()
        if self.java_tool_options:
            if not re.fullmatch(r'[A-Za-z0-9_\-=+:.,/\s]+', self.java_tool_options):
                raise ValueError(f"java_tool_options contains unsupported characters: '{self.java_tool_options}'")
            logging.info("java_tool_options: will set JAVA_TOOL_OPTIONS=%s", self.java_tool_options)

        self.target = f"{self.dut_exec_path}/{self.resources}"

        # Test if already set up
        if self.checkPrepStatus([self.module + self.prep_version]):
            logging.info("Preparing for first use.")

            # Create SUDO_ASKPASS helper script to automate sudo password entry
            self._call(["zsh", f"-c \"echo '#!/bin/sh\necho {self.password}' > {self.dut_exec_path}/get_password.sh\""])
            self._call(["zsh", f"-c \"chmod 700 {self.dut_exec_path}/get_password.sh\""])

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

        # Call base class setUp() to dump config, call tool callbacks, and start measurment
        core.app_scenario.Scenario.setUp(self)


    def runTest(self):
        for i in range(int(self.loops)):
            logging.info(f"Running loop {i + 1}")
            if self.java_tool_options:
                self._call(
                    ["zsh", f"-c \"export JAVA_TOOL_OPTIONS='{self.java_tool_options}'; zsh {self.target}/{self.module}_run.sh\""],
                    fail_on_exception=False,
                )
            else:
                self._call(["zsh", f"{self.target}/{self.module}_run.sh"], fail_on_exception=False)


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

