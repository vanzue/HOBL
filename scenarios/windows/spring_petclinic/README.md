# Spring PetClinic Build & Test Workload

Builds and tests the [Spring PetClinic](https://github.com/spring-projects/spring-petclinic)
Spring Boot sample app with Maven (`mvnw`), pinned to commit `1a87d298…` for reproducibility.
It runs an offline `package` then `test` and reports build time and test time — a Java /
Maven developer inner-loop benchmark.

## What HOBL sets up (from `spring_petclinic_resources/spring_petclinic_prep.ps1`)

- winget: Microsoft OpenJDK 25.0.5.1-1 (package version `25.0.5.103`), Git
- Clones `spring-projects/spring-petclinic` @ commit
  `1a87d2987d2cb7bd4247859db286b068cad1c40c` to `<drive>\spring-petclinic`
- Pre-populates a local Maven cache so builds run fully offline

## Select a workload volume on Windows (optional)

By default, HOBL runs PetClinic on the original HOBL drive (`<drive>\spring-petclinic`
and `<drive>\temp\m2-spring-petclinic`). To isolate the workload on another local
fixed volume (for example, a ReFS volume at `E:`), set:

- `spring_petclinic:workspace_drive=E` (or `E:`): stages the JDK, checkout,
  `target`, Maven wrapper and dependency cache, user home, and temp under
  `E:\hobl-petclinic-volume`. The selected drive must be a ready local fixed
  volume; there is no fallback, creation, or formatting.
- `spring_petclinic:workspace_filesystem=ReFS` (optional; `NTFS` is also
  supported, requires `workspace_drive`): enforces the expected filesystem type
  on the selected volume.

Prep is keyed by drive letter and volume GUID, and reuse also requires a
completion receipt on the workload volume. Replacing a volume at the same
letter triggers prep again. HOBL logs and results remain on the original HOBL
drive. macOS does not take these parameters.

## Monitored foreground execution (Windows experiment)

Set `spring_petclinic:foreground=1` on a dedicated, unlocked interactive desktop.
The default (`0`) retains the normal RPC launch. Each foreground loop runs the
same script in one visible console. It requests focus only before clean, then
monitors clean, package and test without bringing the window back. Only package
and test contribute to `scenario_runtime`. No executable list or power
throttling override is needed.

Failure to acquire focus, losing it even briefly, locking or disconnecting the
session, or a monitoring failure invalidates the loop and stops the run. Do
not use metrics from a failed plan. Check `foreground-<loop>.json` and
`foreground-<loop>.log` in the results. A valid receipt confirms the console
held focus, not the effective QoS of each Java thread.

For an interactive smoke test, run `pwsh -NoProfile -File .\tests\Test-Foreground.ps1`
from this directory. It mounts a temporary test directory with `subst`, uses a
stub Maven wrapper and briefly minimizes its own console to check rejection.

## Paired AC comparison (opt-in, Windows and macOS ARM64)

Use separate plans, each with `global:iterations=1` and `global:attempts=1`. Run both five-loop scores
first, then one diagnostic loop on each device. Keep the devices on AC. Neither
scenario switches on a charger. Replace, rather than append to, `global:tools`:
`power_light` starts WPR for the whole plan and `auto_recharge` may disconnect AC.

Windows scoring settings (use the ready ReFS volume on the device):

```text
global:tools="display audio_volume run_report power_mode ppm_core_parking_epp_sched"
power_mode:mode="best performance"
spring_petclinic:workspace_drive=E spring_petclinic:workspace_filesystem=ReFS
spring_petclinic:foreground=1 spring_petclinic:paired_ac=1
spring_petclinic:loops=5 spring_petclinic:concurrency_trace=0
```

Keep the AC PPM tool defaults (`cp_min_cores=100`, `epp=0`, `sched_policy=2`).
For the diagnostic plan, replace the last line with
`spring_petclinic:loops=1 spring_petclinic:concurrency_trace=1 global:trace_filemode=1`.
The runner starts one named WPR session after clean and stops it before
coverage reporting, even on a workload failure. The default diagnostic uses
`Trace` (six counters). Add `spring_petclinic:paired_pmu=1` to select
`PairedPmu`: only retired instructions and cycles at context switches,
thread scheduling and phase markers, without sampled profiles or ETW stacks.
No existing recording is cancelled.

Mac scoring settings:

```text
global:tools="display_brightness audio_volume run_report"
mac_spring_petclinic:paired_ac=1
mac_spring_petclinic:loops=5 mac_spring_petclinic:concurrency_trace=0
```

For the diagnostic plan, replace the last line with
`mac_spring_petclinic:loops=1 mac_spring_petclinic:concurrency_trace=1`.
Full Xcode, Instruments CPU Counters and recording permission are required.
The diagnostic-only gate waits for Instruments on the package JVM and then
the Surefire fork. No Maven phase is replayed to capture counters.

On either platform a diagnostic can use `loops=2` for one untraced `S1`
warmup followed by `D1`. The same workload settings apply to both rounds.
In D1, `jdk.MethodTrace` records `DefaultMaven.execute` and javac; the
Maven execution interval is not the CLI's printed `Total time`.

Use `paired-S1` through `paired-S5` for scores. Only offline package and test
are timed. The untimed clean uses `-V` to record the actual Maven and JDK
versions; the offline JaCoCo report runs after test. Each loop keeps `phase-times.tsv`,
power readings, Maven logs, sanitized Surefire XML, ordered and sorted test
inventories, and JaCoCo execution data and XML. Compare test identities,
skips and application coverage across devices before interpreting the gap.
`paired-D1` adds per-JVM JFRs with class loads and javac timing, a role map,
and `petclinic.etl` on Windows or two target-specific `.trace.zip` archives
and their `.counters.xml.gz` exports on Mac. Never average D1
into the scores or treat attachment waits as workload time. Check actual
per-window counter coverage before attributing time to CPI or frequency.

### Compiler count qualification (both platforms, opt-in, not scored)

With cached prep, one iteration/attempt and paired AC, use `j4_q0=1 loops=2
concurrency_trace=0` under the respective scenario prefix. Use the prepared
D: ReFS foreground Arm 4a setup on Windows, with `global:trace_filemode=0`
and `paired_pmu=0`. Do not combine with pins, ordering, H1 or counters.
`paired-Q1` uses automatic compilation; `paired-Q2` adds only
`-XX:CICompilerCount=4` for package and test (inherited by Surefire).
Both use the same JFR settings without WPR or Instruments. Clean and report
are offline and outside the change. Check `j4-activity.tsv` (configured limit,
successful C1/C2 compilations and distinct worker IDs, **not** concurrency),
`j4-config.tsv`, `discovery-order.txt` and `j4-verified.txt` in both folders.
Do not include Q1/Q2 in a five-round score.

For a separate **non-scoring order check**, use `j4_order=1 loops=5`
instead of `j4_q0=1 loops=2`, with the same other requirements. This is
not the test-suite `order_cross` intervention. Each platform runs exactly
`paired-R1` through `paired-R5`: default primer, default, four, four,
default. Keep R1−R2 separate; the two default-minus-four comparisons are
R2−R3 and R5−R4. Never combine these with scores or Q1/Q2. Each receipt is
required before the next run. The four JVMs include the Byte Buddy attacher
for that exact Surefire PID. Check `j4-activity.tsv` for C1 level 2 completions,
compressed-oop submode (observed, not forced) and target PID. Require the
same heap sizes, alignment, compression setting, collector, application
coverage and native test/discovery order across all five runs.

### Maven lifecycle qualification (both platforms, opt-in, not scored)

Use `maven_abc_q0=1 loops=3 paired_ac=1 concurrency_trace=0` under the
respective scenario prefix with one iteration/attempt. Use the same prepared
D: ReFS foreground Arm 4a setup as above on Windows. Requires cached prep,
the full pinned checkout and no other experiments. It does not run WPR,
Instruments, a sampling gate, or a test order hook. Each round independently
cleans offline and runs the original offline `-DskipTests package`, then a
second Wrapper command with exactly these goals:

- `paired-L1` (A): `test`.
- `paired-L2` (B): `process-test-classes` and explicit Surefire `test@default-test`.
- `paired-L3` (C): explicit JaCoCo `prepare-agent@default` and the same Surefire goal.

B and C use versioned plugin coordinates and **no trailing `test`**. The
minimal JFR configuration verifies JVM identity, discovery and javac activity;
extra checks between the commands make these rounds unsuitable for timing.
Inspect `abc-classes.tsv`/`abc-after.tsv`, `abc-classpath.tsv`, `abc-goals.txt`,
`jvm-roles.tsv`, and each `abc-verified.txt` before comparing the application
coverage and probes with the original references. A and B must execute the
same eleven project goals; C must execute only the two retained goals. Do not
interpret this as removing all Maven preparation or dependency resolution.

### Balanced Maven lifecycle scores (both platforms, opt-in, no recorder)

Use `maven_abc_score=1 loops=19 paired_ac=1 concurrency_trace=0` instead of
`maven_abc_q0`, with the same cached prep, full checkout, one iteration,
one attempt and platform requirements above. This is a separate mode: no
JFR, WPR, Instruments, GC log, order hook, pin, or verifier between commands.
The labels refer to the same three goal vectors, not to different JVM flags.

- `paired-M00`: unscored A primer. Keep it for audit.
- `paired-M01` to `paired-M09`: `ABC CAB BCA`.
- `paired-M10` to `paired-M18`: `ACB BAC CBA`.

Read each round's `phase-times.tsv`, Maven logs and coverage files; do not
average the primer or use the last round's metric as the result. The runner
records the argv vectors and takes two in-process UTC readings around the
existing second timer (`abc-clock.tsv`, epoch milliseconds on Windows,
seconds on macOS; `NA` if unavailable). These do not replace either duration.
The `abc-scored.txt` receipt covers post-run class/resource and classpath
hashes, not pre-test snapshots or sampled JVM identity. Check all 19 receipts,
including case order and coverage, before comparing A/B, B/C and A/C.

### Full Arm 4a policy (Windows ARM64, opt-in)

Use the paired Windows settings above, including Best Performance, a foreground
ReFS workspace and the PPM tool. Add `ppm_core_parking_epp_sched:arm4a=1`.
Leave `affinity_mask` and `core_freq_unlock` unset. The latter runs a separate
synthetic frequency sweep, not PetClinic. The default `arm4a=0` keeps the
existing PPM tool unchanged. This flag does not modify JVM options.

- Qualification: `spring_petclinic:loops=2 spring_petclinic:concurrency_trace=1 spring_petclinic:paired_pmu=1 global:trace_filemode=1` (S1 untraced, D1 traced).
- Separate scoring plan: `spring_petclinic:loops=5 spring_petclinic:concurrency_trace=0 spring_petclinic:paired_pmu=0`. Report S1 separately and average S2–S5.
- Omit `thread_pin` for the default arm and all Arm 4a diagnostics. Only for the five-loop untraced placement comparison, use `spring_petclinic:thread_pin=19:0x7FFFF` (1A) or `spring_petclinic:thread_pin=19:0x783E0` (1B). Both use the existing agent to pin and raise main priority on CPU19. 1A permits siblings on CPUs 0–18; 1B restricts them to CPUs 5–9 and 15–18 and the runner process to all ten big cores. Validate `affinity.txt` and each JVM's `thread-pin-*.txt` every round. Do not attribute these combined interventions to frequency alone.

The tool requires English `powercfg /qh` output and all 21 AC settings on the
active scheme. Before writing, it matches the Best Performance overlay by GUID
and checks `OverrideACSettingIndex` under that setting's `DefaultPowerSchemeValues`
for this overlay, not the user scheme's `ACSettingIndex`. An omitted setting
or explicit `None` is allowed only if there is no stored AC override. See
`ppm_original.json` for the distinction between absent, default and stored values.
On restore it removes only temporary AC indices and checks both the original
values and override presence. A read error, conflicting evidence, failed write,
or fewer than 21 matching values on **either** layer after apply or at the end
invalidates the run. Failed applies attempt a `ppm_arm4a_failure` diagnostic copy.
Check the
`ppm_core_parking_epp_sched` directory for `ppm_{before,after,end,restored}.txt`
and the corresponding `ppm_overlay_*` files. The tool snapshots original values
in `hobl_bin\ppm_arm4a.pending.json` before applying the policy. Recovery uses
`ppm_arm4a.ps1 -Action Restore`; a pending record blocks another apply until
restoration is verified. Do not delete the record to bypass this check.

The Windows-specific `PowerRestoreACDefaultIndex` export clears a single
verified temporary override through the power service. It is not a stable
public SDK contract. No global power reset or direct registry writes are used.
Version 2 journals include runtime-override presence. The exceptional opt-in
`ppm_core_parking_epp_sched:recover_22440=1` is only for the known legacy
failure. It checks the volume, scheme, original snapshot fingerprint and live
values, restores the old numeric values and clears the seven previously absent
AC overrides. A mismatch blocks the run. Do not reuse it for other journals.

Policy readback is not a frequency measurement. Validate cycle and instruction
coverage in the relevant ETL dispatches before comparing effective GHz or CPI;
a core without qualifying work provides no frequency result. Test the policy
without changing the machine using `powershell.exe -NoProfile -File .\tests\Test-Arm4a.ps1`.

## Run it standalone (Windows)

```powershell
winget install --id Microsoft.OpenJDK.25 --source winget --version 25.0.5.103
winget install --id git.git --source winget

git clone https://github.com/spring-projects/spring-petclinic.git
cd spring-petclinic
git checkout 1a87d2987d2cb7bd4247859db286b068cad1c40c

# Populate the Maven cache once (online)
.\mvnw.cmd -Dmaven.repo.local=..\m2-cache dependency:go-offline
.\mvnw.cmd -Dmaven.repo.local=..\m2-cache verify

# Timed workload (offline against the cache)
.\mvnw.cmd clean
.\mvnw.cmd -Dmaven.repo.local=..\m2-cache -DskipTests package -o
.\mvnw.cmd -Dmaven.repo.local=..\m2-cache test -o
```

## Notes

- The `package`/`test` phases run offline (`-o`) against the pre-populated cache.
- Default: 5 loops (build + test each loop). Works on x64 and ARM64.
