# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

param(
    [string]$logFile = "",
    [string]$startTime = (Get-Date).ToString("o"),
    [ValidatePattern('^[A-Za-z]$')][string]$workspaceDrive = 'E',
    [switch]$mvnwFast,
    [switch]$foreground,
    [switch]$inForegroundWindow,
    [string]$javaToolOptions = "",
    [string]$javaToolOptionsB64 = "",
    [ValidateSet('A','B','C','D')][string]$icacheArm
)

$scriptDrive = Split-Path -Qualifier $PSScriptRoot

if ($foreground -and -not $inForegroundWindow) {
    $fgExitFile = "$scriptDrive\hobl_data\spring_petclinic_fg_exit.txt"
    Set-Content -Path $fgExitFile -Value "1" -Encoding ascii
    $childArgs = @("pwsh.exe", "-NoProfile", "-File", "`"$PSCommandPath`"", "-inForegroundWindow", "-foreground", "-workspaceDrive", $workspaceDrive, "-startTime", "`"$startTime`"")
    if ($logFile) { $childArgs += @("-logFile", "`"$logFile`"") }
    if ($mvnwFast) { $childArgs += "-mvnwFast" }
    if ($icacheArm) { $childArgs += @("-icacheArm", $icacheArm) }
    if ($javaToolOptionsB64) { $childArgs += @("-javaToolOptionsB64", $javaToolOptionsB64) }
    elseif ($javaToolOptions) { $childArgs += @("-javaToolOptions", "`"$javaToolOptions`"") }
    $p = Start-Process -FilePath "conhost.exe" -ArgumentList ($childArgs -join ' ') -WindowStyle Normal -PassThru -Wait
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

. "$PSScriptRoot\spring_petclinic_volume.ps1"
$root = Set-PetClinicVolume $workspaceDrive
$javaHome = "$root\jdk"
if ($icacheArm) {
    . "$PSScriptRoot\spring_petclinic_icache.ps1"
    $javaHome = Get-PetClinicICacheJdk -Root $root -Arm $icacheArm
}
$workspace = "$root\spring-petclinic"
$repo = "$root\m2\repository"
foreach ($path in "$javaHome\bin\java.exe", "$workspace\mvnw.cmd", $repo, $env:TEMP, $env:USERPROFILE) {
    if (!(Test-Path -LiteralPath $path)) { throw " ERROR - Missing $path; re-prep the selected volume" }
}
$Env:JAVA_HOME = $javaHome
$Env:Path = "$javaHome\bin;" + $Env:Path
"Set JAVA_HOME to: $javaHome" | log

Set-Location -LiteralPath $workspace -ErrorAction Stop

$mvnwCmd = ".\mvnw.cmd"
$fastWrapperCopy = $null
if ($mvnwFast) {
    $fastWrapperSrc = Join-Path $PSScriptRoot "mvnw_fast.cmd"
    if (-not (Test-Path -LiteralPath $fastWrapperSrc)) {
        " ERROR - Missing fast Maven wrapper at: $fastWrapperSrc" | log
        Exit 1
    }
    $fastWrapperCopy = Join-Path $workspace "mvnw_fast.cmd"
    Copy-Item -LiteralPath $fastWrapperSrc -Destination $fastWrapperCopy -Force
    $mvnwCmd = ".\mvnw_fast.cmd"
    $env:__MVNW_ARG0_NAME__ = "mvnw.cmd"
    "Using fast Maven wrapper (pure-cmd cache-hit path): $fastWrapperCopy" | log
}

$prevJavaToolOptions = $env:JAVA_TOOL_OPTIONS
$setJavaToolOptions = $false
if ($javaToolOptionsB64 -and $javaToolOptionsB64.Trim()) {
    $javaToolOptions = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($javaToolOptionsB64.Trim()))
}
if ($javaToolOptions -and $javaToolOptions.Trim()) {
    $env:JAVA_TOOL_OPTIONS = $javaToolOptions.Trim()
    $setJavaToolOptions = $true
    "Set JAVA_TOOL_OPTIONS to: $($env:JAVA_TOOL_OPTIONS)" | log
}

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
        uint fgTid = (fg != IntPtr.Zero) ? GetWindowThreadProcessId(fg, out fgPid) : 0;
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

function Invoke-MavenPhase {
    param(
        [string]$MvnwPath,
        [string[]]$MavenArgs,
        [string]$OutLog,
        [string]$PhaseName
    )
    if ($foreground -and $consoleHwnd -ne [IntPtr]::Zero) {
        [void][HoblFgWindow]::FocusWindow($consoleHwnd)
    }
    & $MvnwPath @MavenArgs *> $OutLog
    return $LASTEXITCODE
}

try {
if ($icacheArm) {
    Test-PetClinicICacheOptions -JavaHome $javaHome -Arm $icacheArm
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
$mavenCleanLog = "$scriptDrive\hobl_data\spring_petclinic_maven_clean_$($logSuffix.ToLower()).log"
"-- Maven clean output: $mavenCleanLog" | log
$cleanExit = Invoke-MavenPhase -MvnwPath $mvnwCmd -MavenArgs @("-Dmaven.repo.local=$repo", "clean") -OutLog $mavenCleanLog -PhaseName "clean"
check($cleanExit)
"-- spring_petclinic clean completed" | log

# ============================================================================
# Build phase (timed)
# ============================================================================
"-- spring_petclinic build started" | log
Write-RunPhaseMarker "phase.run_prep.end"
Write-RunPhaseMarker "phase.run_build.start"

$mavenBuildLog = "$scriptDrive\hobl_data\spring_petclinic_maven_build_$($logSuffix.ToLower()).log"
"-- Maven build output: $mavenBuildLog" | log

$buildExit = 0
$buildDuration = Measure-Command {
    $buildExit = Invoke-MavenPhase -MvnwPath $mvnwCmd -MavenArgs @("-o", "-Dmaven.repo.local=$repo", "-DskipTests", "package") -OutLog $mavenBuildLog -PhaseName "build"
}
if ($buildExit -ne 0) {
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

$mavenTestLog = "$scriptDrive\hobl_data\spring_petclinic_maven_test_$($logSuffix.ToLower()).log"
"-- Maven test output: $mavenTestLog" | log

$testExit = 0
$testDuration = Measure-Command {
    $testExit = Invoke-MavenPhase -MvnwPath $mvnwCmd -MavenArgs @("-o", "-Dmaven.repo.local=$repo", "test") -OutLog $mavenTestLog -PhaseName "test"
}
if ($testExit -ne 0) {
    " ERROR - Offline test failed. See $mavenTestLog for Maven output. Ensure prep completed online and populated $repo" | log
    Exit 1
}
} finally {
    if ($fastWrapperCopy -and (Test-Path -LiteralPath $fastWrapperCopy)) {
        Remove-Item -LiteralPath $fastWrapperCopy -Force -ErrorAction SilentlyContinue
    }
    Remove-Item Env:__MVNW_ARG0_NAME__ -ErrorAction SilentlyContinue
    if ($setJavaToolOptions) {
        if ($null -ne $prevJavaToolOptions) {
            $env:JAVA_TOOL_OPTIONS = $prevJavaToolOptions
        } else {
            Remove-Item Env:JAVA_TOOL_OPTIONS -ErrorAction SilentlyContinue
        }
    }
}
Write-RunPhaseMarker "phase.run_test.end"
Write-RunPhaseMarker "phase.run_results.start"

if ($icacheArm) {
    Save-PetClinicICacheEvidence -Arm $icacheArm -JavaHome $javaHome -Options $javaToolOptions `
        -OutputDir (Split-Path $logFile -Parent) -BuildLog $mavenBuildLog -TestLog $mavenTestLog `
        -BuildSeconds $buildTime -TestSeconds $testTime
}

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