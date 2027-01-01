# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

param(
    [string]$logFile = "",
    [string]$startTime = (Get-Date).ToString("o"),
    [ValidatePattern('^$|^[A-Za-z]$')][string]$workspaceDrive = "",
    [string]$expectedVolumeId = "",
    [ValidateSet('','NTFS','ReFS')][string]$expectedFileSystem = "",
    [ValidatePattern('^[1-9]\d*-[0-9a-f-]{36}$')][string]$traceRun,
    [ValidateRange(0, 19)][int]$pairedRound = 0,
    [ValidateSet(0, 1)][int]$pairedPmu = 0,
    [ValidateSet(0, 1)][int]$j4Q0 = 0,
    [ValidateSet(0, 1)][int]$j4Order = 0,
    [ValidateSet(0, 1)][int]$mavenAbcQ0 = 0,
    [ValidateSet(0, 1)][int]$mavenAbcScore = 0,
    [ValidatePattern('^$|^0[xX][0-9a-fA-F]{1,16}$')][string]$affinityMask = "",
    [ValidatePattern('^$|^\d{1,2}:0[xX][0-9a-fA-F]{1,16}$')][string]$threadPin = "",
    [switch]$h1Anchor,
    [ValidateSet('Base','BranchFetch','DataRefill','Stall4','BackendSplit')][string]$counterArm,
    [ValidateSet('A','B')][string]$orderArm,
    [ValidatePattern('^[a-zA-Z0-9][a-zA-Z0-9-]{0,14}$')][string]$orderHost,
    [ValidateSet('Stall4','BackendSplit')][string]$stallProfile = 'Stall4',
    [ValidatePattern('^[a-zA-Z0-9][a-zA-Z0-9-]{0,14}$')][string]$stallHost,
    [object]$foregroundMonitor
)

if (!$mavenAbcScore -and $pairedRound -gt 5) { throw ' ERROR - Invalid paired round' }
if (($mavenAbcQ0 -or $mavenAbcScore) -and (!$pairedRound -or ($mavenAbcQ0 -and ($pairedRound -gt 3 -or $mavenAbcScore)) -or
        $j4Q0 -or $j4Order -or $traceRun -or $pairedPmu -or $h1Anchor -or $counterArm -or $orderArm -or
        $stallHost -or $affinityMask -or $threadPin -or $workspaceDrive -ne 'D' -or $expectedFileSystem -ne 'ReFS')) {
    throw ' ERROR - Expected standalone Maven ABC sequence on prepared D: ReFS'
}
if (($j4Q0 -or $j4Order) -and (!$pairedRound -or ($j4Q0 -and ($j4Order -or $pairedRound -gt 2)) -or
        $traceRun -or $pairedPmu -or $h1Anchor -or $counterArm -or
        $orderArm -or $stallHost -or $affinityMask -or $threadPin -or $workspaceDrive -ne 'D' -or $expectedFileSystem -ne 'ReFS')) {
    throw ' ERROR - Expected standalone J4 qualification, JFR only'
}
if ($pairedPmu -and !($pairedRound -and $traceRun)) {
    throw ' ERROR - pairedPmu requires a paired diagnostic round'
}
if ($counterArm -and (!$pairedPmu -or $h1Anchor -or $threadPin -or $affinityMask -or
        $workspaceDrive -ne 'D' -or $expectedFileSystem -ne 'ReFS' -or
        ($counterArm -eq 'Base' -and !$orderArm -and $pairedRound -ne 1) -or
        ($counterArm -ne 'Base' -and $pairedRound -ne 2))) {
    throw ' ERROR - Expected D1 Base, D2 extended profile, no H1 or placement overrides'
}
if (($counterArm -in 'Stall4','BackendSplit' -and !$stallHost) -or
    ($stallHost -and $counterArm -notin 'Base',$stallProfile) -or
    ($PSBoundParameters.ContainsKey('stallProfile') -and !$stallHost)) {
    throw ' ERROR - Unexpected stall profile or missing DUT'
}
if (($orderArm -or $orderHost) -and (!$orderArm -or [Environment]::MachineName -ne $orderHost -or
        $counterArm -ne 'Base' -or $stallHost -or $pairedRound -notin 1,2,3,4 -or
        $orderArm -cne 'ABBA'.Substring($pairedRound - 1, 1))) {
    throw ' ERROR - Unexpected order crossover device or round'
}
if ($affinityMask -and $threadPin) {
    Write-Host " ERROR - affinityMask and threadPin are mutually exclusive" -ForegroundColor Red
    Exit 1
}

