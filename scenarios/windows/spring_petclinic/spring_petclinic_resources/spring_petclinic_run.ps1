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
    [ValidateRange('NonNegative')][int]$defaultJvmLoop = 0,
    [ValidateSet('A','B','C','D')][string]$icacheArm
)

$scriptDrive = Split-Path -Qualifier $PSScriptRoot

if ($defaultJvmLoop) {
    if ($icacheArm -or $javaToolOptions -or $javaToolOptionsB64) {
        throw " ERROR - Default JVM runs cannot select an I-cache arm or supply JVM options"
    }
    $mvnwFast = $true
    $ErrorActionPreference = 'Stop'
}
if ($icacheArm -or $defaultJvmLoop) { $foreground = $true }
if ($foreground -and -not $inForegroundWindow) {
    $fgExitFile = "$scriptDrive\hobl_data\spring_petclinic_fg_exit.txt"
    Set-Content -Path $fgExitFile -Value "1" -Encoding ascii -ErrorAction Stop
    $childArgs = @("pwsh.exe", "-NoProfile", "-File", "`"$PSCommandPath`"", "-inForegroundWindow", "-foreground", "-workspaceDrive", $workspaceDrive, "-startTime", "`"$startTime`"")
    if ($logFile) { $childArgs += @("-logFile", "`"$logFile`"") }
    if ($mvnwFast) { $childArgs += "-mvnwFast" }
    if ($defaultJvmLoop) { $childArgs += @("-defaultJvmLoop", $defaultJvmLoop) }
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

Set-Content -Path $logFile -encoding utf8 "-- spring_petclinic_run started ($logSuffix version)"
Write-RunPhaseMarker "phase.run_prep.start"

$Env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")

. "$PSScriptRoot\spring_petclinic_volume.ps1"
$root = if ($defaultJvmLoop) { Set-PetClinicVolume $workspaceDrive -DefaultJvm } else { Set-PetClinicVolume $workspaceDrive }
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

$cleanArgs = @("-Dmaven.repo.local=$repo", "clean")
if ($defaultJvmLoop) {
    if (!(Test-PetClinicDefaultJdk $javaHome)) {
        " ERROR - Re-prep $workspaceDrive with the official Microsoft OpenJDK 25+36-LTS ARM64 JVM" | log
        Exit 1
    }
    $revision = git rev-parse HEAD
    if ($LASTEXITCODE -or $revision -ne '1a87d2987d2cb7bd4247859db286b068cad1c40c') {
        " ERROR - Wrong PetClinic revision: $revision. Re-prep the selected volume." | log
        Exit 1
    }
    $changes = git status --porcelain --untracked-files=all --ignored -- . ':(exclude)target'
    if ($LASTEXITCODE -or $changes) {
        " ERROR - Modified PetClinic checkout or extra files (including .mvn settings) at $workspace" | log
        Exit 1
    }
    $roundDir = Join-Path (Split-Path $logFile -Parent) "default-jvm-$defaultJvmLoop"
    New-Item -Path $roundDir -ItemType Directory | Out-Null
    $hash = (Get-FileHash -LiteralPath "$javaHome\bin\server\jvm.dll").Hash
    $fs = [IO.DriveInfo]::new("${workspaceDrive}:\").DriveFormat
    "source_commit=$revision`njvm_sha256=$hash`nworkspace=$workspace`nfilesystem=$fs" | Set-Content "$roundDir\workload.txt"
    $cleanArgs = @('-V') + $cleanArgs
    "Default JVM loop $defaultJvmLoop`: $revision, $javaHome, $fs, $roundDir" | log
}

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

if ($foreground -and -not ('HoblFgWindow' -as [type])) {
    Add-Type -ErrorAction Stop -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Threading;

public sealed class HoblFgWindow {
    [DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow();
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool ShowWindowAsync(IntPtr hwnd, int command);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hwnd);

    public static bool Focused(IntPtr hwnd) =>
        hwnd != IntPtr.Zero && GetForegroundWindow() == hwnd && IsWindowVisible(hwnd) && !IsIconic(hwnd);

    public static bool Acquire(IntPtr hwnd) {
        if (hwnd == IntPtr.Zero) return false;
        for (int i = 0; i < 20; i++) {
            if (!Focused(hwnd)) {
                if (!IsWindowVisible(hwnd) || IsIconic(hwnd)) ShowWindowAsync(hwnd, 9); // SW_RESTORE
                SetForegroundWindow(hwnd);
            }
            Thread.Sleep(100);
            if (Focused(hwnd)) return true;
        }
        return false;
    }

    // Maven blocks the PowerShell thread. Receive foreground changes on a separate
    // message queue so a switch away and back still invalidates the measurement.
    [StructLayout(LayoutKind.Sequential)]
    struct Msg {
        public IntPtr hwnd;
        public uint message;
        public IntPtr wParam, lParam;
        public uint time;
        public int x, y;
        public uint reserved;
    }
    delegate void WinEventProc(IntPtr hook, uint evt, IntPtr window, int obj, int child, uint thread, uint time);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] static extern IntPtr SetWinEventHook(uint first, uint last, IntPtr module, WinEventProc proc, uint pid, uint tid, uint flags);
    [DllImport("user32.dll")] static extern bool UnhookWinEvent(IntPtr hook);
    [DllImport("user32.dll")] static extern int GetMessageW(out Msg msg, IntPtr hwnd, uint first, uint last);
    [DllImport("user32.dll")] static extern bool PostThreadMessageW(uint tid, uint message, IntPtr wParam, IntPtr lParam);

    readonly IntPtr target;
    readonly Thread worker;
    readonly ManualResetEventSlim ready = new ManualResetEventSlim();
    uint threadId;
    bool watching, lost;

    public HoblFgWindow(IntPtr hwnd) {
        target = hwnd;
        worker = new Thread(Watch) { IsBackground = true };
    }

    void Watch() {
        const uint EVENT_SYSTEM_FOREGROUND = 3;
        threadId = GetCurrentThreadId();
        WinEventProc changed = (h, e, window, obj, child, tid, time) => { if (window != target) lost = true; };
        IntPtr hook = SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, IntPtr.Zero, changed, 0, 0, 0);
        watching = hook != IntPtr.Zero;
        ready.Set();
        if (!watching) return;
        int result;
        do { result = GetMessageW(out _, IntPtr.Zero, 0, 0); } while (result > 0);
        if (!UnhookWinEvent(hook) || result < 0) lost = true;
        GC.KeepAlive(changed);
    }

    public bool Start() {
        worker.Start();
        if (!ready.Wait(5000) || !watching) return false;
        if (Focused(target)) return true;
        Finish();
        return false;
    }

    public bool Finish() {
        bool focused = Focused(target);
        const uint WM_QUIT = 0x12;
        return watching && PostThreadMessageW(threadId, WM_QUIT, IntPtr.Zero, IntPtr.Zero)
            && worker.Join(5000) && !lost && focused;
    }
}
"@
}

function Invoke-MavenPhase {
    param(
        [string]$MvnwPath,
        [string[]]$MavenArgs,
        [string]$OutLog,
        [string]$PhaseName
    )
    if ($foreground) {
        $hwnd = [HoblFgWindow]::GetConsoleWindow()
        $monitor = [HoblFgWindow]::new($hwnd)
        if (-not [HoblFgWindow]::Acquire($hwnd) -or -not $monitor.Start()) {
            " ERROR - Cannot establish monitored foreground for $PhaseName (console=$hwnd foreground=$([HoblFgWindow]::GetForegroundWindow())). Check the interactive desktop." | log
            Exit 1
        }
    }
    try {
        if ($foreground) { "Foreground conhost: phase=$PhaseName HWND=$hwnd focused=True" | log }
        if ($PhaseName -ne 'clean') { Write-RunPhaseMarker "phase.run_$PhaseName.start" }
        $duration = Measure-Command {
            & $MvnwPath @MavenArgs *> $OutLog
            $exitCode = $LASTEXITCODE
        }
        if ($PhaseName -ne 'clean') { Write-RunPhaseMarker "phase.run_$PhaseName.end" }
    } finally {
        if ($foreground) {
            $held = $monitor.Finish()
            "Foreground conhost: phase=$PhaseName HWND=$hwnd held=$held foreground=$([HoblFgWindow]::GetForegroundWindow())" | log
            if (-not $held) {
                " ERROR - Foreground lost or monitoring failed during $PhaseName. Discarding this run." | log
                Exit 1
            }
        }
    }
    if ($exitCode -ne 0) {
        " ERROR - Maven $PhaseName failed (exit $exitCode). See $OutLog and ensure prep populated $repo" | log
        Exit 1
    }
    return [math]::Round($duration.TotalSeconds, 2)
}

try {
if ($icacheArm) {
    Test-PetClinicICacheOptions -JavaHome $javaHome -Arm $icacheArm
}
# ============================================================================
# Clean phase (not timed)
# ============================================================================
# Keep per-phase Maven logs in the results share even if the RPC times out.
"-- spring_petclinic clean started" | log
$mavenCleanLog = "$scriptDrive\hobl_data\spring_petclinic_maven_clean_$($logSuffix.ToLower()).log"
"-- Maven clean output: $mavenCleanLog" | log
$null = Invoke-MavenPhase -MvnwPath $mvnwCmd -MavenArgs $cleanArgs -OutLog $mavenCleanLog -PhaseName "clean"
if ($defaultJvmLoop) { $env:HOBL_MVNW_CACHE_ONLY = '1' }
"-- spring_petclinic clean completed" | log

# ============================================================================
# Build phase (timed)
# ============================================================================
"-- spring_petclinic build started" | log
Write-RunPhaseMarker "phase.run_prep.end"

$mavenBuildLog = "$scriptDrive\hobl_data\spring_petclinic_maven_build_$($logSuffix.ToLower()).log"
"-- Maven build output: $mavenBuildLog" | log

$buildTime = Invoke-MavenPhase -MvnwPath $mvnwCmd -MavenArgs @("-o", "-Dmaven.repo.local=$repo", "-DskipTests", "package") -OutLog $mavenBuildLog -PhaseName "build"
"-- spring_petclinic build completed in ${buildTime}s" | log

# ============================================================================
# Test phase (timed)
# ============================================================================
"-- spring_petclinic test started" | log

$mavenTestLog = "$scriptDrive\hobl_data\spring_petclinic_maven_test_$($logSuffix.ToLower()).log"
"-- Maven test output: $mavenTestLog" | log

$testTime = Invoke-MavenPhase -MvnwPath $mvnwCmd -MavenArgs @("-o", "-Dmaven.repo.local=$repo", "test") -OutLog $mavenTestLog -PhaseName "test"
if ($defaultJvmLoop) {
    Copy-Item -LiteralPath $mavenCleanLog -Destination "$roundDir\maven-clean.log"
    Copy-Item -LiteralPath $mavenBuildLog -Destination "$roundDir\maven-package.log"
    Copy-Item -LiteralPath $mavenTestLog -Destination "$roundDir\maven-test.log"
    # The project's report goal runs at package, before the separate test JVM has written jacoco.exec.
    & $mvnwCmd -o "-Dmaven.repo.local=$repo" 'org.jacoco:jacoco-maven-plugin:0.8.16:report' *> "$roundDir\jacoco-report.log"
    if ($LASTEXITCODE) { throw " ERROR - JaCoCo reporting failed; see $roundDir\jacoco-report.log" }
    & "$javaHome\bin\java.exe" "$PSScriptRoot\PetClinicBaseline.java" $roundDir $buildTime $testTime 2>&1 | log
    if ($LASTEXITCODE) { throw " ERROR - Default JVM evidence failed; see $roundDir" }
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
Write-RunPhaseMarker "phase.run_results.start"

if ($icacheArm) {
    Save-PetClinicICacheEvidence -Arm $icacheArm -JavaHome $javaHome -Options $javaToolOptions `
        -OutputDir (Split-Path $logFile -Parent) -BuildLog $mavenBuildLog -TestLog $mavenTestLog `
        -BuildSeconds $buildTime -TestSeconds $testTime
}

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