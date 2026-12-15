# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

param(
    [string]$logFile = "",
    [string]$startTime = (Get-Date).ToString("o"),
    [ValidatePattern('^$|^[A-Za-z]$')][string]$workspaceDrive = "",
    [string]$expectedVolumeId = "",
    [ValidateSet('','NTFS','ReFS')][string]$expectedFileSystem = "",
    [bool]$foreground = $true,
    [switch]$inForegroundWindow
)

$scriptDrive = Split-Path -Qualifier $PSScriptRoot

if ($foreground -and -not $inForegroundWindow) {
    $fgExitFile = "$scriptDrive\hobl_data\spring_petclinic_fg_exit.txt"
    Set-Content -Path $fgExitFile -Value "1" -Encoding ascii
    $childArgs = @("pwsh.exe", "-NoProfile", "-File", "`"$PSCommandPath`"", "-inForegroundWindow", "-foreground:`$true", "-startTime", "`"$startTime`"")
    if ($logFile) { $childArgs += @("-logFile", "`"$logFile`"") }
    if ($workspaceDrive) { $childArgs += @("-workspaceDrive", $workspaceDrive) }
    if ($expectedVolumeId) { $childArgs += @("-expectedVolumeId", $expectedVolumeId) }
    if ($expectedFileSystem) { $childArgs += @("-expectedFileSystem", $expectedFileSystem) }
    [void](Start-Process -FilePath "conhost.exe" -ArgumentList ($childArgs -join ' ') -WindowStyle Normal -PassThru -Wait)
    $innerExit = 1
    if (Test-Path -LiteralPath $fgExitFile) {
        $rawExit = (Get-Content -LiteralPath $fgExitFile -Raw).Trim()
        if ($rawExit -match '^\d+$') { $innerExit = [int]$rawExit }
        Remove-Item -LiteralPath $fgExitFile -Force -ErrorAction SilentlyContinue
    }
    $innerLog = if ($logFile) { $logFile } else { "$scriptDrive\hobl_data\spring_petclinic_run.log" }
    $innerLogGlob = $innerLog -replace "\.log$", "_*.log"
    $actualLog = Get-ChildItem -Path $innerLogGlob -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($actualLog) { Get-Content -LiteralPath $actualLog.FullName | ForEach-Object { Write-Host $_ } }
    Exit $innerExit
}

if (-not (Test-Path "$scriptDrive\hobl_data")) {
    Write-Host " ERROR - Required directory not found: $scriptDrive\hobl_data" -ForegroundColor Red
    Exit 1
}
if (-not (Test-Path "$scriptDrive\hobl_bin")) {
    Write-Host " ERROR - Required directory not found: $scriptDrive\hobl_bin" -ForegroundColor Red
    Exit 1
}

$timeTraceFile = "$scriptDrive\hobl_data\result_time.trace"

if (-not $logFile) { $logFile = "$scriptDrive\hobl_data\spring_petclinic_run.log" }

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# 9F0F6E2E-8D06-4D2F-B8F5-6F1F2D5A1C01 is a custom provider we use to emit phase markers from the scenario script (optional, may not be present)
if (-not ('HoblRunPhaseProvider' -as [type])) {
    Add-Type -TypeDefinition @"
using System.Diagnostics.Tracing;

[EventSource(Name = "HOBL-Scenario-Phases", Guid = "9f0f6e2e-8d06-4d2f-b8f5-6f1f2d5a1c01")]
public sealed class HoblRunPhaseProvider : EventSource
{
    public static readonly HoblRunPhaseProvider Log = new HoblRunPhaseProvider();

    [Event(1, Level = EventLevel.Informational)]
    public void Phase(string marker, string scenario)
    {
        WriteEvent(1, marker, scenario);
    }
}
"@
}

function Write-RunPhaseMarker {
    param([string]$Marker)

    try {
        [HoblRunPhaseProvider]::Log.Phase($Marker, "spring_petclinic")
    } catch {
    }
}

# Determine processor architecture for log file naming
$osInfo = Get-CimInstance Win32_OperatingSystem
$arch = $osInfo.OSArchitecture
$processorArch = $env:PROCESSOR_ARCHITECTURE

if ($arch -eq "64-bit" -and $processorArch -eq "AMD64") {
    $logSuffix = "x64"
} elseif ($arch -match "ARM" -or $processorArch -match "ARM") {
    $logSuffix = "ARM64"
} else {
    Write-Host " ERROR - Unsupported architecture: $arch (Processor: $processorArch)" -ForegroundColor Red
    Exit 1
}

# Update log file name to include architecture
$logFile = $logFile -replace "\.log$", "_$($logSuffix.ToLower()).log"

function log {
    [CmdletBinding()] Param([Parameter(ValueFromPipeline)] $msg)
    process {
        if ($msg -Match " ERROR - ") {
            Write-Host $msg -ForegroundColor Red
        } else {
            Write-Host $msg
        }
        Add-Content -Path $logFile -encoding utf8 "$msg"
    }
}

function check {
    param($code)
    if ($code -ne 0) {
        " ERROR - Last command failed." | log
        Exit 1
    }
}

Set-Content -Path $logFile -encoding utf8 "-- spring_petclinic_run started ($logSuffix version)"
Write-RunPhaseMarker "phase.run_prep.start"

$Env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")

$workspace = "$scriptDrive\spring-petclinic"
$repo = "$scriptDrive\temp\m2-spring-petclinic"

if ($workspaceDrive) {
    . "$PSScriptRoot\spring_petclinic_volume.ps1"
    $root = Set-PetClinicVolume $workspaceDrive -ExpectedVolumeId $expectedVolumeId -ExpectedFileSystem $expectedFileSystem
    $javaHome = "$root\jdk"
    $workspace = "$root\spring-petclinic"
    $repo = "$root\m2\repository"
    foreach ($path in "$javaHome\bin\java.exe", "$workspace\mvnw.cmd", $repo, $env:TEMP, $env:USERPROFILE) {
        if (!(Test-Path -LiteralPath $path)) { throw " ERROR - Missing $path; re-prep the selected volume" }
    }
    $Env:JAVA_HOME = $javaHome
    $Env:Path = "$javaHome\bin;" + $Env:Path
    "Set JAVA_HOME to: $javaHome" | log
} else {
    $jdkVersion = "25.0.5.103"
    $javaHome = Get-ItemPropertyValue -Path "HKLM:\SOFTWARE\Microsoft\JDK\$jdkVersion\hotspot\MSI" -Name Path -ErrorAction SilentlyContinue

    if ($javaHome -and (Test-Path "$javaHome\bin\java.exe")) {
        $Env:JAVA_HOME = $javaHome
        # Refresh PATH to include new Java
        $Env:Path = "$Env:JAVA_HOME\bin;" + $Env:Path
        "Set JAVA_HOME to: $javaHome" | log
    } else {
        " ERROR - Could not find Microsoft OpenJDK $jdkVersion. Re-run prep." | log
        Exit 1
    }
}

Set-Location -LiteralPath $workspace -ErrorAction Stop

$consoleHwnd = [IntPtr]::Zero
if ($foreground) {
    if (-not ('HoblFgWindow' -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public static class HoblFgWindow {
    [DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow();
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);

    public static bool FocusWindow(IntPtr hwnd) {
        if (hwnd == IntPtr.Zero) return false;
        ShowWindow(hwnd, 9);
        ShowWindow(hwnd, 5);
        IntPtr fg = GetForegroundWindow();
        uint fgPid = 0;
        uint fgTid = fg != IntPtr.Zero ? GetWindowThreadProcessId(fg, out fgPid) : 0;
        uint curTid = GetCurrentThreadId();
        keybd_event(0x12, 0, 0, UIntPtr.Zero);
        keybd_event(0x12, 0, 2, UIntPtr.Zero);
        if (fgTid != 0 && fgTid != curTid) AttachThreadInput(curTid, fgTid, true);
        BringWindowToTop(hwnd);
        SetForegroundWindow(hwnd);
        if (fgTid != 0 && fgTid != curTid) AttachThreadInput(curTid, fgTid, false);
        return GetForegroundWindow() == hwnd;
    }
}
"@
    }
    $consoleHwnd = [HoblFgWindow]::GetConsoleWindow()
    $focused = [HoblFgWindow]::FocusWindow($consoleHwnd)
    $fgNow = [HoblFgWindow]::GetForegroundWindow()
    "Foreground conhost window active: HWND=0x$($consoleHwnd.ToInt64().ToString('X')) focused=$focused fgNow=0x$($fgNow.ToInt64().ToString('X'))" | log
}

function Assert-ForegroundFocus {
    param([string]$PhaseName)
    if ($foreground -and $consoleHwnd -ne [IntPtr]::Zero) {
        $focused = [HoblFgWindow]::FocusWindow($consoleHwnd)
        "-- Foreground [$PhaseName]: HWND=0x$($consoleHwnd.ToInt64().ToString('X')) focused=$focused" | log
    }
}

# ============================================================================
# Clean phase (not timed)
# ============================================================================
# Redirect Maven output to a per-phase log under hobl_data so it is preserved
# in the results share. Without redirection, stdout goes only to the RPC
# buffer and is lost on RPC timeout. Build/test phases below are wrapped in
# Measure-Command which DISCARDS stdout entirely, so file redirection is the
# only way to capture their output.
"-- spring_petclinic clean started" | log
Assert-ForegroundFocus "clean"
$mavenCleanLog = "$scriptDrive\hobl_data\spring_petclinic_maven_clean_$($logSuffix.ToLower()).log"
"-- Maven clean output: $mavenCleanLog" | log
.\mvnw.cmd "-Dmaven.repo.local=$repo" clean *> $mavenCleanLog
check($lastexitcode)
"-- spring_petclinic clean completed" | log

# ============================================================================
# Build phase (timed)
# ============================================================================
"-- spring_petclinic build started" | log
Assert-ForegroundFocus "build"
Write-RunPhaseMarker "phase.run_prep.end"
Write-RunPhaseMarker "phase.run_build.start"

$mavenBuildLog = "$scriptDrive\hobl_data\spring_petclinic_maven_build_$($logSuffix.ToLower()).log"
"-- Maven build output: $mavenBuildLog" | log

$buildDuration = Measure-Command {
    .\mvnw.cmd -o "-Dmaven.repo.local=$repo" "-DskipTests" package *> $mavenBuildLog
}
if ($LASTEXITCODE -ne 0) {
    " ERROR - Offline build failed. See $mavenBuildLog for Maven output. Ensure prep completed online and populated $repo" | log
    Exit 1
}

$buildTime = [math]::Round($buildDuration.TotalSeconds, 2)
"-- spring_petclinic build completed in ${buildTime}s" | log
Write-RunPhaseMarker "phase.run_build.end"
Write-RunPhaseMarker "phase.run_test.start"

# ============================================================================
# Test phase (timed)
# ============================================================================
"-- spring_petclinic test started" | log
Assert-ForegroundFocus "test"

$mavenTestLog = "$scriptDrive\hobl_data\spring_petclinic_maven_test_$($logSuffix.ToLower()).log"
"-- Maven test output: $mavenTestLog" | log

$testDuration = Measure-Command {
    .\mvnw.cmd -o "-Dmaven.repo.local=$repo" test *> $mavenTestLog
}
if ($LASTEXITCODE -ne 0) {
    " ERROR - Offline test failed. See $mavenTestLog for Maven output. Ensure prep completed online and populated $repo" | log
    Exit 1
}
Write-RunPhaseMarker "phase.run_test.end"
Write-RunPhaseMarker "phase.run_results.start"

$testTime = [math]::Round($testDuration.TotalSeconds, 2)
"-- spring_petclinic test completed in ${testTime}s" | log

# ============================================================================
# Calculate scenario_runtime and save metrics
# ============================================================================
$scenarioRuntime = [math]::Round($buildTime + $testTime, 2)

"" | log
"========================================" | log
"Spring Pet Clinic Metrics Summary" | log
"========================================" | log
"Build Time:       ${buildTime}s" | log
"Test Time:        ${testTime}s" | log
"Architecture:     $logSuffix" | log
"Scenario Runtime: ${scenarioRuntime}s" | log
"========================================" | log

# Write metrics CSV file (key,value format - HOBL convention)
$outputDir = Split-Path $logFile -Parent
$resultsFile = Join-Path $outputDir "spring_petclinic_results.csv"
$metricsContent = @(
    "scenario_runtime,$scenarioRuntime"
    "build_time,$buildTime"
    "test_time,$testTime"
    "architecture,$logSuffix"
)
$metricsContent | Set-Content $resultsFile -Encoding UTF8
"Metrics saved to: $resultsFile" | log

"-- spring_petclinic_run completed ($logSuffix version)" | log

$elapsedTime = ((Get-Date) - [DateTime]$startTime).TotalSeconds
# Append to .trace files for timeline correlation (key,value format)
if (-not (Test-Path $timeTraceFile)) {
    "Creating trace file with header: $timeTraceFile" | log
    Set-Content -Path $timeTraceFile -Value "Timestamp,build_time, test_time, total_time" -Encoding UTF8
}

$traceContent = @"
$elapsedTime,$buildTime,$testTime,$scenarioRuntime
"@
"Appending time info to trace file: $timeTraceFile" | log  
Add-Content -Path $timeTraceFile -Value $traceContent -Encoding UTF8

Write-RunPhaseMarker "phase.run_results.end"

if ($inForegroundWindow) {
    Set-Content -Path "$scriptDrive\hobl_data\spring_petclinic_fg_exit.txt" -Value "0" -Encoding ascii
}

Exit 0