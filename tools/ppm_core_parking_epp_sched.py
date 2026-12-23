# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

# Windows Processor Power Management (PPM): core parking, EPP, and scheduling

from core.parameters import Params
from core.app_scenario import Scenario
import logging


class Tool(Scenario):
    '''
    Opt-in Windows PPM tool (global:tools=+ppm_core_parking_epp_sched).
    Temporarily adjusts AC core parking minimum cores (CPMINCORES/CPMINCORES1),
    energy performance preference (PERFEPP/PERFEPP1), minimum processor state
    (PROCTHROTTLEMIN/1/2 = 100), and heterogeneous scheduling policy
    (SCHEDPOLICY/SHORTSCHEDPOLICY), then restores original values on test
    end/cleanup. The optional arm4a profile applies the complete 21-setting
    AC policy instead, without starting the CPU frequency sweep.
    '''
    module = __module__.split('.')[-1]

    # Set default parameters
    Params.setDefault(module, 'cp_min_cores', '100', desc="Core parking min cores % for Class 0 and Class 1 (0-100).")
    Params.setDefault(module, 'epp', '0', desc="Energy Performance Preference for Class 0 and Class 1 (0-100; 0=max performance).")
    Params.setDefault(module, 'sched_policy', '2', desc="Heterogeneous thread scheduling policy for normal and short threads (0-5; 2=prefer performant).")

    Params.setDefault(module, 'arm4a', '0', desc='Apply the full Arm 4a AC policy; requires Best Performance.', valOptions=['0', '1'])

    Params.setDefault(module, 'recover_22440', '0', desc='Verify and recover the pinned 22440 AC snapshot before Arm 4a.', valOptions=['0', '1'])

    # Get parameters
    arm4a = Params.get(module, 'arm4a')
    recover_22440 = Params.get(module, 'recover_22440')
    cp_min_cores = Params.get(module, 'cp_min_cores')
    epp = Params.get(module, 'epp')
    sched_policy = Params.get(module, 'sched_policy')

    _is_windows = False
    _applied = False
    _script_path = ''

    def _parse_int_param(self, name, raw, low, high):
        try:
            val = int(str(raw).strip())
        except ValueError:
            self.error_fail(f"Invalid integer for {self.module}:{name}='{raw}'")
        if not (low <= val <= high):
            self.error_fail(f"{self.module}:{name}={val} out of range [{low}, {high}]")
        return val

    @property
    def _script_name(self):
        return 'ppm_arm4a.ps1' if self.arm4a == '1' else f'{self.module}.ps1'

    def initCallback(self, scenario):
        self.scenario = scenario
        self._applied = False
        self._is_windows = self.platform.lower() == "windows"
        if not self._is_windows:
            logging.info("%s: skipping on non-Windows platform (%s)", self.module, self.platform)
            return

        self._cp_min_cores = self._parse_int_param('cp_min_cores', self.cp_min_cores, 0, 100)
        self._epp = self._parse_int_param('epp', self.epp, 0, 100)
        self._sched_policy = self._parse_int_param('sched_policy', self.sched_policy, 0, 5)

        if self.arm4a not in ('0', '1'):
            self.error_fail('arm4a must be 0 or 1')
        if self.recover_22440 not in ('0', '1') or (self.recover_22440 == '1' and self.arm4a != '1'):
            self.error_fail('recover_22440 requires Arm 4a')
        if self.arm4a == '1':
            if (self._cp_min_cores, self._epp, self._sched_policy) != (100, 0, 2):
                self.error_fail('Arm 4a requires cp_min_cores=100, epp=0, sched_policy=2')
            if ('power_mode' not in Params.get('global', 'tools').split() or
                    Params.get('power_mode', 'mode').lower() != 'best performance'):
                self.error_fail('Arm 4a requires the Best Performance power_mode tool')

        self._upload(f"utilities\\open_source\\{self._script_name}", self.dut_exec_path, check_modified=False)
        self._script_path = f"{self.dut_exec_path}\\{self._script_name}"

    def testBeginCallback(self):
        if not self._is_windows:
            return
        logging.info(
            "%s: applying AC PPM settings (cp_min_cores=%d, epp=%d, sched_policy=%d)",
            self.module, self._cp_min_cores, self._epp, self._sched_policy,
        )
        args = f'-NoProfile -ExecutionPolicy Bypass -File "{self._script_path}" -Action Apply'
        if self.arm4a == '1':
            logging.info('%s: Arm 4a (21 AC settings, scheme and overlay)', self.module)
            if self.recover_22440 == '1':
                args += ' -Recover22440'
        else:
            args += f' -CpMinCores {self._cp_min_cores} -Epp {self._epp} -SchedPolicy {self._sched_policy}'
        try:
            output = self._call(["powershell.exe", args])
            self._applied = True
            if self.arm4a == '1' and (not isinstance(output, str) or 'PPM ARM4A APPLIED:' not in output):
                self.error_fail('Missing Arm 4a apply confirmation')
            if self.recover_22440 == '1' and 'PPM ARM4A RECOVERED 22440:' not in output:
                self.error_fail('Missing 22440 recovery confirmation')
        except Exception:
            # A failed testBeginCallback skips HOBL's normal data collection.
            if self.arm4a == '1':
                try:
                    self.scenario._copy_data_from_remote(
                        self.scenario.result_dir + '\\ppm_arm4a_failure',
                        source=self.scenario.dut_data_path + '\\' + self.module)
                except Exception:
                    logging.exception('Unable to collect Arm 4a preflight diagnostics')
            raise

    def _restore(self, fail_on_exception=True):
        if not self._is_windows or not self._applied:
            return
        logging.info("%s: restoring original AC PPM settings", self.module)
        action = 'Finish' if self.arm4a == '1' and fail_on_exception else 'Restore'
        args = f'-NoProfile -ExecutionPolicy Bypass -File "{self._script_path}" -Action {action}'
        output = self._call(["powershell.exe", args], fail_on_exception=fail_on_exception)
        if action == 'Finish' and (not isinstance(output, str) or 'PPM ARM4A RESTORED:' not in output):
            self.error_fail('Missing Arm 4a restore confirmation')
        self._applied = False

    def testEndCallback(self):
        self._restore(fail_on_exception=True)

    def dataReadyCallback(self):
        return

    def cleanup(self):
        logging.debug("%s: cleanup", self.module)
        if self._applied:
            self._restore(fail_on_exception=False)
            return

        # Crash-recovery path: HOBL may invoke cleanup() on a fresh Tool instance
        # without calling initCallback()/testBeginCallback(). Restore from any
        # persisted recovery record left on the DUT (no-op if already restored).
        is_windows = self._is_windows or str(getattr(self, 'platform', '')).lower() == 'windows'
        dut_exec_path = getattr(self, 'dut_exec_path', '')
        script_path = self._script_path or (f"{dut_exec_path}\\{self._script_name}" if dut_exec_path else '')
        if not is_windows or not script_path:
            return
        cmd = (
            f'-NoProfile -ExecutionPolicy Bypass -Command '
            f'"if (Test-Path -LiteralPath \'{script_path}\') {{ & \'{script_path}\' -Action Restore }}"'
        )
        self._call(["powershell.exe", cmd], fail_on_exception=False)
