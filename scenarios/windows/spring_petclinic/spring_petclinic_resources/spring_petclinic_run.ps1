# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

param(
    [string]$logFile = "",
    [string]$startTime = (Get-Date).ToString("o"),
    [ValidatePattern('^$|^[A-Za-z]$')][string]$workspaceDrive = "",
    [string]$expectedVolumeId = "",
    [ValidateSet('','NTFS','ReFS')][string]$expectedFileSystem = "",
    [bool]$foreground = $false,
    [bool]$highQos = $false,
    [switch]$inForegroundWindow
)

$scriptDrive = Split-Path -Qualifier $PSScriptRoot

if ($foreground -and -not $inForegroundWindow) {
    $fgExitFile = "$scriptDrive\hobl_data\spring_petclinic_fg_exit.txt"
    Set-Content -Path $fgExitFile -Value "1" -Encoding ascii
    $childArgs = @("pwsh.exe", "-NoProfile", "-File", "`"$PSCommandPath`"", "-inForegroundWindow", "-foreground:`$true", "-startTime", "`"$startTime`"")
    if ($highQos) { $childArgs += "-highQos:`$true" }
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

$highQosController = $null
if ($highQos) {
    if (-not ('HoblHighQos' -as [type])) {
        Add-Type -ErrorAction Stop -TypeDefinition @"
using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;

public sealed class HoblHighQos : IDisposable {
    const int ProcessPowerThrottling = 4;
    const uint PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1;
    const uint PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1;
    const uint PROCESS_SET_INFORMATION = 0x0200;
    const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
    const int JobObjectAssociateCompletionPortInformation = 7;
    const uint JOB_OBJECT_MSG_NEW_PROCESS = 6;
    static readonly IntPtr INVALID_HANDLE_VALUE = new IntPtr(-1);

    [StructLayout(LayoutKind.Sequential)]
    struct PROCESS_POWER_THROTTLING_STATE {
        public uint Version;
        public uint ControlMask;
        public uint StateMask;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct JOBOBJECT_ASSOCIATE_COMPLETION_PORT {
        public IntPtr CompletionKey;
        public IntPtr CompletionPort;
    }

    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool CloseHandle(IntPtr h);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool SetProcessInformation(IntPtr hProcess, int infoClass, ref PROCESS_POWER_THROTTLING_STATE info, int size);
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern IntPtr CreateJobObjectW(IntPtr attrs, string name);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);
    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr CreateIoCompletionPort(IntPtr fileHandle, IntPtr existingPort, UIntPtr key, uint threads);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool SetInformationJobObject(IntPtr hJob, int infoClass, ref JOBOBJECT_ASSOCIATE_COMPLETION_PORT info, int size);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool GetQueuedCompletionStatus(IntPtr port, out uint bytes, out UIntPtr key, out IntPtr overlapped, uint timeoutMs);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool PostQueuedCompletionStatus(IntPtr port, uint bytes, UIntPtr key, IntPtr overlapped);

    IntPtr job = IntPtr.Zero;
    IntPtr iocp = IntPtr.Zero;
    Thread worker;
    public int Applied { get; private set; }
    public int JavaApplied { get; private set; }
    public int Failed { get; private set; }
    public bool JobActive { get; private set; }
    public int LastError { get; private set; }

    public static bool DisableThrottling(IntPtr hProcess, out int err) {
        var state = new PROCESS_POWER_THROTTLING_STATE {
            Version = PROCESS_POWER_THROTTLING_CURRENT_VERSION,
            ControlMask = PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
            StateMask = 0
        };
        bool ok = SetProcessInformation(hProcess, ProcessPowerThrottling, ref state, Marshal.SizeOf(state));
        err = ok ? 0 : Marshal.GetLastWin32Error();
        return ok;
    }

    public bool Start() {
        int err;
        if (DisableThrottling(GetCurrentProcess(), out err)) Applied++; else { Failed++; LastError = err; }
        job = CreateJobObjectW(IntPtr.Zero, null);
        if (job == IntPtr.Zero) { LastError = Marshal.GetLastWin32Error(); return false; }
        iocp = CreateIoCompletionPort(INVALID_HANDLE_VALUE, IntPtr.Zero, UIntPtr.Zero, 1);
        if (iocp == IntPtr.Zero) { LastError = Marshal.GetLastWin32Error(); return false; }
        var assoc = new JOBOBJECT_ASSOCIATE_COMPLETION_PORT { CompletionKey = job, CompletionPort = iocp };
        if (!SetInformationJobObject(job, JobObjectAssociateCompletionPortInformation, ref assoc, Marshal.SizeOf(assoc))) {
            LastError = Marshal.GetLastWin32Error(); return false;
        }
        if (!AssignProcessToJobObject(job, GetCurrentProcess())) {
            LastError = Marshal.GetLastWin32Error(); return false;
        }
        JobActive = true;
        worker = new Thread(Loop) { IsBackground = true };
        worker.Start();
        return true;
    }

    void Loop() {
        uint msg; UIntPtr key; IntPtr ov;
        while (GetQueuedCompletionStatus(iocp, out msg, out key, out ov, uint.MaxValue)) {
            if (msg == 0 && key == UIntPtr.Zero) break;
            if (msg == JOB_OBJECT_MSG_NEW_PROCESS) {
                uint pid = unchecked((uint)ov.ToInt64());
                IntPtr h = OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
                if (h != IntPtr.Zero) {
                    try {
                        int err;
                        if (DisableThrottling(h, out err)) {
                            Applied++;
                            try {
                                using (var p = Process.GetProcessById((int)pid)) {
                                    if (p.ProcessName.IndexOf("java", StringComparison.OrdinalIgnoreCase) >= 0) JavaApplied++;
                                }
                            } catch {}
                        } else { Failed++; LastError = err; }
                    } finally { CloseHandle(h); }
                }
            }
        }
    }

    public void Dispose() {
        if (iocp != IntPtr.Zero) {
            PostQueuedCompletionStatus(iocp, 0, UIntPtr.Zero, IntPtr.Zero);
            if (worker != null) worker.Join(2000);
            CloseHandle(iocp); iocp = IntPtr.Zero;
        }
        if (job != IntPtr.Zero) { CloseHandle(job); job = IntPtr.Zero; }
    }
}
"@
    }
    $highQosController = [HoblHighQos]::new()
    $qosStarted = $highQosController.Start()
    "HighQoS enabled: Start=$qosStarted JobActive=$($highQosController.JobActive) Applied=$($highQosController.Applied) Failed=$($highQosController.Failed) LastError=$($highQosController.LastError)" | log
    if (-not $qosStarted) {
        " ERROR - Failed to initialize HighQoS Job Object (LastError=$($highQosController.LastError))." | log
        Exit 1
    }
}

if ($foreground -and -not ('HoblFgWindow' -as [type])) {
    Add-Type -ErrorAction Stop -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

public sealed class HoblFgWindow {
    [DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow();
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool ShowWindowAsync(IntPtr hwnd, int command);
    [DllImport("user32.dll")] static extern bool BringWindowToTop(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll")] static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowTextW(IntPtr hwnd, StringBuilder buf, int maxCount);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();

    public static bool Focused(IntPtr hwnd) =>
        hwnd != IntPtr.Zero && GetForegroundWindow() == hwnd && IsWindowVisible(hwnd) && !IsIconic(hwnd);

    public static string Describe(IntPtr hwnd) {
        if (hwnd == IntPtr.Zero) return "0x0";
        uint pid = 0;
        GetWindowThreadProcessId(hwnd, out pid);
        var sb = new StringBuilder(128);
        GetWindowTextW(hwnd, sb, sb.Capacity);
        return string.Format("0x{0:X}(pid={1},title=\"{2}\")", hwnd.ToInt64(), pid, sb.ToString());
    }

    public static bool Acquire(IntPtr hwnd) {
        if (hwnd == IntPtr.Zero) return false;
        for (int i = 0; i < 20; i++) {
            if (!Focused(hwnd)) {
                if (!IsWindowVisible(hwnd) || IsIconic(hwnd)) ShowWindowAsync(hwnd, 9);
                if (i >= 10) {
                    IntPtr fg = GetForegroundWindow();
                    uint fgPid = 0;
                    uint fgTid = fg != IntPtr.Zero ? GetWindowThreadProcessId(fg, out fgPid) : 0;
                    uint curTid = GetCurrentThreadId();
                    if (fgTid != 0 && fgTid != curTid) AttachThreadInput(curTid, fgTid, true);
                    BringWindowToTop(hwnd);
                    SetForegroundWindow(hwnd);
                    if (fgTid != 0 && fgTid != curTid) AttachThreadInput(curTid, fgTid, false);
                } else {
                    SetForegroundWindow(hwnd);
                }
            }
            Thread.Sleep(100);
            if (Focused(hwnd)) return true;
        }
        return false;
    }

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
        [string]$PhaseName,
        [string[]]$MavenArgs,
        [string]$OutLog,
        [bool]$Timed = $false
    )
    $monitor = $null
    $hwnd = [IntPtr]::Zero
    if ($foreground) {
        $hwnd = [HoblFgWindow]::GetConsoleWindow()
        $monitor = [HoblFgWindow]::new($hwnd)
        if (-not [HoblFgWindow]::Acquire($hwnd) -or -not $monitor.Start()) {
            $fgDesc = [HoblFgWindow]::Describe([HoblFgWindow]::GetForegroundWindow())
            " ERROR - Cannot establish monitored foreground for $PhaseName (console=0x$($hwnd.ToInt64().ToString('X')) foreground=$fgDesc)." | log
            Exit 1
        }
        "Foreground conhost: phase=$PhaseName HWND=0x$($hwnd.ToInt64().ToString('X')) focused=True" | log
    }
    try {
        if ($Timed) {
            if ($PhaseName -eq 'build') { Write-RunPhaseMarker "phase.run_prep.end" }
            Write-RunPhaseMarker "phase.run_$PhaseName.start"
            $duration = Measure-Command {
                & .\mvnw.cmd @MavenArgs *> $OutLog
            }
            $exitCode = $LASTEXITCODE
        } else {
            & .\mvnw.cmd @MavenArgs *> $OutLog
            $exitCode = $LASTEXITCODE
            $duration = $null
        }
    } finally {
        if ($foreground -and $null -ne $monitor) {
            $held = $monitor.Finish()
            $fgDesc = [HoblFgWindow]::Describe([HoblFgWindow]::GetForegroundWindow())
            "Foreground conhost: phase=$PhaseName HWND=0x$($hwnd.ToInt64().ToString('X')) held=$held foreground=$fgDesc" | log
            if (-not $held) {
                " ERROR - Foreground lost or monitoring failed during $PhaseName (foreground=$fgDesc). Discarding this run." | log
                Exit 1
            }
        }
    }
    return [pscustomobject]@{ ExitCode = $exitCode; Duration = $duration }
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
$cleanResult = Invoke-MavenPhase -PhaseName "clean" -MavenArgs @("-Dmaven.repo.local=$repo", "clean") -OutLog $mavenCleanLog -Timed $false
check($cleanResult.ExitCode)
"-- spring_petclinic clean completed" | log

# ============================================================================
# Build phase (timed)
# ============================================================================
"-- spring_petclinic build started" | log

$mavenBuildLog = "$scriptDrive\hobl_data\spring_petclinic_maven_build_$($logSuffix.ToLower()).log"
"-- Maven build output: $mavenBuildLog" | log

$buildResult = Invoke-MavenPhase -PhaseName "build" -MavenArgs @("-o", "-Dmaven.repo.local=$repo", "-DskipTests", "package") -OutLog $mavenBuildLog -Timed $true
if ($buildResult.ExitCode -ne 0) {
    " ERROR - Offline build failed. See $mavenBuildLog for Maven output. Ensure prep completed online and populated $repo" | log
    Exit 1
}

$buildTime = [math]::Round($buildResult.Duration.TotalSeconds, 2)
"-- spring_petclinic build completed in ${buildTime}s" | log
Write-RunPhaseMarker "phase.run_build.end"

# ============================================================================
# Test phase (timed)
# ============================================================================
"-- spring_petclinic test started" | log

$mavenTestLog = "$scriptDrive\hobl_data\spring_petclinic_maven_test_$($logSuffix.ToLower()).log"
"-- Maven test output: $mavenTestLog" | log

$testResult = Invoke-MavenPhase -PhaseName "test" -MavenArgs @("-o", "-Dmaven.repo.local=$repo", "test") -OutLog $mavenTestLog -Timed $true
if ($testResult.ExitCode -ne 0) {
    " ERROR - Offline test failed. See $mavenTestLog for Maven output. Ensure prep completed online and populated $repo" | log
    Exit 1
}
Write-RunPhaseMarker "phase.run_test.end"
Write-RunPhaseMarker "phase.run_results.start"

$testTime = [math]::Round($testResult.Duration.TotalSeconds, 2)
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

if ($null -ne $highQosController) {
    $highQosController.Dispose()
    "HighQoS summary: JobActive=$($highQosController.JobActive) Applied=$($highQosController.Applied) JavaApplied=$($highQosController.JavaApplied) Failed=$($highQosController.Failed) LastError=$($highQosController.LastError)" | log
}

if ($inForegroundWindow) {
    Set-Content -Path "$scriptDrive\hobl_data\spring_petclinic_fg_exit.txt" -Value "0" -Encoding ascii
}

Exit 0