# Spring PetClinic Build & Test Workload

## Paired Java + native diagnostic (one workload invocation per DUT)

Use the same HOBL **commit** on both controllers. Keep the two existing lab
profiles, studies and power settings. Replace the workload overrides (do not
mix this with historical `phase_probe`, `native_trace`, or A/B settings):

| Platform | Workload overrides |
|---|---|
| Windows | `spring_petclinic:paired_trace=1 spring_petclinic:workspace_drive=E spring_petclinic:loops=1 global:iterations=1 global:trace_filemode=1 global:tools="+power_mode" power_mode:mode="best performance"` |
| macOS | `mac_spring_petclinic:paired_trace=1 mac_spring_petclinic:loops=1 global:iterations=1` |

Paired mode pins the **19862** source revision (`6feeae0`), uses stock JaCoCo and
records separate package/test/fork JFRs. Command wall times cover offline
`package -DskipTests` and `test` only. Prep, clean, probe compilation, native
recorder startup/finalization, reporting and archiving are outside the timers.
Recording/probe overhead *during* the workload is included.

Paired prep stages the SHA-256-pinned Microsoft ARM64 JDK `25.0.5.0.2+1-LTS`
from `scenarios/common/petclinic_trace/paired-jdk.json` on both platforms.
Maven, the actual Surefire JVM and all test report properties must match it.
Existing system JDKs and other scenarios are not changed.

Windows requires a ready E: ReFS volume and Git; it creates
an isolated source checkout, JDK, Git, Maven wrapper/repository, home and temp
on that volume. It checks actual fork properties and writes `placement.txt`.
The scenario adds `petclinic_cpu_file.wprp` to the framework's existing WPR
session (CPU stacks, scheduler, disk and **named file reads/writes**); no extra
`etl_trace` tool is needed. The ETL is saved in the normal result directory.

Mac requires local APFS and Git. **Before measurement**
it discovers full Xcode, completes necessary first-launch setup, or installs
Xcode once through the signed-in lab account's `mas` (existing Homebrew if
needed). Already usable Xcode is never reinstalled or upgraded. The account
must have acquired Xcode and be authorized for unattended installation and
Instruments recording; otherwise use an MDM-provisioned Xcode. No automatic
license acceptance, global `xcode-select` change, or fallback to an untraced run.
It captures CPU and File Activity in the *same* `.trace`, checks both tables
have rows, then archives the trace bundle, TOC and verified schema names.

After both workloads finish, validate the actual archives on a Windows host
with `xperf` on PATH (each path is the corresponding `Power` workload Run Dir):

```powershell
python utilities\petclinic\verify_paired.py --windows $winDir --windows-plan $winId --mac $macDir --mac-plan $macId
```

Use `commands.csv` and the per-role span PIDs/OS thread IDs for attribution.
Each JVM also exports named reads/writes (path, bytes, UTC time, latency,
PID and OS thread) to `*-file-io.tsv`. These Java-level operations include
cache hits and are not counts of physical disk I/O.
Check the matching JVMs' named file operations in WPA/Instruments rather than
treating system-wide bytes as PetClinic traffic. One instrumented pair is not
a throughput baseline or a statistically established platform delta.

