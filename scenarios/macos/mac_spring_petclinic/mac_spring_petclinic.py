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
    Params.setDefault(module, 'paired_trace', '0')
    Params.setDefault(module, 'jfr_only', '0')
    Params.setDefault(module, 'xcode_prepare_only', '0')
    Params.setDefault(module, 'pmu_smoke', '0')
    Params.setDefault(module, 'hibernate_probe', '0')
    Params.setDefault(module, 'hibernate_pmu', '0')
    Params.setDefault(module, 'parent_pmu', '0')
    Params.setDefault(module, 'hibernate_attribution', '0')
    Params.setDefault(module, 'lookup_control', '0')


    def setUp(self):
        # Get parameters
        self.platform = Params.get('global', 'platform')
        self.loops = Params.get(self.module, 'loops')

        self.target = f"{self.dut_exec_path}/{self.resources}"
        self.paired = Params.get(self.module, 'paired_trace') == '1'
        parent = Params.get(self.module, 'parent_pmu')
        self.parent_pmu = parent == '1'
        if parent not in ('0', '1') or (self.parent_pmu and (
                not self.paired or self.loops != '1' or Params.get('global', 'iterations') != '1'
                or any(Params.get(self.module, k) != '1' for k in ('hibernate_probe', 'hibernate_pmu'))
                or any(Params.get(self.module, k) != '0' for k in ('lookup_control', 'hibernate_attribution')))):
            raise ValueError('parent_pmu requires one paired Hibernate PMU run without lookup or attribution')
        lookup = Params.get(self.module, 'lookup_control')
        if lookup not in ('0', '1'):
            raise ValueError('lookup_control must be 0 or 1')
        self.lookup = lookup == '1'
        if self.lookup:
            if (self.loops != '1' or Params.get('global', 'iterations') != '1' or self.training_mode == '1'
                    or self.collection_enabled == '0' or any(Params.get(self.module,k) != '0' for k in
                    ('paired_trace','jfr_only','xcode_prepare_only','pmu_smoke','hibernate_probe','hibernate_pmu','hibernate_attribution'))):
                raise ValueError('lookup_control requires one standalone iteration with collection')
            source = os.path.join('scenarios','macos',self.module,self.resources)
            for file in ('lookup_stage.py','petclinic_instruments.py','petclinic_pmu.py','petclinic_full_local.py'):
                self._upload(os.path.join(source,file),self.dut_exec_path,check_modified=False)
            common = os.path.join('scenarios', 'common', 'petclinic_trace')
            inputs = self.dut_exec_path + '/petclinic_lookup_inputs'
            self._remote_make_dir(inputs)
            for name in ('Lookup.java', 'lookup.c', 'reference.inc', 'reference.S', 'jars.tsv'):
                self._upload(os.path.join(common, 'lookup', name), inputs, check_modified=False)
            self._upload(os.path.join(common, 'paired-jdk.json'), self.dut_exec_path, check_modified=False)
            self.lookup_cmd = f'"{self.dut_exec_path}/lookup_stage.py"'
            self._call(['/usr/bin/python3',self.lookup_cmd+' prepare'],fail_on_exception=False,timeout=900)
            super().setUp()
            return
        jfr = Params.get(self.module, 'jfr_only')
        self.jfr_only = jfr == '1'
        if jfr not in ('0', '1') or (self.jfr_only and self.paired):
            raise ValueError('jfr_only must be 0 or 1 and cannot be combined with paired_trace')
        focus = Params.get(self.module, 'hibernate_probe')
        if focus not in ('0', '1') or (focus == '1' and not (self.paired or self.jfr_only)):
            raise ValueError('hibernate_probe must be 0 or 1 and requires paired_trace or jfr_only when enabled')
        self.focus_arg = ' --hibernate' if focus == '1' else ''
        pmu = Params.get(self.module, 'hibernate_pmu')
        if pmu not in ('0', '1') or (pmu == '1' and not self.paired):
            raise ValueError('hibernate_pmu requires paired_trace=1')
        self.pmu_arg = ' --pmu' if pmu == '1' else ''
        attrib = Params.get(self.module, 'hibernate_attribution')
        self.attribution = attrib == '1'
        if attrib not in ('0', '1') or (self.attribution and
                (focus != '1' or pmu != '1' or self.loops != '1' or Params.get('global', 'iterations') != '1')):
            raise ValueError('hibernate_attribution requires one paired Hibernate PMU iteration')
        if self.attribution:
            self.focus_arg += ' --attribution'
        prepare = Params.get(self.module, 'xcode_prepare_only')
        self.xcode_prepare_only = prepare == '1'
        if prepare not in ('0', '1') or (self.xcode_prepare_only and (self.paired or self.jfr_only)):
            raise ValueError('xcode_prepare_only is a standalone preparation mode')
        smoke = Params.get(self.module, 'pmu_smoke')
        self.pmu_smoke = smoke == '1'
        if smoke not in ('0', '1') or (self.pmu_smoke and (self.xcode_prepare_only or self.paired or self.jfr_only)):
            raise ValueError('pmu_smoke is a standalone diagnostic mode')
        if self.xcode_prepare_only or self.pmu_smoke:
            recorder = 'petclinic_instruments.py'
            self._upload(os.path.join('scenarios', 'macos', self.module, self.resources, recorder),
                         self.dut_exec_path, check_modified=False)
            self.recorder = f'{self.dut_exec_path}/{recorder}'
            if self.pmu_smoke:
                self._upload(os.path.join('scenarios', 'common', 'petclinic_trace', 'paired-jdk.json'),
                             self.dut_exec_path, check_modified=False)
            if self.xcode_prepare_only:
                self._call(['/usr/bin/python3', f'"{self.recorder}" prepare-only'],
                           fail_on_exception=False, timeout=7200)
            super().setUp()
            return
        if self.paired or self.jfr_only:
            if self.training_mode == '1' or self.collection_enabled == '0':
                raise ValueError('JFR diagnostics require collection outside training')
            source = os.path.join('scenarios', 'macos', self.module, self.resources)
            self._upload(os.path.join(source, 'petclinic_full_local.py'), self.dut_exec_path, check_modified=False)
            self._upload(os.path.join('scenarios', 'common', 'petclinic_trace', 'paired-jdk.json'),
                         self.dut_exec_path, check_modified=False)
            self._upload(os.path.join('scenarios', 'common', 'petclinic_trace', 'phaseclock'), self.dut_exec_path)
            self.runner = f'{self.dut_exec_path}/petclinic_full_local.py'
            if self.paired:
                if pmu == '1':
                    self._upload(os.path.join(source, 'petclinic_pmu.py'), self.dut_exec_path, check_modified=False)
                self._upload(os.path.join(source, 'petclinic_instruments.py'), self.dut_exec_path, check_modified=False)
                self.recorder = f'{self.dut_exec_path}/petclinic_instruments.py'
                self._call(['/usr/bin/python3', f'"{self.recorder}" prepare{self.pmu_arg}'], fail_on_exception=False, timeout=7200)
            prep_arg = ' --attribution' if self.attribution else ''
            self._call(['/usr/bin/python3', f'"{self.runner}" prep{prep_arg}'], fail_on_exception=False, timeout=3600)
            super().setUp()
            return

        # Test if already set up
        if self.checkPrepStatus([self.module + self.prep_version]):
            logging.info("Preparing for first use.")

            # Create SUDO_ASKPASS helper script to automate sudo password entry
            self._call(["zsh", f"-c \"echo '#!/bin/sh\necho {self.password}' > {self.dut_exec_path}/get_password.sh\""])
            self._call(["zsh", f"-c \"chmod 700 {self.dut_exec_path}/get_password.sh\""])

            # Copy over resources to DUT
            logging.info(f"Uploading test files to {self.target}")
            self._upload(f"scenarios\\MacOS\\{self.module}\\{self.resources}", self.dut_exec_path)
            self._upload(os.path.join('scenarios', 'common', 'petclinic_trace'), self.dut_exec_path)

            # Excute prep script
            logging.info("Executing prep, this make take 10-15 minutes...")
            try:
                # Passing PetClinic tests deliberately print Java exception traces.
                self._call(["zsh", f"{self.target}/{self.module}_prep.sh"], fail_on_exception=False)
            finally:
                self._copy_data_from_remote(self.result_dir)
            self.createPrepStatusControlFile(self.prep_version)
        else:
            # Refresh only diagnostic code; keep the classpath and offline cache from prep.
            self._upload(os.path.join('scenarios', 'macos', self.module, self.resources,
                                      self.module + '_run.sh'), self.target, check_modified=False)
            self._upload(os.path.join('scenarios', 'common', 'petclinic_trace'), self.dut_exec_path)

        # Call base class setUp() to dump config, call tool callbacks, and start measurment
        core.app_scenario.Scenario.setUp(self)


    def runTest(self):
        if self.lookup:
            self._call(['/usr/bin/python3',self.lookup_cmd+' record'],fail_on_exception=False,timeout=3600)
            self.lookup_recorded = True
            return
        if self.pmu_smoke:
            self._call(['/usr/bin/python3', f'"{self.recorder}" pmu-smoke'], fail_on_exception=False, timeout=900)
            return
        if self.xcode_prepare_only:
            logging.info('Xcode preparation completed; benchmark not requested.')
            return
        for i in range(int(self.loops)):
            logging.info(f"Running loop {i + 1}")
            if self.jfr_only:
                self._call(['/usr/bin/python3', f'"{self.runner}" {i + 1} --phase-probe{self.focus_arg}'],
                           fail_on_exception=False, timeout=3600)
                continue
            if self.paired:
                if self.parent_pmu:
                    self._call(['/usr/bin/python3', f'"{self.runner}" {i + 1} --phase-probe --hibernate --parent-pmu'],
                               fail_on_exception=False, timeout=3600)
                    continue
                self._call(['/usr/bin/python3', f'"{self.recorder}" record "{self.runner}" {i + 1}{self.focus_arg}{self.pmu_arg}'],
                           fail_on_exception=False, timeout=3600)
                continue
            self._call(["zsh", f"{self.target}/{self.module}_run.sh"], fail_on_exception=False, timeout=3600)


    def tearDown(self):
        logging.info("Performing teardown.")
        # Call base class tearDown() to stop measurment, copy back data from DUT, and call tool callbacks
        core.app_scenario.Scenario.tearDown(self)
        if getattr(self,'lookup_recorded',False):
            from pathlib import Path
            from scenarios.common.petclinic_trace.lookup.lookup_audit import audit_lookup
            audit_lookup(Path(self.result_dir)/'lookup','Mac')


    def kill(self):
        return
        try:
            logging.debug("Killing command shell")
            # self._kill("zsh")
        except:
            pass

