# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

param(
    [string]$logFile = "",
    [string]$startTime = (Get-Date).ToString("o"),
    [ValidateSet('powershell','pwsh')][string]$wrapperShell = 'pwsh',
    [ValidatePattern('^[A-Za-z]?$')][string]$workspaceDrive = '',
    [ValidateSet('ReFS','NTFS')][string]$expectedFilesystem = 'ReFS',
    [string]$workspaceRoot = ''
)

. "$PSScriptRoot\PetClinic-Environment.ps1"
$scriptDrive = Split-Path -Qualifier $PSScriptRoot
$data = if ($logFile) { Split-Path -Parent ([IO.Path]::GetFullPath($logFile)) } else { "$scriptDrive\hobl_data" }

if (-not (Test-Path -LiteralPath $data)) {
    Write-Host " ERROR - Required directory not found: $data" -ForegroundColor Red
    Exit 1
}

$timeTraceFile = "$data\result_time.trace"

if (-not $logFile) { $logFile = "$scriptDrive\hobl_data\spring_petclinic_run.log" }
$logFile = [IO.Path]::GetFullPath($logFile)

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

$context = Set-PetClinicEnvironment -WorkspaceDrive $workspaceDrive -ExpectedFilesystem $expectedFilesystem -WrapperShell $wrapperShell -Root $workspaceRoot
$repo = $context.Repo
$wrapper = $context.Wrapper
$round = (New-Item -ItemType Directory -Path "$($context.Root)\logs\round-$([guid]::NewGuid())").FullName
trap {
    if ($round -and (Test-Path -LiteralPath $round)) {
        Copy-Item -LiteralPath $round -Destination $data -Recurse -ErrorAction Continue
    }
    break
}
"Maven wrapper shell: $($context.Shell)" | log
"Round evidence: $round" | log

# ============================================================================
# Clean phase (not timed)
# ============================================================================
# Redirect Maven output to a per-phase log under hobl_data so it is preserved
# in the results share. Without redirection, stdout goes only to the RPC
# buffer and is lost on RPC timeout. Build/test phases below are wrapped in
# Measure-Command which DISCARDS stdout entirely, so file redirection is the
# only way to capture their output.
"-- spring_petclinic clean started" | log
$mavenCleanLog = "$round\clean.log"
"-- Maven clean output: $mavenCleanLog" | log
& $wrapper -o "-Dmaven.repo.local=$repo" clean *> $mavenCleanLog
Assert-PetClinicExit 'Offline clean'
"-- spring_petclinic clean completed" | log

# ============================================================================
# Build phase (timed)
# ============================================================================
"-- spring_petclinic build started" | log
Write-RunPhaseMarker "phase.run_prep.end"
Write-RunPhaseMarker "phase.run_build.start"

$mavenBuildLog = "$round\package.log"
"-- Maven build output: $mavenBuildLog" | log

$buildDuration = Measure-Command {
    & $wrapper -o "-Dmaven.repo.local=$repo" "-DskipTests" package *> $mavenBuildLog
}
if ($LASTEXITCODE -ne 0) {
    " ERROR - Offline build failed. See $mavenBuildLog for Maven output. Ensure prep completed online and populated $repo" | log
    throw " ERROR - Offline package failed: $mavenBuildLog"
}

$buildTime = [math]::Round($buildDuration.TotalSeconds, 2)
"-- spring_petclinic build completed in ${buildTime}s" | log
Write-RunPhaseMarker "phase.run_build.end"
Write-RunPhaseMarker "phase.run_test.start"

# ============================================================================
# Test phase (timed)
# ============================================================================
"-- spring_petclinic test started" | log

$mavenTestLog = "$round\test.log"
"-- Maven test output: $mavenTestLog" | log

$testDuration = Measure-Command {
    & $wrapper -o "-Dmaven.repo.local=$repo" test *> $mavenTestLog
}
if ($LASTEXITCODE -ne 0) {
    " ERROR - Offline test failed. See $mavenTestLog for Maven output. Ensure prep completed online and populated $repo" | log
    throw " ERROR - Offline test failed: $mavenTestLog"
}
Write-RunPhaseMarker "phase.run_test.end"
Write-RunPhaseMarker "phase.run_results.start"

$testTime = [math]::Round($testDuration.TotalSeconds, 2)
"-- spring_petclinic test completed in ${testTime}s" | log

# ============================================================================
# Calculate scenario_runtime and save metrics
# ============================================================================
$scenarioRuntime = [math]::Round($buildTime + $testTime, 2)
Save-PetClinicEvidence $context $round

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
    "wrapper_shell,$wrapperShell"
    "java_runtime,$($context.Pin.runtime)"
    "filesystem,$($context.Filesystem)"
)
$metricsContent | Set-Content $resultsFile -Encoding UTF8
$metricsContent | Set-Content "$round\metrics.csv" -Encoding UTF8
Copy-Item -LiteralPath $round -Destination $data -Recurse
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

Exit 0