Builds and tests the [Spring PetClinic](https://github.com/spring-projects/spring-petclinic)
Spring Boot sample app with Maven (`mvnw`), pinned to the historical `500158f` revision
that includes `PetClinicConcurrencyTests`. This diagnostic worktree always records Maven and Surefire JFRs.
It runs an offline `package` then `test` and reports build time and test time — a Java /
Maven developer inner-loop benchmark.

## What HOBL sets up (from `spring_petclinic_resources/spring_petclinic_prep.ps1`)

- winget: Microsoft OpenJDK 25, Git
- Clones `spring-projects/spring-petclinic` @ commit
  `500158f732419217507c7656904b8e6aa1bcc0d6` to `<drive>\spring-petclinic`
- Pre-populates a local Maven cache so builds run fully offline

## Run it standalone (Windows)

On a prepared DUT, invoke `spring_petclinic_run.ps1` from the deployed scenario
resources. Use the sibling `petclinic_trace` tools and the classpath file from
prep; no trace argument is needed.

## Notes

- The `package`/`test` phases run offline (`-o`) against the pre-populated cache.
- Default: 5 loops (build + test each loop). Works on x64 and ARM64.

## Spring startup diagnostics (Windows and macOS)

Run `spring_petclinic` or `mac_spring_petclinic` normally. The existing HOBL
metrics banner and `<scenario>_results.csv` (key,value; consumed by `run_report`)
include `scenario_runtime`, `build_time`, `test_time` (wall seconds) and
`spring_starting_to_tomcat_ms` (the window **inside** test, not an additive
phase). macOS retains its original real/user/sys/CPU fields. `scenario_runtime`
is still offline package plus full-suite test; clean, probe preparation and
post-test analysis are outside those timers. The test now includes JFR cost;
do not treat it as an uninstrumented historical baseline. The JDK selection
policy is unchanged; check the actual fork JDK when comparing platforms.

In each collected `spring_startup_trace-<unique-id>` directory (one per loop):

1. Check `maven-test.log` for actual suite order, `Starting PetClinicConcurrencyTests`,
   `Tomcat initialized`, failures and skips. `jacoco.exec` and `jacoco.xml` are
   from that round.
2. Check `fork-<pid>-<uuid>.txt` for the **current** Surefire command, JDK,
   architecture and JaCoCo agent. The matching `.jfr` is started by an agent
   appended to Surefire's fork arguments, not `MAVEN_OPTS`. `analysis.log`
   lists timestamped JUnit suite markers, log boundaries, PID and thread IDs;
   the analyzer checks the command in the recording independently.
3. `window.tsv` contains Spring steps (ID, parent, tags), thread, timestamps,
   clipped overlap and stack frames for the matched interval. Start on the
   startup thread; inspect overlapping workers separately. Nested steps and
   parallel threads are **not additive**. File-read, monitor and park events
   have a 1 ms threshold; execution samples are periodic observations, **not**
   calls. Missing samples do not establish waiting or scheduler delay.
   Inspect full stacks in JDK Mission Control or with `jfr print`. No system
   ETW/System Trace is required. No matching window (e.g. context reuse) is
   reported explicitly, not silently substituted with a different suite.

## Whole-round attribution

No scenario switch is required. These are diagnostic measurements, not
uninstrumented benchmark results. Compare against a separate stock run on
each original DUT, with the same JDK, source, offline cache and test order.
Keep loop 1 separate; do not infer an operation's stock cost by applying its
diagnostic percentage to an older run.

| Question | Evidence to use |
|---|---|
| Does the round close? | `phase-times.tsv` holds the command wall times; `whole-round.tsv` splits their sum into Maven package, Spring start times, the rest of the fork-to-last-ready window, Maven test outside that window, and time outside both Maven clocks. The last three are differences, not causal labels. If the historical boundaries cannot be matched, see `whole-round-unavailable.txt`. |
| Is the workload comparable? | `workload.txt`, `test-cases.tsv`, `jacoco.xml`, `package-entries.tsv`, `maven-build.log`, `maven-test.log` and the fork metadata. Compare individual entries; build metadata may contain platform paths or timestamps. Use the actual fork JDK, not merely `JAVA_HOME`. |
| What ran before or after Maven? | `outer/` has command boundaries, a marked copy of the pinned wrapper, wrapper PID/timestamps, Maven VM and ancestor PID records, per-phase recordings, goal spans and operation summaries. Windows child PowerShell startup, script body, Maven VM, and runner return are different boundaries. Script-leave is not OS process exit. The macOS shell timestamp helper has a cost. |
| Where did package and test spend time inside Maven? | Read goal spans alongside resolver/javac method events, reads and writes. Nested operations, worker time, and descriptor/pipe reads are not additive contributions to the goal. A thresholded read count is not a count of all files opened. |
| Why is MVC slower? | In `scopes.tsv`, choose `starting-to-mvc-servlet` for a matched test class (especially `PetControllerTests`), or compare the first MVC on each platform, explicitly naming the different suites. Join `span-summary.tsv` on fork, scope and owner thread. `doCreateBean:<name>`, Mockito mock creation, agent install and external attach have separate events. Verify the original self-attach in `maven-test.log`, rather than assuming it still ran. |
| What about other contexts and waits? | `starting-to-ready` covers the other startups. Compare Tomcat, repository scan/proxy, Hikari/H2 first connection, SQL scripts, Hibernate metadata/factory, MVC mappings and actuator discovery. `markers.tsv` preserves test order; test execution callbacks bound the method body, not all lifecycle callbacks. Raw `spans.tsv` records operation wall, thread CPU, exceptional exits, cache lookup results and returned scan sizes where available. `*-hooks.txt` lists methods actually transformed; not seeing an operation is not a zero-cost measurement. |

Use **one window and one thread** for a contribution budget. Nested scopes
(suite, test, context, MVC) are different views of the same time. A broad
Spring step covering a hole locates time but does not explain its mechanism.
`coverage.tsv` and `holes.tsv` keep ambiguous overlap and uncovered time
explicit. Thread CPU and JFR park/monitor/I/O events can support an explanation;
wall minus CPU is **not** proof of scheduler delay. No machine-wide kernel
trace is started. Preserve the recordings when an unexplained wait needs
OS scheduling evidence.

### Hibernate root-cause experiment (Windows ReFS / macOS APFS)

Use the existing `paired_trace=1` configuration on each platform. With its
own scenario prefix, set `hibernate_probe=0` for the existing diagnostics
and `hibernate_probe=1` for the added fork-only measurement. Alternate arms
in matched rounds; keep JDK, JVM tiering, JaCoCo, tests and native profile
unchanged. Compare package/test wall times in both arms before interpreting
instrumented measurements. A bridge method is not a second `build()` call.

The focus arm emits `hibernate-windows.tsv` (one time window per invocation,
not an OS label), `hibernate-samples.tsv` (caller-thread samples within each
window), and `fork-jit.tsv` (compilations and deoptimizations throughout the
fork). Match calls by test/context and thread, not by ordinal alone. Use the
raw fork JFR for compiler threads and overlapping GC, class loads and file
events. No samples in a short window means unknown, not zero CPU. JIT
completion time is not compile-queue wait or proof that a frame used that
compiled version.

For a separate native-counter run, set `hibernate_pmu=1` (default `0`).
Windows requires ARM64 `InstructionRetired` and `CycleCount` sources
(`xperf -pmcsources` on the DUT); the WPR profile requests both at context
switches. On Mac, the paired recorder uses the built-in `CPU Counters` template
alone; File Activity is a separate template used by non-PMU paired runs.
With `hibernate_probe=1`, the caller
records its Darwin kernel TID before entering the timed method (HotSpot's
Mach port is not an Instruments TID). The Surefire JVM waits in premain
until Instruments attaches to its PID; system-wide CPU Counters omits the
switch-in events required for these deltas. The Maven test wall time includes
the attach delay and is not a baseline measurement. `hibernate-pmu.tsv` contains the
instructions, cycles and covered on-CPU nanoseconds from complete same-core
switch pairs for that fork PID and kernel TID. Intervals touching either
boundary within the trace clock's 1 ms timestamp margin are counted separately
and excluded, not prorated. Compare covered time to the JFR thread CPU time
before interpreting totals. Use identical recording settings across Mac arms.
Opening a trace or finding a nonempty counter table is not acceptance:
verify event definitions, units, thread attribution, privilege modes and
multiplexing on both devices. Align native clocks to the JFR time windows,
keep the same PID/TID, difference same-core snapshots only, and report
boundary slices not fully inside a window separately. If attribution or
coverage cannot be established, leave instructions/cycles/CPI unavailable.

### One-job Windows PMU validation (N1X)

Use the paired Windows overrides above with `hibernate_probe=1`, `hibernate_pmu=1`
and `pmu_mode=validated` (all prefixed `spring_petclinic:`). **Replace**, do not
append to, the tool list: `global:tools="auto_recharge display audio_volume run_report power_mode"`.
Do not enable `power_light` or `etl_trace`. The scenario owns two sequential
file-mode WPR sessions using only `ProcessThread`, `CSwitch` and the two counters.
It refuses to take over an existing PMC session. No affinity or tier restriction
is applied to Maven or the fork.

Before any Maven prep, a native CRC workload runs on cores 13 and 19, with
empty, N and 2N blocks early, after a wake, and at 24-30 seconds. Each core and
phase must have at least 90% scheduled coverage. Instruction scaling is tested
only on completely covered blocks: `(I2N-I0)/(IN-I0)` must be 1.9-2.1.
Failure preserves `pmu-canary` and skips PetClinic. A pass starts paired prep,
then collects a **new** ETL in `pmu-petclinic`. Raw ETLs, source IDs, WPR
commands/session listings, per-core cutoffs, and interval decisions are retained.
The first build must cover at least 90% of both scheduled and JFR thread CPU;
the second build has its own row and does not invalidate the first. Even a pass
reports counts only for the covered time; effective GHz is cycles/covered time.
A call whose clock or scheduler cross-check fails keeps its own JFR row and
`error` message, with unavailable PMU counts left blank.

Replay either stage on a 64-bit Windows host, using its job result directory:

```powershell
python scenarios\windows\spring_petclinic\pmu_audit.py $runDir canary
python scenarios\windows\spring_petclinic\pmu_audit.py $runDir petclinic
```

### Matched caller attribution (opt-in, one paired diagnostic)

Clone the validated Windows PMU and attached Mac PMU recipes, keep all their
settings, and add `spring_petclinic:hibernate_attribution=1` on Windows or
`mac_spring_petclinic:hibernate_attribution=1` on Mac. Both require
`paired_trace=1 hibernate_probe=1 hibernate_pmu=1 loops=1` and `global:iterations=1`;
Windows also requires `pmu_mode=validated`. No change to the stock JaCoCo scope,
JVM tiering, worker affinity or baseline scenario. Native probe compilation
uses the pinned JDK headers and a discovered ARM64 MSVC installation (Windows)
or Xcode clang (Mac) **during prep**, not during the build window. Do not copy
in a DLL from a different run. Missing compiler is a prep failure.

Surefire sorts classes, Jupiter orders classes/methods, and parallel Jupiter
execution is off. Verify the *observed* suite and method sequence, skipped
tests, actual fork properties and application JaCoCo lines/branches, not just
these settings. The parent of each `build()` is traced through the actual
Spring context creation. Under that caller, record the entity and descriptor of
each `buildProxy` and `getReflectionOptimizer` call (including the `Map`
overload); there is no timer on each generated class. Never add nested times.

On Windows the CRC canary and subsequent PetClinic run each use one exclusive
**counter-only** WPR session (`petclinic_arm64_pmc.wprp`). `hibernate_attribution`
still enables fork/JFR work attribution, **not** WPR stacks. Both ETLs must
contain zero `SampledProfile` events. A rejected 18-block canary stops before
Maven; there is no control/retry or fallback. A passing canary is not evidence
for the real build. Its separate ETL still needs loss-free playback, matching
fork PID/TID and clocks, increasing same-core snapshots before both last-good
cutoffs, and at least 90% of both scheduled and JFR caller CPU time. The 1 ms
guard excludes uncertain build edges even without stacks. On Mac the attached
Instruments profile and its caller stacks are unchanged; the paired analysis
also requires at least 90% of first-build JFR CPU time there.

The fork's `jit-map.tsv` contains JVMTI executable ranges, method IDs,
loads/unloads, stubs and a clean-end marker. `jit-clock.tsv` brackets native
clock reads around **each** build. The Windows native clock is QPC; the Mac
UTC join includes the Instruments origin's 1 ms uncertainty. Map only
unambiguous live ranges: do not infer an inline frame, interpreted bytecode,
compiler tier, or the execution of a compilation from its completion event.

On a 64-bit Windows analysis host, replay on **copies** of the result directories
(the audit rewrites derived TSVs); give the verifier a new output directory:

```powershell
python scenarios\windows\spring_petclinic\pmu_audit.py $winDir canary
python scenarios\windows\spring_petclinic\pmu_audit.py $winDir petclinic
python utilities\petclinic\verify_attribution.py --windows $winDir --windows-plan $winId --mac $macDir --mac-plan $macId --out $newOut --windows-counter-only
```

`builds.tsv` compares the calls separately and marks Windows native stacks **not
collected**, not zero samples. `operations.tsv` gives per-entity calls and only
complete, same-core slices inside each subcall. `work-budget.tsv` partitions
each caller window: proxy generation, reflection optimizer, other recorded
`jdk.ClassLoad`, then remaining execution (in that precedence order for nesting).
`hibernate-classloads.tsv` is exported from the existing fork JFR **after**
measurement; it adds no in-window probe. JFR wall time is not thread CPU.
`residency_ms` intersects each category with time actually on-core in the
accepted slices, including time inside mixed slices. Its conservative min/max
use the union of slices shrunk/expanded by the 1 ms clock uncertainty; the
ranges are not additive or extrapolated to uncovered time.
`covered_on_cpu_ms`, instructions and cycles charge each accepted build
slice exactly once. Slices spanning categories or within 1 ms of an uncertain
edge go whole to `mixed_or_edge`; there is no time proration. A short operation
may have no attributable counters. `samples.tsv` contains Mac native
observations only; both forks still have `hibernate-samples.tsv` (JFR caller
samples) and `fork-jit.tsv` (not caller CPU time).

For **historical** combined-profile archives only, add `--stacks` to the Windows
canary and petclinic audit commands and omit `--windows-counter-only` from the
verifier. Where recovery was attempted, replay `canary-control` without stacks
and `canary-retry --stacks` separately; a passing control never rescues a
failed retry. This mode still requires verified Windows stacks and the actual
fork's `jvm-image.tsv`. Optionally supply `--image`, `--pdb` and `--pdbutil`
together for that exact image; unmatched or aliased functions remain unknown.

First align work, then compare instructions
per covered ms, CPI and cycles per covered ns (effective GHz). Check privilege
filters and multiplexing from the actual recordings independently; a template
label is not proof of equal counter scope. Even matched paths and higher CPI
alone do not distinguish different generated code, cache/memory behavior or
core design. This diagnostic is not a throughput baseline.
