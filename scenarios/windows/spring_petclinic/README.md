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
