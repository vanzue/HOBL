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
    prep_version = "11-optimized"
    resources = module + "_resources"


    # Set default parameters
    Params.setDefault(module, 'loops', '5')
    Params.setDefault(module, 'wrapper_shell', 'pwsh')
    Params.setDefault(module, 'workspace_drive', '')
    Params.setDefault(module, 'workspace_filesystem', 'ReFS')


    def setUp(self):
        # Get parameters
        self.platform = Params.get('global', 'platform')
        self.loops = Params.get(self.module, 'loops')
        self.wrapper_shell = Params.get(self.module, 'wrapper_shell')
        if self.wrapper_shell not in ('powershell', 'pwsh'):
            raise ValueError('wrapper_shell must be powershell or pwsh')
        drive = Params.get(self.module, 'workspace_drive')
        if drive and not re.fullmatch(r'[A-Za-z]:?', drive):
            raise ValueError('workspace_drive must be a local drive letter, e.g. E')
        filesystem = Params.get(self.module, 'workspace_filesystem')
        if filesystem not in ('ReFS', 'NTFS'):
            raise ValueError('workspace_filesystem must be ReFS or NTFS')
        drive = drive[:1].upper()
        self.options = f' -wrapperShell {self.wrapper_shell} -expectedFilesystem {filesystem}'
        if drive:
            self.options += f' -workspaceDrive {drive}'
        prep_suffix = f'{self.prep_version}-{drive or "script"}-{filesystem}'

        experiment_root = os.path.join(self.dut_exec_path, "petclinic-optimized-scripts")
        self.target = os.path.join(experiment_root, self.resources)

        # Test if already set up
        if (self.checkPrepStatus([self.module + prep_suffix])
                or not self._check_remote_file_exists(os.path.join(self.target, "jdk.json"), in_exec_path=False)):
            logging.info("Preparing for first use.")

            # Copy over resources to DUT
            logging.info(f"Uploading test files to {self.target}")
            self._remote_make_dir(experiment_root)
            self._upload(f"scenarios\\windows\\{self.module}\\{self.resources}", experiment_root)
            self._upload("scenarios\\common\\petclinic_baseline\\jdk.json", self.target, check_modified=False)

            # Excute prep script
            logging.info("Executing prep, this make take 10-15 minutes...")
            try:
                self._call(["pwsh", f'"{self.target}\\{self.module}_prep.ps1"{self.options}'], timeout=3600)
            finally:
                self._copy_data_from_remote(self.result_dir)
            self.createPrepStatusControlFile(prep_suffix)

        # Call base class setUp() to dump config, call tool callbacks, and start measurment
        core.app_scenario.Scenario.setUp(self)


    def runTest(self):
        start_time = datetime.now().astimezone().isoformat()
        for i in range(int(self.loops)):
            logging.info(f"Running loop {i + 1}")
            self._call(["pwsh", f'"{self.target}\\{self.module}_run.ps1" -startTime {start_time}{self.options}'])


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

