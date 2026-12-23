@echo off
rem Lab only: the harness verifies the pinned wrapper and its properties before each loop.
rem Resolve only the pre-populated Maven 3.10.2 cache. Do not fetch or modify any distribution.
setlocal EnableExtensions DisableDelayedExpansion
if defined MVNW_REPOURL exit /b 91
if defined MVNW_VERBOSE exit /b 92
if not defined MAVEN_USER_HOME exit /b 93
set "cached=%MAVEN_USER_HOME%\wrapper\dists\apache-maven-3.10.2\029671b4cede4cdd1ecdf50317a87c5a891b68e78ab1d012b4086b815835387d\bin\mvn.cmd"
if not exist "%cached%" exit /b 94
set "MVNW_USERNAME="
set "MVNW_PASSWORD="
echo PETCLINIC WRAPPER CACHE HIT 3.10.2
"%cached%" %*
