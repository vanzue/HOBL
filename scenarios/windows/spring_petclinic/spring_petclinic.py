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
    Params.setDefault(module, 'paired_trace', '0')
    Params.setDefault(module, 'hibernate_probe', '0')
    Params.setDefault(module, 'hibernate_pmu', '0')
    Params.setDefault(module, 'workspace_drive', '')


    def setUp(self):
        # Get parameters
        self.platform = Params.get('global', 'platform')
        self.loops = Params.get(self.module, 'loops')

        self.target = f"{self.dut_exec_path}\\{self.resources}"
        self.paired = Params.get(self.module, 'paired_trace') == '1'
        focus = Params.get(self.module, 'hibernate_probe')
        pmu = Params.get(self.module, 'hibernate_pmu')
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
            self._upload(os.path.join('scenarios', 'windows', self.module, self.resources,
                                      'spring_petclinic_full.ps1'), self.dut_exec_path, check_modified=False)
            self._upload(os.path.join('scenarios', 'common', 'petclinic_trace', 'phaseclock'), self.dut_exec_path)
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
        start_time = datetime.now().astimezone().isoformat()
        for i in range(int(self.loops)):
            logging.info(f"Running loop {i + 1}")
            if self.paired:
                self._call(['pwsh', f'"{self.paired_runner}" {self.paired_args} -Mode Run'],
                           fail_on_exception=False, timeout=3600)
                continue
            args = f"{self.target}\\{self.module}_run.ps1 -startTime {start_time}"
            self._call(["pwsh", args], fail_on_exception=False, timeout=3600)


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

