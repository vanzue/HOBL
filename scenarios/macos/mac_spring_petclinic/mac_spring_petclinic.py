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
    Params.setDefault(module, 'paired_ac', '0')
    Params.setDefault(module, 'concurrency_trace', '0')
    Params.setDefault(module, 'pmu_inventory', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'bridge4_q0', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'bridge4_switch_q0', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'order_cross', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'j4_q0', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'j4_order', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'maven_abc_q0', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'maven_abc_score', '0', valOptions=['0', '1'])
    Params.setDefault(module, 'h1', 'off', valOptions=['off','qualify','score','stateq','states'])


    def setUp(self):
        # Get parameters
        self.platform = Params.get('global', 'platform')
        self.loops = Params.get(self.module, 'loops')
        paired = Params.get(self.module, 'paired_ac')
        trace = Params.get(self.module, 'concurrency_trace')
        if paired not in ('0', '1') or trace not in ('0', '1') or (trace == '1' and paired != '1'):
            raise ValueError('paired_ac and concurrency_trace must be 0/1; concurrency_trace requires paired_ac=1')
        self.paired_ac = paired == '1'
        self.concurrency_trace = trace == '1'
        self.mode = Params.get(self.module, 'h1')
        inventory = Params.get(self.module, 'pmu_inventory')
        if inventory not in ('0', '1'):
            raise ValueError('pmu_inventory must be 0/1')
        self.pmu_inventory = inventory == '1'
        bridge = Params.get(self.module, 'bridge4_q0')
        switch = Params.get(self.module, 'bridge4_switch_q0')
        if (bridge, switch) not in (('0','0'), ('1','0'), ('0','1')):
            raise ValueError('bridge4_q0 and bridge4_switch_q0 are mutually exclusive 0/1 flags')
        self.bridge4_switch = switch == '1'
        self.bridge4 = bridge == '1' or self.bridge4_switch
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
        if self.fixed_arms and (self.platform.lower() != 'macos' or self.loops != str(len(self.fixed_arms))
                                 or not self.paired_ac or self.concurrency_trace or self.order_cross
                                 or self.pmu_inventory or self.bridge4 or self.mode != 'off'):
            raise ValueError('J4 or Maven ABC requires its fixed standalone paired Mac sequence')
        if self.order_cross and (self.platform.lower() != 'macos' or self.loops != '4' or self.pmu_inventory
                                 or self.bridge4 or not self.paired_ac or not self.concurrency_trace or self.mode != 'off'
                                 or Params.get('global', 'config_check') != '0'
                                 or Params.get('global', 'tools').split() != ['run_report']):
            raise ValueError('Order crossover requires four standalone guided Mac diagnostics')
        if self.bridge4 and (self.platform.lower() != 'macos' or self.loops != '1' or self.pmu_inventory
                             or not self.paired_ac or not self.concurrency_trace or self.mode != 'off'
                             or Params.get('global', 'config_check') != '0'
                             or Params.get('global', 'tools').split() != ['run_report']):
            raise ValueError('Bridge4 requires a single paired D1 without replay or device tools')
        if self.pmu_inventory:
            if (self.platform.lower() != 'macos' or self.loops != '1' or self.paired_ac or self.concurrency_trace
                    or self.mode != 'off' or Params.get('global', 'iterations') != '1'
                    or Params.get('global', 'attempts') != '1' or Params.get('global', 'config_check') != '0'
                    or set(Params.get('global', 'tools').split()) - {'run_report'}
                    or Params.getCalculated('trace_providers')):
                raise ValueError('PMU inventory requires one non-recording run with no workload or device tools')
            # Do not refresh the scenario directory or execute the application prep script.
            script = os.path.join('scenarios', 'macos', self.module, self.resources, 'pmu_inventory.py')
            self._upload(script, self.dut_exec_path, check_modified=False)
            return super().setUp()
        self.h1 = {'stateq':'qualify', 'states':'score'}.get(self.mode, self.mode)
        if self.h1 != 'off' and (self.h1 not in ('qualify','score') or not self.paired_ac or
                                not self.concurrency_trace or self.loops != ('1' if self.h1 == 'qualify' else '5')):
            raise ValueError('H1 requires paired diagnostic collection after qualification or five scoring rounds')
        if self.paired_ac:
            if (Params.get('global', 'iterations') != '1' or Params.get('global', 'attempts') != '1'
                    or (not self.fixed_arms and not self.order_cross and self.h1 == 'off' and self.loops not in (('1', '2') if self.concurrency_trace else ('5',)))):
                raise ValueError('paired_ac requires one iteration and attempt: 5 scoring loops or 1-2 diagnostic loops')
            tools = set(Params.get('global', 'tools').split())
            if tools - {'display_brightness', 'audio_volume', 'run_report'} or Params.getCalculated('trace_providers'):
                raise ValueError('paired_ac requires default Mac power settings and no plan-wide trace or auto_recharge')

        self.target = f"{self.dut_exec_path}/{self.resources}"
        source = os.path.join('scenarios', 'macos', self.module, self.resources)

        # Test if already set up
        if self.fixed_arms and not self.prep_status_enable:
            raise RuntimeError('Fixed sequence requires cached prep checks')
        if self.checkPrepStatus([self.module + self.prep_version]):
            if self.fixed_arms:
                raise RuntimeError('Fixed sequence requires cached prep; no additional online run')
            if self.order_cross:
                raise RuntimeError('Order crossover requires cached prep; no online prep or extra run')
            if self.bridge4:
                raise RuntimeError('Bridge4 requires the prepared PetClinic checkout; no online prep or extra run')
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

        if self.paired_ac:
            # Upload files individually: replacing the resources directory deletes the prepared JDK.
            files = [os.path.join(source, f'{self.module}_run.sh'),
                     r'scenarios\common\petclinic_trace\PetClinicEvidence.java']
            if self.maven_abc or self.abc_score:
                files.append(r'scenarios\common\petclinic_trace\MavenAbc.java')
            if self.maven_abc:
                files.append(r'scenarios\common\petclinic_trace\maven-abc.jfc')
            if self.concurrency_trace or self.j4_arms:
                files.append(r'scenarios\windows\spring_petclinic\spring_petclinic_resources\concurrency.jfc')
            if self.concurrency_trace:
                files.extend([os.path.join(source, 'petclinic_counters.py'), os.path.join(source, 'PetClinicGate.java')])
            if self.order_cross:
                files.extend(fr'scenarios\common\petclinic_trace\{name}' for name in
                             ('PetClinicOrder.java', 'petclinic_order.tsv'))
            if self.bridge4:
                files.append(os.path.join(source, 'petclinic_bridge4.py'))
            if self.bridge4_switch:
                files.extend(os.path.join(source, name) for name in ('petclinic_switch.py', 'Bridge4Switch.instrpkg'))
            if self.h1 != 'off':
                files.append(os.path.join(source, 'h1_mac.py'))
                extra = ('prefix.tsv','prefix.sha') if self.mode in ('stateq','states') else ()
                files.extend(fr'scenarios\common\petclinic_trace\h1\{name}' for name in
                             ('H1Watch.java','H1Replay.java','H1Prefix.java','s14.tsv','expected.sha') + extra)
            for path in files:
                self._upload(path, self.target, check_modified=False)

        # Call base class setUp() to dump config, call tool callbacks, and start measurment
        core.app_scenario.Scenario.setUp(self)


    def runTest(self):
        if self.pmu_inventory:
            output = self._call(['/usr/bin/python3', f'-B "{self.dut_exec_path}/pmu_inventory.py"'],
                                timeout=720, expected_exit_code='0')
            if not isinstance(output, str) or 'PMU INVENTORY COMPLETE' not in output.splitlines():
                raise RuntimeError('Missing Mac PMU inventory receipt')
            return
        if self.fixed_arms:
            if self.abc_score:
                mode, prefix = 'MAVEN SCORE', 'M'
            else:
                mode, prefix = ('MAVEN ABC', 'L') if self.maven_abc else ('J4', 'R' if self.j4_order else 'Q')
            try:
                for loop, arm in enumerate(self.fixed_arms, 1):
                    if self.abc_score:
                        label = f'M{loop - 1:02d}'
                        logging.info('%s %s: %s (%s)', mode, label, arm, 'primer' if loop == 1 else 'untraced')
                    else:
                        label = f'{prefix}{loop}'
                        logging.info('%s qualification %s: %s (JFR only, not scored)', mode, label, arm)
                    cmd = ['zsh', f'{self.target}/{self.module}_run.sh {label}']
                    out = self._call(cmd, timeout=1800, fail_on_exception=False)
                    required = {f'PAIRED VALID {label}', f'{mode} VERIFIED {label} {arm}'}
                    if not isinstance(out, str) or not required <= set(out.splitlines()):
                        raise RuntimeError(f'{mode} missing receipt: {label} {arm}')
                return
            except Exception:
                try:
                    self._copy_data_from_remote(self.result_dir)
                except Exception:
                    logging.exception('%s partial results copy failed', mode)
                raise
        if self.order_cross:
            try:
                for loop, order in enumerate('BAAB', 1):
                    label = f'D{loop}'
                    logging.info('Order crossover %s: %s', label, order)
                    cmd = ['zsh', f'{self.target}/{self.module}_run.sh {label} order-{order}']
                    out = self._call(cmd, timeout=3600, fail_on_exception=False)
                    required = {f'PAIRED VALID {label}', f'ORDER VERIFIED {label} {order}'}
                    if not isinstance(out, str) or not required <= set(out.splitlines()):
                        raise RuntimeError(f'Order crossover missing receipt: {label} {order}')
                return
            except Exception:
                try:
                    self._copy_data_from_remote(self.result_dir)
                except Exception:
                    logging.exception('Order crossover partial results copy failed')
                raise
        if self.bridge4:
            try:
                cmd = ['zsh', f'{self.target}/{self.module}_run.sh D1 bridge4']
                required = {'BRIDGE4 ARCHIVED D1', 'PAIRED VALID D1'}
                if self.bridge4_switch:
                    cmd = ['/usr/bin/python3', f'-B "{self.target}/petclinic_switch.py"']
                    required.add('BRIDGE4 SWITCH COMPLETE D1')
                out = self._call(cmd, timeout=3600, fail_on_exception=False)
                if not isinstance(out, str) or not required <= set(out.splitlines()):
                    raise RuntimeError('Missing Bridge4 application or archive receipt')
                return
            except Exception:
                try:
                    self._copy_data_from_remote(self.result_dir)
                except Exception:
                    logging.exception('Bridge4 partial results copy failed')
                raise
        if self.h1 != 'off':
            try:
                out = self._call(['/usr/bin/python3', f'"{self.target}/h1_mac.py" {self.mode}'],
                                 timeout=3600, fail_on_exception=False)
                if not isinstance(out, str) or f'H1 COMPLETE {self.h1}' not in out.splitlines():
                    raise RuntimeError('H1 did not complete')
                return
            except Exception:
                try:
                    self._copy_data_from_remote(self.result_dir)
                except Exception:
                    logging.exception('H1 partial results copy failed')
                raise
        for i in range(int(self.loops)):
            logging.info(f"Running loop {i + 1}")
            command = f"{self.target}/{self.module}_run.sh"
            if self.paired_ac:
                label = 'D1' if self.concurrency_trace and i + 1 == int(self.loops) else f'S{i + 1}'
                command += f' {label}'
            output = self._call(["zsh", command], fail_on_exception=False)
            if self.paired_ac and (not isinstance(output, str) or f'PAIRED VALID {label}' not in output.splitlines()):
                raise RuntimeError(f'Missing Mac paired confirmation for {label}')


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