$scriptDrive = Split-Path -Qualifier $PSScriptRoot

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

    if ($traceRun) {
        $utc = [datetime]::UtcNow.ToString('o')
        $qpc = [Diagnostics.Stopwatch]::GetTimestamp()
        [HoblRunPhaseProvider]::Log.Phase($Marker, "spring_petclinic")
        $phaseLog.Add("$Marker,$PID,$utc,$qpc,$([Diagnostics.Stopwatch]::Frequency)")
        return
    }
    try {
        [HoblRunPhaseProvider]::Log.Phase($Marker, "spring_petclinic")
    } catch {
    }
}

if ($pairedRound) {
    $ErrorActionPreference = 'Stop'
    if (!$foregroundMonitor -or ($traceRun -and !$orderArm -and $pairedRound -notin 1, 2)) {
        throw ' ERROR - Paired runs require foreground monitoring and diagnostic loop 1 or 2'
    }
    foreach ($name in 'JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS', 'JDK_JAVA_OPTIONS', 'MAVEN_OPTS', 'MAVEN_ARGS', 'MAVEN_EXT_CLASS_PATH') {
        if ([Environment]::GetEnvironmentVariable($name)) { throw " ERROR - Unexpected JVM/Maven override: $name" }
    }
    $label = if ($mavenAbcScore) { 'M{0:D2}' -f ($pairedRound - 1) } elseif ($mavenAbcQ0) { "L$pairedRound" } elseif ($j4Order) { "R$pairedRound" } elseif ($j4Q0) { "Q$pairedRound" } elseif ($counterArm) { "D$pairedRound" } elseif ($traceRun) { 'D1' } else { "S$pairedRound" }
    $pairedDir = Join-Path "$scriptDrive\hobl_data" "paired-$label"
    New-Item -ItemType Directory -Path $pairedDir | Out-Null
}

$captureJvm = $traceRun -or $j4Q0 -or $j4Order -or $mavenAbcQ0
if ($captureJvm) {
    if ($pairedRound) {
        $traceDir = $pairedDir
    } else {
        $traceDir = Join-Path "$scriptDrive\hobl_data" "concurrency-$traceRun"
        New-Item -ItemType Directory -Path $traceDir -ErrorAction Stop | Out-Null
    }
    $settings = Join-Path $PSScriptRoot $(if ($mavenAbcQ0) { 'maven-abc.jfc' } else { 'concurrency.jfc' })
    if (!(Test-Path -LiteralPath $settings -PathType Leaf)) { throw " ERROR - Missing $settings" }
    $phaseLog = [Collections.Generic.List[string]]::new()
    $phaseLog.Add('marker,runner_pid,utc,qpc,qpc_frequency')
    if (!$pairedRound) { Write-RunPhaseMarker "trace.$traceRun" }
}

function Save-PairedPower([string]$Boundary) {
    $line = [System.Windows.Forms.SystemInformation]::PowerStatus.PowerLineStatus
    "$([datetime]::UtcNow.ToString('o'))`t$Boundary`t$line" | Add-Content -LiteralPath "$pairedDir\power.tsv"
    if ($line -ne 'Online') { throw " ERROR - $label $Boundary requires AC power; observed $line" }
    "Paired $label $Boundary power: On AC" | log
}

function Invoke-PairedWpr([string[]]$Arguments, [string]$Name) {
    "$wpr $($Arguments -join ' ')" | Add-Content -LiteralPath "$pairedDir\wpr-commands.txt"
    & $wpr @Arguments *> "$pairedDir\$Name.txt"
    if ($LASTEXITCODE) { throw " ERROR - WPR $Name failed; see $pairedDir\$Name.txt" }
}

function Confirm-PairedCounters([string]$Boundary) {
    Invoke-PairedWpr @('-pmcsessions') "pmc-$Boundary"
    $sessions = Get-Content -LiteralPath "$pairedDir\pmc-$Boundary.txt" -Raw
    if ($sessions -notmatch 'InstructionRetired' -or $sessions -notmatch 'CycleCount') {
        throw " ERROR - Missing ARM64 counter session at $Boundary"
    }
    if ($counterArm) {
        $expected = @('CycleCount(42)', 'InstructionRetired(33)')
        if ($counterArm -eq 'BranchFetch') { $expected += 'BranchMisprediction(41)', 'ICacheRefill(26)' }
        if ($counterArm -eq 'DataRefill') { $expected += 'DCacheRefill(28)', 'L2DCacheRefill(64)' }
        if ($stallHost) { $expected += @(Get-StallBindings $sessions $Boundary) }
        $events = @([regex]::Matches($sessions, '(\w+)\(\d+\)') | ForEach-Object { $_.Value })
        if ([regex]::Matches($sessions, 'Logger Id').Count -ne 1 -or
                $sessions -notmatch '(?m)^\s*Hook Ids\s*:\s*1316\s*$' -or
                (($events | Sort-Object) -join ',') -cne (($expected | Sort-Object) -join ',')) {
            throw " ERROR - Invalid $counterArm counter session at $Boundary"
        }
        if ($Boundary -ne 'start' -and $sessions -cne (Get-Content -Raw -LiteralPath "$pairedDir\pmc-start.txt")) {
            throw " ERROR - $counterArm counter session changed at $Boundary"
        }
        return
    }
    if ($pairedPmu) {
        $names = [regex]::Matches($sessions, '(\w+)\(\d+\)') | ForEach-Object { $_.Groups[1].Value }
        if ([regex]::Matches($sessions, 'Logger Id').Count -ne 1 -or
            (($names | Sort-Object) -join ',') -ne 'CycleCount,InstructionRetired') {
            throw " ERROR - Expected one exclusive instruction/cycle session at $Boundary"
        }
    }
}

