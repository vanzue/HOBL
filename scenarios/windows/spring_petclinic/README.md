# Spring PetClinic Build & Test Workload

Builds and tests the [Spring PetClinic](https://github.com/spring-projects/spring-petclinic)
Spring Boot sample app with Maven (`mvnw`), pinned to commit `1a87d298…` for reproducibility.
It runs an offline `package` then `test` and reports build time and test time — a Java /
Maven developer inner-loop benchmark.

## Test consistency (Windows and macOS)

Run the benchmark without a reachable Docker daemon. Otherwise the MySQL and
PostgreSQL integration tests can pull images and start containers even when
Maven runs offline, changing the work measured by `test_time`.

The expected Surefire summary is `Tests run: 83, Failures: 0, Errors: 0, Skipped: 4`.
Both platforms log the final summary after timing ends. A missing or unexpected
summary triggers a warning, not a failed run. Check flagged results before
comparing them with the baseline.

## What HOBL sets up (from `spring_petclinic_resources/spring_petclinic_prep.ps1`)

- winget: Microsoft OpenJDK 25.0.5.1-1 (package version `25.0.5.103`), Git
- Clones `spring-projects/spring-petclinic` @ commit
  `1a87d2987d2cb7bd4247859db286b068cad1c40c` to `<drive>\spring-petclinic`
- Pre-populates a local Maven cache so builds run fully offline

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

## Optional foreground execution (Windows)

Use `spring_petclinic:foreground=1` on a dedicated, unlocked interactive desktop.
The default (`0`) keeps the original background launch. Each foreground loop
opens one visible console, acquires focus before `clean`, and monitors focus
through `package` and `test` without trying to reacquire it. The Maven commands,
timing boundaries, JDK, repository and power settings are unchanged.

If focus is lost, the console is minimized, the session locks or disconnects,
or monitoring fails, the loop fails rather than falling back to background.
Check `foreground-<loop>.json` and `foreground-<loop>.log` in the results.
Only compare successful runs with matching workload revisions and test results.

## Notes

- The `package`/`test` phases run offline (`-o`) against the pre-populated cache.
- Default: 5 loops (build + test each loop). Works on x64 and ARM64.
