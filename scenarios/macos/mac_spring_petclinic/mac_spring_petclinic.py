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
    default_jvm_prep_version = "11-default-jvm"
    resources = module + "_resources"


    # Set default parameters
    Params.setDefault(module, 'loops', '5')
    Params.setDefault(module, 'java_tool_options', '')
    Params.setDefault(module, 'default_jvm', '0', desc='Matched ARM64 baseline with Microsoft JDK 25+36 and default JIT/GC')


    def setUp(self):
        # Get parameters
        self.platform = Params.get('global', 'platform')
        self.loops = Params.get(self.module, 'loops')
        self.java_tool_options = str(Params.get(self.module, 'java_tool_options') or '').strip()
        mode = str(Params.get(self.module, 'default_jvm') or '').strip().lower()
        if mode not in ('', '0', '1', 'false', 'true'):
            raise ValueError('default_jvm must be 0 or 1')
        self.default_jvm = mode in ('1', 'true')
        if self.default_jvm and self.java_tool_options:
            raise ValueError('default_jvm requires empty java_tool_options')
        if self.default_jvm and int(self.loops) < 1:
            raise ValueError('default_jvm requires at least one loop')
        if self.java_tool_options:
            if not re.fullmatch(r'[A-Za-z0-9_\-=+:.,/\s]+', self.java_tool_options):
                raise ValueError(f"java_tool_options contains unsupported characters: '{self.java_tool_options}'")
            logging.info("java_tool_options: will set JAVA_TOOL_OPTIONS=%s", self.java_tool_options)

        prep_suffix = self.default_jvm_prep_version if self.default_jvm else self.prep_version
        self.target = f"{self.dut_exec_path}/{self.resources}"
        if self.default_jvm:
            # Upload files, never replace the directory containing the pinned JDK and Maven cache.
            self.target = f"{self.dut_exec_path}/{self.module}_default_jvm"
            self._remote_make_dir(self.target)
            for script in ('default_jvm', 'run'):
                source = os.path.join("scenarios", "macos", self.module, self.resources, f"{self.module}_{script}.sh")
                self._upload(source, self.target, check_modified=False)
            self._upload(r"utilities\open_source\PetClinicBaseline.java", self.target, check_modified=False)

        # Test if already set up
        if self.checkPrepStatus([self.module + prep_suffix]):
            logging.info("Preparing for first use.")

            if self.default_jvm:
                prep = os.path.join("scenarios", "macos", self.module, self.resources, f"{self.module}_prep.sh")
                self._upload(prep, self.target, check_modified=False)
                prep_cmd = f"-f {self.target}/{self.module}_prep.sh --default-jvm"
            else:
                # Create SUDO_ASKPASS helper script to automate sudo password entry
                self._call(["zsh", f"-c \"echo '#!/bin/sh\necho {self.password}' > {self.dut_exec_path}/get_password.sh\""])
                self._call(["zsh", f"-c \"chmod 700 {self.dut_exec_path}/get_password.sh\""])
                logging.info(f"Uploading test files to {self.target}")
                self._upload(f"scenarios\\MacOS\\{self.module}\\{self.resources}", self.dut_exec_path)
                prep_cmd = f"{self.target}/{self.module}_prep.sh"

            # Excute prep script
            logging.info("Executing prep, this make take 10-15 minutes...")
            try:
                self._call(["zsh", prep_cmd], fail_on_exception=False)
            finally:
                self._copy_data_from_remote(self.result_dir)
            self.createPrepStatusControlFile(prep_suffix)

        # Call base class setUp() to dump config, call tool callbacks, and start measurment
        core.app_scenario.Scenario.setUp(self)


    def runTest(self):
        if self.default_jvm and self.trace_providers:
            raise ValueError('Disable trace collection for default_jvm scoring')
        for i in range(int(self.loops)):
            logging.info(f"Running loop {i + 1}")
            if self.default_jvm:
                self._call(["zsh", f"-f {self.target}/{self.module}_run.sh --default-jvm {i + 1}"],
                           fail_on_exception=False)
                evidence = f'{self.dut_data_path}/default-jvm-{i + 1}/phase-times.tsv'
                if not self._check_remote_file_exists(evidence, in_exec_path=False):
                    raise RuntimeError(f'Missing verified baseline timings: {evidence}')
            elif self.java_tool_options:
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

