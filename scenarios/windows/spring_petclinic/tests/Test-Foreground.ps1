# Run manually with pwsh on an unlocked Windows test desktop. Only the test's
# own console is minimized. No installed JDK, Maven cache or HOBL drive is used.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$root = Join-Path ([IO.Path]::GetTempPath()) "petclinic-fg-$([guid]::NewGuid())"
$drive = 90..68 | ForEach-Object { "$([char]$_):" } |
    Where-Object { [Environment]::GetLogicalDrives() -notcontains "$_\" } | Select-Object -First 1
if (!$drive) { throw ' ERROR - No unused drive letter for the test workspace' }
$mapped = $false
try {
    $data = "$root\hobl_data"
    $work = "$root\spring-petclinic"
    $bin = "$root\hobl_bin\test resources"
    New-Item -ItemType Directory -Path $data, $bin, $work -Force | Out-Null
    $resources = "$PSScriptRoot\..\spring_petclinic_resources"
    foreach ($name in 'spring_petclinic_foreground.ps1', 'PetClinicForeground.cs') {
        Copy-Item -LiteralPath "$resources\$name" -Destination $bin
    }
    # Replace only the machine-specific checkout/JDK lookup in the test copy.
    $script = [IO.File]::ReadAllText("$resources\spring_petclinic_run.ps1")
    $begin = $script.IndexOf('$jdkVersion = ')
    $end = $script.IndexOf('# Clean phase (not timed)')
    if ($begin -lt 0 -or $end -le $begin) { throw 'Cannot locate the workload setup block' }
    $stub = 'Set-Location -LiteralPath "$scriptDrive\spring-petclinic" -ErrorAction Stop'
    [IO.File]::WriteAllText("$bin\spring_petclinic_run.ps1", $script.Substring(0,$begin) + $stub + "`n" + $script.Substring($end))
    @'
@echo off
echo %* >> "%~dp0phases.log"
set "args=%*"
if "%args:~-7%"=="package" if exist "%~dp0fail" exit /b 17
if "%args:~-4%"=="test" if exist "%~dp0lose" pwsh.exe -NoProfile -File "%~dp0lose.ps1"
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
    $argsForRun = @('-startTime', (Get-Date).ToString('o'))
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
} finally {
    if ($mapped) { subst.exe $drive /D }
    if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force }
}
