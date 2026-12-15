# Run manually with pwsh on an unlocked Windows test desktop. Only the test's
# own console is minimized. Optionally pass a JDK 25 java.exe to exercise JFR.
param([string]$TraceJava)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$root = Join-Path ([IO.Path]::GetTempPath()) "petclinic-fg-$([guid]::NewGuid())"
$drive = 90..68 | ForEach-Object { "$([char]$_):" } |
    Where-Object { [Environment]::GetLogicalDrives() -notcontains "$_\" } | Select-Object -First 1
if (!$drive) { throw ' ERROR - No unused drive letter for the test workspace' }
$mapped = $false
try {
    $data = "$root\hobl_data"
    $volume = "$root\hobl-petclinic-volume"
    $work = "$volume\spring-petclinic"
    $bin = "$root\hobl_bin\test resources"
    New-Item -ItemType Directory -Path $data, $bin, $work, "$volume\jdk\bin", "$volume\home",
        "$volume\m2\repository", "$volume\tmp" -Force | Out-Null
    New-Item -ItemType File -Path "$volume\.hobl-petclinic-v1", "$volume\jdk\bin\java.exe" | Out-Null
    $resources = "$PSScriptRoot\..\spring_petclinic_resources"
    foreach ($name in 'spring_petclinic_volume.ps1', 'spring_petclinic_run.ps1',
                      'spring_petclinic_foreground.ps1', 'PetClinicForeground.cs', 'concurrency.jfc') {
        Copy-Item -LiteralPath "$resources\$name" -Destination $bin
    }
    @'
@echo off
echo %* >> "%~dp0phases.log"
set "args=%*"
if "%args:~-7%"=="package" if exist "%~dp0fail" exit /b 17
if "%args:~-4%"=="test" if exist "%~dp0lose" pwsh.exe -NoProfile -File "%~dp0lose.ps1"
if not defined HOBL_TEST_JAVA exit /b 0
if "%args:~-5%"=="clean" exit /b 0
"%HOBL_TEST_JAVA%" -version || exit /b 1
if "%args:~-4%"=="test" if not exist "%~dp0missing" "%HOBL_TEST_JAVA%" -version || exit /b 1
exit /b 0
'@ | Set-Content -LiteralPath "$work\mvnw.cmd" -Encoding ascii
    @'
$ErrorActionPreference = 'Stop'
Add-Type -Name OwnConsole -Namespace Test -MemberDefinition @"
[DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow();
[DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr hwnd, int command);
[DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hwnd);
"@
$window = [Test.OwnConsole]::GetConsoleWindow()
[void][Test.OwnConsole]::ShowWindowAsync($window, 6)
Start-Sleep -Milliseconds 250
if (![Test.OwnConsole]::IsIconic($window)) { throw " ERROR - Test did not minimize its console: $window" }
Write-Output "Minimized $window"
[void][Test.OwnConsole]::ShowWindowAsync($window, 9)
Start-Sleep -Milliseconds 250
'@ | Set-Content -LiteralPath "$work\lose.ps1"

    subst.exe $drive $root
    if ($LASTEXITCODE) { throw " ERROR - Cannot mount temporary test drive $drive" }
    $mapped = $true
    $argsForRun = @('-startTime', (Get-Date).ToString('o'), '-workspaceDrive', $drive[0],
        '-expectedFileSystem', [IO.DriveInfo]::new("$drive\").DriveFormat)
    $control = "$drive\hobl_bin\test resources\spring_petclinic_run.ps1"
    & pwsh.exe -NoProfile -File $control @argsForRun | Out-Null
    if ($LASTEXITCODE -or !(Test-Path -LiteralPath "$data\spring_petclinic_results.csv")) {
        throw ' ERROR - Unmonitored control failed'
    }
    $commands = Get-Content -LiteralPath "$work\phases.log" -Raw
    Remove-Item -LiteralPath "$work\phases.log", "$data\spring_petclinic_results.csv"
    $runner = "$drive\hobl_bin\test resources\spring_petclinic_foreground.ps1"
    & pwsh.exe -NoProfile -File $runner -loop 1 @argsForRun
    if ($LASTEXITCODE) { throw " ERROR - Expected a valid real console run" }
    $receipt = Get-Content -LiteralPath "$data\foreground-1.json" -Raw | ConvertFrom-Json
    if (!$receipt.valid -or !$receipt.monitor.Completed -or $receipt.monitor.FocusLossCount -ne 0 -or
        ($receipt.monitor.HeldPhases -join ',') -ne 'clean,build,test' -or
        !(Test-Path -LiteralPath "$data\spring_petclinic_results.csv") -or
        (Get-Content -LiteralPath "$work\phases.log" -Raw) -ne $commands) {
        throw ' ERROR - Missing clean/build/test or invalid foreground receipt'
    }
    $trace = Get-Content -LiteralPath "$data\result_time.trace" -Raw
    Remove-Item -LiteralPath "$data\spring_petclinic_results.csv"
    foreach ($case in 'lose', 'fail') {
        New-Item -ItemType File -Path "$work\$case" | Out-Null
        $lines = & pwsh.exe -NoProfile -File $runner -loop 2 @argsForRun 2>&1
        if (!$LASTEXITCODE) {
            $detail = Get-Content -Path "$data\spring_petclinic_maven_test_*.log", "$work\phases.log"
            throw " ERROR - Runner silently accepted ${case}: $lines; workload: $detail"
        }
        $result = Get-Content -LiteralPath "$data\foreground-2.json" -Raw | ConvertFrom-Json
        if ($result.valid -or ($case -eq 'lose' -and ($result.monitor.FocusLossCount -lt 1 -or
            $result.monitor.LossPhase -ne 'test')) -or ($case -eq 'fail' -and $result.error -notmatch 'exited') -or
            (Test-Path -LiteralPath "$data\spring_petclinic_results.csv") -or
            (Get-Content -LiteralPath "$data\result_time.trace" -Raw) -ne $trace) {
            throw " ERROR - Unexpected result for ${case}: $lines"
        }
        Write-Host "Rejected ${case}: $($result | ConvertTo-Json -Compress)"
        Remove-Item -LiteralPath "$work\$case"
    }
    if ($TraceJava) {
        $env:HOBL_TEST_JAVA = (Get-Item -LiteralPath $TraceJava).FullName
        $reports = New-Item -ItemType Directory -Path "$work\target\surefire-reports" -Force
        '<testsuite><testcase classname="A" name="B"/><testcase classname="A" name="C"><skipped/></testcase></testsuite>' |
            Set-Content -LiteralPath "$reports\TEST-A.xml"
        & pwsh.exe -NoProfile -File $runner -loop 3 -concurrencyTrace 1 @argsForRun
        if ($LASTEXITCODE) { throw ' ERROR - Diagnostic console failed' }
        $id = (Get-Content -LiteralPath "$data\foreground-3.json" -Raw | ConvertFrom-Json).run_id
        $dir = "$data\concurrency-3-$id"
        $markers = Import-Csv -LiteralPath "$dir\phases.csv"
        $cases = Import-Csv -LiteralPath "$dir\test-cases.csv"
        if (@(Get-ChildItem -LiteralPath $dir -Filter '*.jfr').Count -ne 3 -or
            $markers[0].marker -ne "trace.3-$id" -or $markers.marker -notcontains 'phase.run_test.end' -or
            ($cases.skipped -join ',') -ne 'False,True') {
            throw ' ERROR - Incomplete JFR, phase or test evidence'
        }
        New-Item -ItemType File -Path "$work\missing" | Out-Null
        $null = & pwsh.exe -NoProfile -File $runner -loop 4 -concurrencyTrace 1 @argsForRun 2>&1
        if (!$LASTEXITCODE -or (Get-Content -LiteralPath "$data\foreground-4.json" -Raw |
                ConvertFrom-Json).error -notmatch 'Missing Maven or Surefire JFR') {
            throw ' ERROR - Did not reject missing test fork recording'
        }
    }
} finally {
    if ($TraceJava) { Remove-Item Env:HOBL_TEST_JAVA -ErrorAction SilentlyContinue }
    if ($mapped) { subst.exe $drive /D }
    if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force }
}