function Set-PhaseRecording([string]$phase) {
    # JAVA_TOOL_OPTIONS reaches both Maven and the Surefire JVM; %p is the JVM PID.
    $jfr = "-XX:StartFlightRecording=settings=$settings,filename=$traceDir\$phase-%p.jfr,dumponexit=true"
    if ($mavenAbcQ0) {
        $env:JAVA_TOOL_OPTIONS = "$baseOptions `"$jfr`" -Xlog:jfr+startup=off".Trim()
        return
    }
    if ($pairedRound) { $jfr += ',paired=true' }
    $gc = "-Xlog:gc+init,gc+task,safepoint:file=$traceDir\$phase-%p.log:utc,uptimenanos,pid,tid,level,tags:filecount=0"
    $env:JAVA_TOOL_OPTIONS = "$baseOptions `"$jfr`" -Xlog:jfr+startup=off `"$gc`"".Trim()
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

# ============================================================================
# Clean phase (not timed)
# ============================================================================
# Redirect Maven output to a per-phase log under hobl_data so it is preserved
# in the results share. Without redirection, stdout goes only to the RPC
# buffer and is lost on RPC timeout. Build/test phases below are wrapped in
# Measure-Command which DISCARDS stdout entirely, so file redirection is the
# only way to capture their output.
$cleanOptions = @()
if ($pairedRound) {
    Add-Type -AssemblyName System.Windows.Forms
    Save-PairedPower 'before'
    $cleanOptions = @('-V')
    if ($j4Q0 -or $j4Order -or $mavenAbcQ0 -or $mavenAbcScore) {
        $cleanOptions += '-o'
        if ((git rev-parse HEAD) -cne '1a87d2987d2cb7bd4247859db286b068cad1c40c') { throw ' ERROR - Wrong application revision' }
        git diff --quiet HEAD --
        if ($LASTEXITCODE) { throw ' ERROR - Modified application' }
        if ($mavenAbcQ0 -or $mavenAbcScore) {
            if ((git rev-parse --is-shallow-repository) -cne 'false' -or (git rev-list --count HEAD) -cne '1054' -or
                !(Test-Path -LiteralPath "$PSScriptRoot\MavenAbc.java" -PathType Leaf)) {
                throw ' ERROR - Maven ABC requires the prepared full Git history and evidence helper'
            }
            $env:MAVEN_SKIP_RC = '1'
        }
        if ($pairedRound -gt 1) {
            $previous = if ($mavenAbcScore) { 'M{0:D2}' -f ($pairedRound - 2) } else { "$($label[0])$($pairedRound - 1)" }
            $proofFile = if ($mavenAbcScore) { 'abc-scored.txt' } elseif ($mavenAbcQ0) { 'abc-verified.txt' } else { 'j4-verified.txt' }
            if (!(Test-Path -LiteralPath "$scriptDrive\hobl_data\paired-$previous\$proofFile" -PathType Leaf)) {
                throw " ERROR - Missing previous qualification receipt: $previous"
            }
        }
    }
    $filesystem = [IO.DriveInfo]::new("${workspaceDrive}:\").DriveFormat
    "workspace=$workspace", "filesystem=$filesystem" | Set-Content -LiteralPath "$pairedDir\workspace.txt"
}
if ($stallHost) {
    . "$PSScriptRoot\StallCounters.ps1"
    $wpr = (Get-Command wpr.exe -CommandType Application | Select-Object -First 1).Source
    $stallSpec = Initialize-StallQualification $stallHost "$PSScriptRoot\Cpi${stallProfile}.wprp" $stallProfile
}
$orderOptions = @()
if ($orderArm) {
    . "$PSScriptRoot\StallCounters.ps1"
    $platformInfo = Get-StallPlatform
    Assert-StallProcessors $platformInfo.Cpus
    if ($platformInfo.Arch -ne 'ARM64' -or $platformInfo.Count -ne 20) { throw ' ERROR - Expected native N1X' }
    if ((git rev-parse HEAD) -cne '1a87d2987d2cb7bd4247859db286b068cad1c40c') { throw ' ERROR - Unexpected application revision' }
    git diff --quiet HEAD --
    if ($LASTEXITCODE) { throw ' ERROR - Unexpected application changes' }
    & "$javaHome\bin\java.exe" "$PSScriptRoot\PetClinicEvidence.java" --prepare-order $pairedDir $orderArm $repo $PSScriptRoot
    if ($LASTEXITCODE) { throw ' ERROR - Failed to prepare suite order' }
    $orderOptions = @("-Dmaven.test.additionalClasspath=$pairedDir\order-classes",
                      '-Djunit.jupiter.testclass.order.default=hobl.order.PetClinicOrder', "-Dhobl.petclinic.sequence=$orderArm")
}
if ($foregroundMonitor) { $foregroundMonitor.Start() }
"-- spring_petclinic clean started" | log
$mavenCleanLog = "$scriptDrive\hobl_data\spring_petclinic_maven_clean_$($logSuffix.ToLower()).log"
"-- Maven clean output: $mavenCleanLog" | log
.\mvnw.cmd @cleanOptions "-Dmaven.repo.local=$repo" clean *> $mavenCleanLog
check($lastexitcode)
"-- spring_petclinic clean completed" | log
if (($mavenAbcQ0 -or $mavenAbcScore) -and (Test-Path -LiteralPath 'target')) { throw ' ERROR - Stale target after clean' }

# No free-form goals. In particular, B and C must not append the test lifecycle.
$testGoals = @($orderOptions) + 'test'
if ($mavenAbcQ0 -or $mavenAbcScore) {
    $sequence = if ($mavenAbcScore) { 'A' + 'ABCCABBCA' + 'ACBBACCBA' } else { 'ABC' }
    $abcArm = $sequence.Substring($pairedRound - 1, 1)
    $surefire = 'org.apache.maven.plugins:maven-surefire-plugin:3.6.1:test@default-test'
    switch ($abcArm) {
        'A' { $testGoals = @('test') }
        'B' { $testGoals = @('process-test-classes', $surefire) }
        'C' { $testGoals = @('org.jacoco:jacoco-maven-plugin:0.8.16:prepare-agent@default', $surefire) }
        default { throw ' ERROR - Unexpected Maven ABC arm' }
    }
}

function Confirm-MavenAbc([string]$stage) {
    & "$javaHome\bin\java.exe" "$PSScriptRoot\MavenAbc.java" $stage $pairedDir $repo 2>&1 | log
    if ($LASTEXITCODE) { throw " ERROR - Maven ABC evidence failed: $stage $label" }
}

# ============================================================================
# Build phase (timed)
# ============================================================================
$origJavaToolOptions = $env:JAVA_TOOL_OPTIONS
$baseOptions = $origJavaToolOptions
if ($j4Q0 -or $j4Order) {
    # Only the timed Maven commands and their children (Surefire and Byte Buddy) inherit this change.
    $j4Arm = if ($label -in 'Q2','R3','R4') { 'j4' } else { 'auto' }
    if ($j4Arm -eq 'j4') { $baseOptions = "$baseOptions -XX:CICompilerCount=4".Trim() }
}
$pinJar = $null
$pinMainCore = -1
$pinMainMask = [uint64]0
$pinOtherMask = [uint64]0
$pinCombinedMask = [uint64]0
if ($threadPin) {
    $pinParts = $threadPin.Split(':', 2)
    $pinMainCore = [int]$pinParts[0]
    $pinOtherMask = [Convert]::ToUInt64($pinParts[1], 16)
    if ($pinMainCore -lt 0 -or $pinMainCore -ge 64) {
        throw " ERROR - Invalid threadPin mainCore: $pinMainCore"
    }
    $pinMainMask = ([uint64]1) -shl $pinMainCore
    if ($pinOtherMask -eq 0 -or (($pinOtherMask -band $pinMainMask) -ne 0)) {
        throw (" ERROR - Invalid threadPin {0}: otherMask must be non-zero and disjoint from core {1}" -f $threadPin, $pinMainCore)
    }
    $pinCombinedMask = $pinMainMask -bor $pinOtherMask
    $pinSrc = Join-Path $PSScriptRoot 'PetClinicPinAgent.java'
    if (!(Test-Path -LiteralPath $pinSrc -PathType Leaf)) {
        throw " ERROR - Missing thread pin agent source: $pinSrc"
    }
    $pinDir = Join-Path "$scriptDrive\hobl_data" 'pin-agent'
    if (!(Test-Path -LiteralPath $pinDir -PathType Container)) {
        New-Item -ItemType Directory -Path $pinDir -Force | Out-Null
    }
    $pinJar = Join-Path $pinDir 'PetClinicPinAgent.jar'
    $pinStampFile = Join-Path $pinDir 'PetClinicPinAgent.stamp'
    $pinStamp = "$((Get-FileHash -LiteralPath $pinSrc -Algorithm SHA256).Hash)|$javaHome"
    $cachedStamp = if (Test-Path -LiteralPath $pinStampFile -PathType Leaf) {
        (Get-Content -LiteralPath $pinStampFile -Raw).Trim()
    } else { '' }
    if (!(Test-Path -LiteralPath $pinJar -PathType Leaf) -or $cachedStamp -ne $pinStamp) {
        $pinClasses = Join-Path $pinDir 'classes'
        if (Test-Path -LiteralPath $pinClasses) { Remove-Item -LiteralPath $pinClasses -Recurse -Force }
        New-Item -ItemType Directory -Path $pinClasses -Force | Out-Null
        $javacOut = & "$javaHome\bin\javac.exe" -d $pinClasses $pinSrc 2>&1
        if ($LASTEXITCODE -ne 0) {
            $javacOut | ForEach-Object { "$_" | log }
            throw " ERROR - Failed to compile PetClinicPinAgent.java"
        }
        $manifestPath = Join-Path $pinDir 'MANIFEST.MF'
        [IO.File]::WriteAllText(
            $manifestPath,
            "Manifest-Version: 1.0`r`nPremain-Class: PetClinicPinAgent`r`nEnable-Native-Access: ALL-UNNAMED`r`n",
            [Text.UTF8Encoding]::new($false)
        )
        $jarOut = & "$javaHome\bin\jar.exe" cfm $pinJar $manifestPath -C $pinClasses . 2>&1
        if ($LASTEXITCODE -ne 0) {
            $jarOut | ForEach-Object { "$_" | log }
            throw " ERROR - Failed to package PetClinicPinAgent.jar"
        }
        Set-Content -LiteralPath $pinStampFile -Value $pinStamp -Encoding ascii
        "-- Compiled PetClinicPinAgent.jar: $pinJar" | log
    }
}
$recordEtl = $pairedRound -and $traceRun
if ($recordEtl) {
    if (!$stallHost) { $wpr = (Get-Command wpr.exe -CommandType Application | Select-Object -First 1).Source }
    if ($orderArm -and $wpr -ne $platformInfo.Inbox) { throw ' ERROR - Expected inbox WPR' }
    $extended = $counterArm -in 'BranchFetch','DataRefill','Stall4','BackendSplit'
    $profileFile = if ($extended) { "Cpi${counterArm}.wprp" } else { 'petclinic_arm64_concurrency.wprp' }
    $profile = (Get-Item -LiteralPath (Join-Path $PSScriptRoot $profileFile)).FullName
    $instance = "PetClinic-$traceRun"
    Invoke-PairedWpr @('-pmcsessions') 'pmc-before'
    if ((Get-Content -Raw -LiteralPath "$pairedDir\pmc-before.txt").Trim() -ne 'No PMC profile sources are being used.') {
        throw ' ERROR - Cannot establish exclusive PMC availability; no session cancelled'
    }
    $profileName = if ($extended) { "Cpi${counterArm}.Verbose" } elseif ($pairedPmu) { 'PairedPmu.Verbose' } else { 'Trace.Verbose' }
    if ($counterArm) {
        Copy-Item -LiteralPath $profile -Destination "$pairedDir\profile.wprp"
        @("round=$label", "arm=$counterArm", "instance=$instance", "selector=$profileName") |
            Set-Content -LiteralPath "$pairedDir\counter-arm.txt" -Encoding utf8
    }
    if ($pairedPmu) { Invoke-PairedWpr @('-pmcsources') 'pmc-sources' }
    if ($stallHost) { $stallBefore = Get-StallBaseline }
    try {
        Invoke-PairedWpr @('-start', "${profile}!$profileName", '-filemode', '-instancename', $instance) 'wpr-start'
    } catch {
        if ($stallHost) {
            try { Save-StallExit } catch { Write-Warning $_.Exception.Message }
        }
        throw
    }
}
$origAffinity = $null
try {
    if ($recordEtl) {
        Confirm-PairedCounters 'start'
        Write-RunPhaseMarker "trace.$traceRun"
    }
    if ($affinityMask) {
        $parsedMask = [Convert]::ToInt64($affinityMask, 16)
        if ($parsedMask -le 0) { throw " ERROR - Invalid affinityMask: $affinityMask" }
        $selfProc = [System.Diagnostics.Process]::GetCurrentProcess()
        $currentAffinity = $selfProc.ProcessorAffinity
        $origMaskLong = $currentAffinity.ToInt64()
        if (($parsedMask -band $origMaskLong) -ne $parsedMask) {
            throw (" ERROR - Requested affinityMask 0x{0:X} is not a subset of process affinity 0x{1:X}" -f $parsedMask, $origMaskLong)
        }
        $selfProc.ProcessorAffinity = [IntPtr]$parsedMask
        $origAffinity = $currentAffinity
        $appliedAffinity = $selfProc.ProcessorAffinity.ToInt64()
        if ($appliedAffinity -ne $parsedMask) {
            throw (" ERROR - Failed to apply affinityMask 0x{0:X}; observed 0x{1:X}" -f $parsedMask, $appliedAffinity)
        }
        $cpuCount = 0
        $bits = [uint64]$appliedAffinity
        while ($bits -ne 0) { $bits = $bits -band ($bits - 1); $cpuCount++ }
        ("-- Applied process affinity mask: 0x{0:X} ({1} CPUs, original: 0x{2:X})" -f $appliedAffinity, $cpuCount, $origMaskLong) | log
        if ($pairedRound) {
            @(
                "requested=$affinityMask"
                ("original=0x{0:X}" -f $origMaskLong)
                ("applied=0x{0:X}" -f $appliedAffinity)
                "cpu_count=$cpuCount"
            ) | Set-Content -LiteralPath "$pairedDir\affinity.txt"
        }
    } elseif ($threadPin) {
        $selfProc = [System.Diagnostics.Process]::GetCurrentProcess()
        $currentAffinity = $selfProc.ProcessorAffinity
        $origMaskU64 = [uint64]$currentAffinity.ToInt64()
        if (($pinCombinedMask -band $origMaskU64) -ne $pinCombinedMask) {
            throw (" ERROR - Requested threadPin combined mask 0x{0:X} is not a subset of process affinity 0x{1:X}" -f $pinCombinedMask, $origMaskU64)
        }
        $appliedU64 = $origMaskU64
        if ($pinCombinedMask -ne $origMaskU64) {
            $selfProc.ProcessorAffinity = [IntPtr]([int64]$pinCombinedMask)
            $origAffinity = $currentAffinity
            $appliedU64 = [uint64]$selfProc.ProcessorAffinity.ToInt64()
            if ($appliedU64 -ne $pinCombinedMask) {
                throw (" ERROR - Failed to apply threadPin process mask 0x{0:X}; observed 0x{1:X}" -f $pinCombinedMask, $appliedU64)
            }
        }
        $cpuCount = 0
        $bits = $appliedU64
        while ($bits -ne 0) { $bits = $bits -band ($bits - 1); $cpuCount++ }
        $pinAgentArg = if ($pairedRound) {
            ("{0}:0x{1:X}:{2}" -f $pinMainCore, $pinOtherMask, $pairedDir)
        } else {
            ("{0}:0x{1:X}" -f $pinMainCore, $pinOtherMask)
        }
        $pinJvmArg = "--enable-native-access=ALL-UNNAMED -javaagent:$pinJar=$pinAgentArg"
        $baseOptions = "$baseOptions $pinJvmArg".Trim()
        $env:JAVA_TOOL_OPTIONS = $baseOptions
        ("-- Applied threadPin: main=CPU{0} (0x{1:X}) other=0x{2:X} process=0x{3:X} ({4} CPUs, original=0x{5:X})" -f `
            $pinMainCore, $pinMainMask, $pinOtherMask, $appliedU64, $cpuCount, $origMaskU64) | log
        if ($pairedRound) {
            @(
                "mode=thread_pin"
                "requested=$threadPin"
                "main_core=$pinMainCore"
                ("main_mask=0x{0:X}" -f $pinMainMask)
                ("other_mask=0x{0:X}" -f $pinOtherMask)
                ("original=0x{0:X}" -f $origMaskU64)
                ("applied=0x{0:X}" -f $appliedU64)
                "cpu_count=$cpuCount"
            ) | Set-Content -LiteralPath "$pairedDir\affinity.txt"
        }
    }
    if ($foregroundMonitor) { $foregroundMonitor.EnterPhase('build') }
    if ($captureJvm) { Set-PhaseRecording 'build' }
    "-- spring_petclinic build started" | log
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
    if ($mavenAbcQ0) {
        $env:JAVA_TOOL_OPTIONS = $origJavaToolOptions
        Confirm-MavenAbc package
    }
    # The test-parent envelope also surrounds the entire Surefire JVM. No agent in either process.
    if ($counterArm) { Confirm-PairedCounters 'between' }

    if ($foregroundMonitor) { $foregroundMonitor.EnterPhase('test') }
    if ($captureJvm) { Set-PhaseRecording 'test' }
    if ($h1Anchor) {
        if (!$traceRun -or !$pairedPmu) { throw 'H1 anchor requires a diagnostic trace' }
        $env:JAVA_TOOL_OPTIONS += " -javaagent:$scriptDrive\hobl_data\h1\watch.jar=$scriptDrive\hobl_data\h1"
    }
    Write-RunPhaseMarker "phase.run_test.start"
    "-- spring_petclinic test started" | log
    $mavenTestLog = "$scriptDrive\hobl_data\spring_petclinic_maven_test_$($logSuffix.ToLower()).log"
    "-- Maven test output: $mavenTestLog" | log
    # Retain the original timer. UTC only brackets the second command; no helper process in this gap.
    if ($mavenAbcScore) { $abcBefore = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() }
    $testDuration = Measure-Command {
        .\mvnw.cmd -o "-Dmaven.repo.local=$repo" @testGoals *> $mavenTestLog
    }
    $testRC = $LASTEXITCODE
    if ($mavenAbcScore) { $abcAfter = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() }
    if ($testRC -ne 0) {
        " ERROR - Offline test failed. See $mavenTestLog for Maven output. Ensure prep completed online and populated $repo" | log
        Exit 1
    }
    Write-RunPhaseMarker "phase.run_test.end"
    if ($foregroundMonitor) { $foregroundMonitor.Finish() }
    if ($pairedRound) { Save-PairedPower 'after' }
    if ($recordEtl) { Confirm-PairedCounters 'end' }
} finally {
    if ($null -ne $origAffinity) {
        $selfProc = [System.Diagnostics.Process]::GetCurrentProcess()
        $selfProc.ProcessorAffinity = $origAffinity
        $restoredAffinity = $selfProc.ProcessorAffinity.ToInt64()
        ("-- Restored process affinity mask: 0x{0:X}" -f $restoredAffinity) | log
        if ($pairedRound) {
            ("restored=0x{0:X}" -f $restoredAffinity) | Add-Content -LiteralPath "$pairedDir\affinity.txt"
        }
    }
    if ($captureJvm -or $threadPin) { $env:JAVA_TOOL_OPTIONS = $origJavaToolOptions }
    if ($recordEtl) {
        $etl = Join-Path $pairedDir 'petclinic.etl'
        if ($counterArm) { $phaseLog | Set-Content -LiteralPath "$pairedDir\phases.csv" -Encoding utf8 -ErrorAction Continue }
        try {
            Invoke-PairedWpr @('-stop', $etl, '-compress', '-instancename', $instance) 'wpr-stop'
        } finally {
            if ($stallHost) { Save-StallExit }
        }
        if ($counterArm -and !$stallHost) {
            Invoke-PairedWpr @('-pmcsessions') 'pmc-after'
            if ((Get-Content -Raw -LiteralPath "$pairedDir\pmc-after.txt").Trim() -ne 'No PMC profile sources are being used.') {
                throw ' ERROR - PMC session after named stop; not stopping any other session'
            }
        }
        if (!(Get-Item -LiteralPath $etl).Length) { throw " ERROR - Empty ETL: $etl" }
    }
}
if ($threadPin -and $pairedRound) {
    $pinLogs = @(Get-ChildItem -LiteralPath $pairedDir -Filter 'thread-pin-*.txt' -File)
    if ($pinLogs.Count -lt 3) {
        throw " ERROR - Expected at least 3 thread-pin evidence files (package, test, fork) in $pairedDir; found $($pinLogs.Count)"
    }
    $expectedOther = "0x{0:X}" -f $pinOtherMask
    foreach ($pinLog in $pinLogs) {
        $kv = @{}
        foreach ($line in (Get-Content -LiteralPath $pinLog.FullName)) {
            $eq = $line.IndexOf('=')
            if ($eq -gt 0) { $kv[$line.Substring(0, $eq)] = $line.Substring($eq + 1) }
        }
        if ($kv['main_core'] -ne "$pinMainCore" -or $kv['cpu_after'] -ne "$pinMainCore" -or
            $kv['other_mask'] -ne $expectedOther -or $kv['main_priority_ok'] -ne 'true' -or
            ([int]$kv['initial_evicted']) -lt 1) {
            throw " ERROR - Invalid thread-pin evidence in $($pinLog.FullName)"
        }
    }
    "-- Verified $($pinLogs.Count) pinned JVMs in $pairedDir (main=CPU$pinMainCore, other=$expectedOther)" | log
}
Write-RunPhaseMarker "phase.run_results.start"
if ($traceRun -and !$pairedRound) {
    Copy-Item -LiteralPath $mavenBuildLog, $mavenTestLog -Destination $traceDir -ErrorAction Stop
    $buildFiles = @(Get-ChildItem -LiteralPath $traceDir -Filter 'build-*.jfr' -File)
    $testFiles = @(Get-ChildItem -LiteralPath $traceDir -Filter 'test-*.jfr' -File)
    if (!$buildFiles.Count -or $testFiles.Count -lt 2 -or ($buildFiles + $testFiles | Where-Object Length -eq 0)) {
        throw " ERROR - Missing Maven or Surefire JFR in $traceDir"
    }
    Get-ChildItem -LiteralPath "$workspace\target\surefire-reports" -Filter 'TEST-*.xml' -File -ErrorAction Stop |
        ForEach-Object {
            $report = [xml](Get-Content -LiteralPath $_.FullName -Raw)
            foreach ($case in $report.testsuite.testcase) {
                [pscustomobject]@{ class = $case.classname; name = $case.name; skipped = $null -ne $case.skipped }
            }
        } | Export-Csv -LiteralPath "$traceDir\test-cases.csv" -NoTypeInformation
    "Concurrency trace: $traceDir" | log
}

$testTime = [math]::Round($testDuration.TotalSeconds, 2)
"-- spring_petclinic test completed in ${testTime}s" | log

if ($pairedRound) {
    Copy-Item -LiteralPath $mavenCleanLog -Destination "$pairedDir\maven-clean.log"
    Copy-Item -LiteralPath $mavenBuildLog -Destination "$pairedDir\maven-package.log"
    Copy-Item -LiteralPath $mavenTestLog -Destination "$pairedDir\maven-test.log"
    if ($mavenAbcQ0) { Confirm-MavenAbc test }
    if ($mavenAbcScore) {
        @('-o', "-Dmaven.repo.local=$repo", '-DskipTests', 'package') | Set-Content -LiteralPath "$pairedDir\abc-package-argv.txt" -Encoding utf8
        @('-o', "-Dmaven.repo.local=$repo") + $testGoals | Set-Content -LiteralPath "$pairedDir\abc-test-argv.txt" -Encoding utf8
        "epoch_ms`t$abcBefore`t$abcAfter" | Set-Content -LiteralPath "$pairedDir\abc-clock.tsv" -Encoding utf8
    }
    # The POM runs report at prepare-package, before the separate test JVM writes jacoco.exec.
    .\mvnw.cmd -o "-Dmaven.repo.local=$repo" 'org.jacoco:jacoco-maven-plugin:0.8.16:report' *> "$pairedDir\jacoco-report.log"
    if ($LASTEXITCODE) { throw " ERROR - Failed to generate offline coverage in $pairedDir" }
    $evidenceArgs = @($pairedDir, "$buildTime", "$testTime")
    if ($orderArm) { $evidenceArgs += $orderArm }
    & "$javaHome\bin\java.exe" "$PSScriptRoot\PetClinicEvidence.java" @evidenceArgs 2>&1 | log
    if ($LASTEXITCODE) { throw " ERROR - Invalid paired evidence in $pairedDir" }
    if ($mavenAbcScore) {
        Confirm-MavenAbc score
        if (!(Test-Path -LiteralPath "$pairedDir\abc-scored.txt" -PathType Leaf)) { throw ' ERROR - Missing Maven score receipt' }
        Write-Host "MAVEN SCORE VERIFIED $label $abcArm"
    }
    if ($mavenAbcQ0) {
        Confirm-MavenAbc verify
        if (!(Test-Path -LiteralPath "$pairedDir\abc-verified.txt" -PathType Leaf)) { throw ' ERROR - Missing ABC proof' }
        Write-Host "MAVEN ABC VERIFIED $label $abcArm"
    }
    if ($j4Q0 -or $j4Order) {
        if (!(Test-Path -LiteralPath "$pairedDir\j4-verified.txt" -PathType Leaf)) { throw ' ERROR - Missing J4 proof' }
        Write-Host "J4 VERIFIED $label $j4Arm"
    }
    if ($orderArm) {
        if (!(Test-Path -LiteralPath "$pairedDir\order-verified.txt")) { throw ' ERROR - Missing order proof' }
        Write-Host "ORDER VERIFIED $label $orderArm"
    }
}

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
if ($traceRun) { $phaseLog | Set-Content -LiteralPath "$traceDir\phases.csv" -Encoding utf8 }
if ($counterArm) { Write-Host "COUNTERS COMPLETE $label $counterArm" }

Exit 0