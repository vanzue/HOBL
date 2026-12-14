# Spring PetClinic Build & Test Workload

Builds and tests the [Spring PetClinic](https://github.com/spring-projects/spring-petclinic)
Spring Boot sample app with Maven (`mvnw`), pinned to commit `1a87d298…` for reproducibility.
It runs an offline `package` then `test` and reports build time and test time — a Java /
Maven developer inner-loop benchmark.

## What HOBL sets up (from `spring_petclinic_resources/spring_petclinic_prep.ps1`)

- winget: Microsoft OpenJDK 25, Git
- Clones `spring-projects/spring-petclinic` @ commit
  `1a87d2987d2cb7bd4247859db286b068cad1c40c` to `<drive>\hobl-petclinic-volume\spring-petclinic`
- Pre-populates a local Maven cache so builds run fully offline

## Select a workload volume on Windows

Without a parameter, HOBL uses the DUT's `E:` drive for the checkout,
`target`, staged JDK, Maven wrapper and dependency cache, user home and temp
under `E:\hobl-petclinic-volume`. To override it, set
`spring_petclinic:workspace_drive=D` (or `D:`). The selected drive must be
a ready local fixed volume; there is no fallback, creation, or formatting.
Prep runs once per drive letter. HOBL logs and results remain
on the original HOBL drive. macOS does not take this parameter.

### Windows ARM64 I-cache comparison

Select one `spring_petclinic:icache_arm` per plan. Omit it for the normal workload.
Use the same volume, wrapper, loop count and power settings for every arm.
All four arms require a foreground console, even if the profile omits `foreground`
or sets it to `false`. Other runs opt in with `spring_petclinic:foreground=true`.
Use an unlocked interactive desktop. Before `clean`, `package` and `test`, the
runner retries foreground acquisition outside the timer. A failed acquisition,
monitor failure or focus switch during Maven fails the run rather than publishing
a background measurement. Check `Foreground conhost:` in `hobl.log` for
`focused=True` and `held=True` for each phase (`package` is logged as `build`).

| Arm | JDK under the volume root | `BatchNMethodICacheFlushes` |
|---|---|---|
| A | `jdk` (Microsoft 25+36-LTS, unchanged) | Not present |
| B | `jdk-original` (unmodified local 25+36) | Not present |
| C | `jdk-batch` (experimental local 25+36) | Off |
| D | Same `jdk-batch` | On |

Stage `jdk-original.zip` and `jdk-batch.zip` in `petclinic-jdks` **beside** the
host HOBL checkout, not in Git. Each archive starts at the JDK root (`bin`, `lib`,
etc.). The DUT checks the pinned archive before extraction and the selected
`jvm.dll` on every run. Existing unrelated directories are never overwritten.
Leave `java_tool_options` empty: each arm uses C1 level 1, two compiler threads,
Serial GC and unlocked diagnostic options. Each `icache-<arm>-<id>` result
directory records JVM identity, options, timings, test cases and JaCoCo data.

### Reference benchmark (1 December 2026)

Historical full-volume baseline, not a run of this change. Means in seconds
over five retained rounds per placement, without method probes. `clean` is
excluded; `package -DskipTests` and the separate `test` command run offline.

| Placement | Package | Test | Total |
|---|---:|---:|---:|
| Windows ReFS | 6.958 | 15.770 | 22.728 |
| macOS APFS | 2.862 | 7.115 | 9.977 |
| Windows NTFS (reference) | 7.702 | 16.724 | 24.426 |
| Windows ReFS minus macOS APFS | 4.096 | 8.655 | 12.751 |

These are platform/placement comparisons, not an isolated filesystem speedup.
[Per-round CSV](https://github.com/vanzue/java-windows-performance/blob/499bad13d950c9016c3bbb8a9e32560f1107e3b4/results/2026-12-01-petclinic-full-volume/baseline.csv)
and [methodology](https://github.com/vanzue/java-windows-performance/blob/499bad13d950c9016c3bbb8a9e32560f1107e3b4/docs/investigations/2026-12-01-petclinic-full-volume.md).

## Run it standalone (Windows)

```powershell
winget install --id Microsoft.OpenJDK.25 --source winget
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
