# Spring PetClinic optimized baseline

This experimental branch combines the Windows PowerShell 7 Maven wrapper,
matched Microsoft JDK builds, and full-volume workspace placement. It does not
include the `benchmark-java` branch's diagnostic agents or native recorders.
The combined configuration has not yet been measured in PowerLab.

## What is included

| Item | Configuration / evidence |
|---|---|
| Wrapper | Windows defaults to `wrapper_shell=pwsh`, explicitly setting `MVNW_PREFER_PWSH=true` before clean, package and test. Both shell arms use the same SHA-256-verified [experimental wrapper](https://github.com/yeelam-gordon/spring-petclinic/pull/2). Its own distribution settings are replaced with those from the pinned project, retaining Maven 3.9.11. Missing PowerShell 7 is an error, not a fallback. |
| Matched JDK | Both native ARM64 platforms stage private, archive-SHA-256-verified Microsoft JDK `25.0.5.0.2+1-LTS`. The single pin is `scenarios\common\petclinic_baseline\jdk.json`. Prep/run verify vendor, runtime and architecture; every executed Surefire report must also identify this exact JDK and home. No system JDK is installed, selected globally, or upgraded. JDK alignment is a comparability fix, not a proven speedup. |
| Full-volume placement | On Windows, source/target, JDK, staged Git, Maven distribution and dependency repository, private home, temp and in-flight logs reside under `<selected-drive>:\hobl_bin\petclinic-optimized`. On Mac the equivalent private workspace is `/Users/Shared/hobl_bin/petclinic-optimized` on local APFS. Windows shell/OS binaries and final HOBL output remain in their normal locations. |
| Reproducible work | Both platforms check out `6feeae0f13e0e258eedc99832416b42bb13779b1`, use Maven 3.9.11, and retain stock JaCoCo 0.8.13, the original test suite, test-order policy and default JVM tiering. Prep warms dependencies and runs online `clean verify`; every measured round runs offline clean, package with `-DskipTests`, and test. |
| Isolation | Separate prep versions, script directories and owned workspaces avoid overwriting wrapper-A/B and trace experiments. Existing source modifications, unknown workspace directories, redirected paths, inherited JVM/Maven overrides, missing prep artifacts, wrong filesystems and failed commands stop the experiment. No volume formatting, security changes or global cache cleanup. |
| Per-round evidence | Unique round directories contain command logs, metrics, placement/JDK/Maven details, original Surefire XMLs in `tests.zip` and `jacoco.exec`. Validation and result copying happen after timing. Failed rounds preserve available command logs and do not produce successful metrics. |

## Other candidates reviewed, but not enabled

| Candidate | Why it is not part of this baseline |
|---|---|
| Surefire Tier 1 limit | Earlier experiments observed a benefit, but this changes JVM compilation policy. Keep it a separate opt-in experiment, not the default-JIT baseline. |
| Narrowing/disabling JaCoCo | Changes instrumentation work. This branch preserves stock coverage; test/coverage equivalence must be checked before interpreting such an experiment. |
| Disabling JFR, method probes, ETW/PMU or Instruments | Diagnostic overhead is excluded here. Removing it is not an application speedup relative to an already uninstrumented baseline. Existing framework power measurement is unchanged. |
| Direct Java/Maven launch, skipped Maven goals, test filtering or reordering | Changes the command path or workload. Not silently mixed into wrapper results. |
| Newer Maven, dependencies, Spring/Hibernate or PetClinic | Potential follow-up variables, not validated optimizations in the current evidence. Versions stay pinned. |
| Defender exclusions, affinity, forced JIT/heap/GC flags | Not established by existing attribution data and not enabled. Existing lab power profiles should be retained explicitly. |

Historical results are not additive: wrapper jobs
[19978](https://powerlab2/plan/Scenarios?PlanID=19978) /
[19979](https://powerlab2/plan/Scenarios?PlanID=19979) observed about 3.2% lower
mean total time for PowerShell 7 in sequential five-run batches.
Full-volume [ReFS 19850](https://powerlab2/plan/Scenarios?PlanID=19850) averaged
22.728 s versus [NTFS 19851](https://powerlab2/plan/Scenarios?PlanID=19851)
24.426 s. These cohorts had different layouts/configurations; neither their
deltas nor the effect of JDK alignment predicts the combined result.

## Prepare and run

Prerequisites: native Windows ARM64 with PowerShell 7 and a discoverable complete
Git installation, or native Apple Silicon with `python3` and Git. Both need
network access during prep. No Xcode Instruments or administrative JDK installer
is needed. No unrelated installations or firewall rules are changed.

The Windows workload volume must already exist, be local/fixed, and match the
requested filesystem. Specify the actual DUT drive; a drive letter is not proof
of ReFS. If omitted, the drive is derived from the deployed script location and
must still pass the ReFS check. Do not select a mounted OS-enlistment VHD.

| Platform | HOBL workload parameters |
|---|---|
| Windows optimized | `spring_petclinic:workspace_drive=E spring_petclinic:workspace_filesystem=ReFS spring_petclinic:wrapper_shell=pwsh spring_petclinic:loops=5` |
| macOS matched baseline | `mac_spring_petclinic:loops=5` |
| Windows shell control | Same placement and parameters, except `spring_petclinic:wrapper_shell=powershell` |
| Windows NTFS control | Select an existing NTFS drive and set `spring_petclinic:workspace_filesystem=NTFS`; leave JDK, shell and workload unchanged. |

The `E` above is an example, not a script default. Changing Windows volume or
expected filesystem selects a separate prep marker; changing only the shell
reuses the same prepared workspace. The optimized prep versions are
`11-optimized` (Windows) and `10-optimized` (Mac).

For an isolated Windows standalone smoke, both prep/run scripts also accept
`-workspaceRoot <private-directory-on-selected-volume>` and
`-logFile <existing-output-directory>\<name>.log`. The same volume, filesystem,
ownership and fork-placement guards still apply; HOBL uses the standard private
root. Do not place an existing checkout in this directory.

Use the **same HOBL commit** on both controllers, preserve the existing DUTs and
power settings, and do not append historical diagnostic/A/B parameters. For
wrapper attribution alternate shell arms on one DUT with matched placement;
do not infer the combined improvement from historical runs.

`scenario_runtime` remains the sum of wall-clock `build_time` and `test_time`
for offline package and test, including their wrapper/JVM startup and shutdown.
Clean, prep, evidence validation/compression/copying and version checks are
outside the timers. Mac retains `build_real`/`test_real` aliases and
user/sys/CPU detail while adding the canonical shared key names.

Inspect every round's `placement.txt` (Windows) or `placement.json` (Mac),
`package.log`, `test.log`, `tests.zip` and `jacoco.exec`. The existing pinned
suite must report 56 cases, two skips, zero failures/errors, with all executed
forks using the matched JDK and workspace paths. Compare individual test
names/statuses and application coverage before treating performance cohorts as
equivalent. A successful smoke test is not a measured lab speedup.

## Local checks

```powershell
python -m unittest discover -s scenarios\windows\spring_petclinic\tests -v
```

PowerShell scripts can also be parsed with
`System.Management.Automation.Language.Parser`. Native Mac execution must be
validated on a Mac; host-side mocks do not establish APFS or Darwin behavior.

Integration validation on Windows ARM64: 14 focused tests passed, PowerShell,
shell and Python syntax checks passed, and both actual wrapper arms completed
offline package/test with the pinned JDK in an isolated NTFS workspace. The
final Windows prep/run entrypoints also passed, including fork/path validation,
archived test evidence and canonical metrics. These are functional smokes, not
performance comparisons. Native ReFS and Mac/APFS execution remain unverified;
no lab deployment or plan submission was performed.
