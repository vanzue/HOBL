# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

param(
    [string]$OutDir = '',
    [switch]$SmokeOnly,
    [switch]$SkipEtw,
    [switch]$SkipPpmChanges
)

$ErrorActionPreference = 'Stop'

if ($env:PROCESSOR_ARCHITECTURE -ne 'ARM64') {
    throw ' ERROR - Native ARM64 shell required for core_freq_unlock'
}

$scriptDrive = Split-Path -Qualifier $PSScriptRoot
if (-not $OutDir) {
    $OutDir = Join-Path "$scriptDrive\hobl_data" 'core_freq_unlock'
}
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$subProc = '54533251-82be-4824-96c1-47b60b740d00'
$defaultBestPerfOverlay = 'ded574b5-45a0-4f42-8737-46345c09c238'

# All verified SLU-DV-S3-BB-01 SUB_PROCESSOR GUIDs touched across Arms 1-4
$allKnobs = [ordered]@{
    CPMINCORES              = '0cc5b647-c1df-4637-891a-dec35c318583'
    CPMINCORES1             = '0cc5b647-c1df-4637-891a-dec35c318584'
    PERFEPP                 = '36687f9e-e3a5-4dbf-b1dc-15eb381c6863'
    PERFEPP1                = '36687f9e-e3a5-4dbf-b1dc-15eb381c6864'
    PERFEPP2                = '36687f9e-e3a5-4dbf-b1dc-15eb381c6865'
    LATENCYHINTEPP          = '4b70f900-cdd9-4e66-aa26-ae8417f98173'
    LATENCYHINTEPP1         = '4b70f900-cdd9-4e66-aa26-ae8417f98174'
    LATENCYHINTEPP2         = '4b70f900-cdd9-4e66-aa26-ae8417f98175'
    SCHEDPOLICY             = '93b8b6dc-0698-4d1c-9ee4-0644e900c85d'
    SHORTSCHEDPOLICY        = 'bae08b81-2d5e-4688-ad6a-13243356654b'
    PERFBOOSTPOL            = '45bcc044-d885-43e2-8605-ee0ec6e96b59'
    PERFBOOSTMODE           = 'be337238-0d82-4146-a960-4f3749d470c7'
    HETEROCONTAINMENTPOLICY = '60fbe21b-efd9-49f2-b066-8674d8e9f423'
    HETEROCLASS1INITIALPERF = '1facfc65-a930-4bc5-9f38-504ec097bbc0'
    LATENCYHINTPERF         = '619b7505-003b-4e82-b7a6-4dd29c300971'
    LATENCYHINTPERF1        = '619b7505-003b-4e82-b7a6-4dd29c300972'
    LATENCYHINTPERF2        = '619b7505-003b-4e82-b7a6-4dd29c300973'
    PROCTHROTTLEMIN         = '893dee8e-2bef-41e0-89c6-b55d0929964c'
    PROCTHROTTLEMIN1        = '893dee8e-2bef-41e0-89c6-b55d0929964d'
    PROCTHROTTLEMIN2        = '893dee8e-2bef-41e0-89c6-b55d0929964e'
    PERFAUTONOMOUS          = '8baa4a8a-14c6-4451-8e8b-14bdbd197537'
}

function Invoke-PowerCfg([string[]]$PowerCfgArgs) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & powercfg @PowerCfgArgs 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    return @{ ExitCode = $code; Output = $out }
}

function Get-HiddenAcValue([string]$scheme, [string]$settingGuid) {
    $res = Invoke-PowerCfg @('/qh', $scheme, $subProc, $settingGuid)
    if ($res.ExitCode -ne 0) { return $null }
    $line = $res.Output | Select-String 'Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)' | Select-Object -First 1
    if ($line) { return [Convert]::ToInt32($line.Matches[0].Groups[1].Value, 16) }
    return $null
}

function Get-ActiveOverlayGuid() {
    try {
        $regPath = 'HKLM:\SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes'
        $val = (Get-ItemProperty -Path $regPath -Name 'ActiveOverlayAcPowerScheme' -ErrorAction SilentlyContinue).ActiveOverlayAcPowerScheme
        if ($val -and ($val -match '([0-9a-fA-F-]{36})')) {
            return $Matches[1].ToLowerInvariant()
        }
    } catch {}
    return $defaultBestPerfOverlay
}

function Save-BaselineState([string]$schemeGuid, [string]$overlayGuid, [string]$stateFile) {
    $saved = [ordered]@{
        schemeGuid      = $schemeGuid
        overlayGuid     = $overlayGuid
        schemeOrig      = [ordered]@{}
        overlayOrig     = [ordered]@{}
        overlayExisted  = [ordered]@{}
        supported       = @()
    }
    foreach ($entry in $allKnobs.GetEnumerator()) {
        $name = $entry.Key
        $guid = $entry.Value
        $sVal = Get-HiddenAcValue $schemeGuid $guid
        if ($null -eq $sVal) { continue }
        $saved.supported += $name
        $saved.schemeOrig[$guid] = $sVal
        $oVal = Get-HiddenAcValue $overlayGuid $guid
        if ($null -ne $oVal) {
            $saved.overlayOrig[$guid] = $oVal
        }
        $ovRegKey = "HKLM:\SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes\$overlayGuid\$subProc\$guid"
        $hasAcIdx = $false
        if (Test-Path -LiteralPath $ovRegKey) {
            $props = Get-ItemProperty -LiteralPath $ovRegKey -ErrorAction SilentlyContinue
            if ($props -and ($null -ne $props.PSObject.Properties['ACSettingIndex'])) {
                $hasAcIdx = $true
            }
        }
        $saved.overlayExisted[$guid] = $hasAcIdx
    }
    $saved | ConvertTo-Json -Depth 5 | Set-Content -Encoding utf8 -LiteralPath $stateFile
    return $saved
}

function Restore-BaselineState([System.Collections.IDictionary]$saved) {
    $schemeGuid = $saved.schemeGuid
    $overlayGuid = $saved.overlayGuid
    foreach ($kv in $saved.schemeOrig.GetEnumerator()) {
        $guid = $kv.Key
        $origVal = [int]$kv.Value
        Invoke-PowerCfg @('/setacvalueindex', $schemeGuid, $subProc, $guid, "$origVal") | Out-Null
        if ($saved.overlayOrig.Contains($guid)) {
            Invoke-PowerCfg @('/setacvalueindex', $overlayGuid, $subProc, $guid, "$([int]$saved.overlayOrig[$guid])") | Out-Null
        } else {
            # Reset any temporary Arm override on the overlay, then remove newly-created overlay key if it did not exist originally
            Invoke-PowerCfg @('/setacvalueindex', $overlayGuid, $subProc, $guid, "$origVal") | Out-Null
            if ($saved.overlayExisted.Contains($guid) -and (-not $saved.overlayExisted[$guid])) {
                $ovRegKey = "HKLM:\SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes\$overlayGuid\$subProc\$guid"
                if (Test-Path -LiteralPath $ovRegKey) {
                    Remove-ItemProperty -LiteralPath $ovRegKey -Name 'ACSettingIndex' -ErrorAction SilentlyContinue
                    $remProps = @(Get-ItemProperty -LiteralPath $ovRegKey -ErrorAction SilentlyContinue | ForEach-Object { $_.PSObject.Properties }) |
                        Where-Object { $_.Name -notin @('PSPath','PSParentPath','PSChildName','PSDrive','PSProvider') }
                    if (-not $remProps -and (@(Get-ChildItem -LiteralPath $ovRegKey -ErrorAction SilentlyContinue).Count -eq 0)) {
                        Remove-Item -LiteralPath $ovRegKey -ErrorAction SilentlyContinue
                    }
                }
            }
        }
    }
    Invoke-PowerCfg @('/setactive', $schemeGuid) | Out-Null
    Start-Sleep -Seconds 2

    # Verify effective scheme values match saved baseline
    $mismatches = @()
    foreach ($kv in $saved.schemeOrig.GetEnumerator()) {
        $cur = Get-HiddenAcValue $schemeGuid $kv.Key
        if ($cur -ne [int]$kv.Value) {
            $mismatches += "$($kv.Key): expected=$($kv.Value) actual=$cur"
        }
    }
    if ($mismatches.Count -gt 0) {
        Write-Host (" ERROR - PPM restore mismatch: " + ($mismatches -join '; '))
    }
}

function Apply-PpmOverlay([System.Collections.IDictionary]$saved, [System.Collections.IDictionary]$overrides, [string]$armDir) {
    $schemeGuid = $saved.schemeGuid
    $overlayGuid = $saved.overlayGuid
    $applied = [ordered]@{}
    foreach ($kv in $overrides.GetEnumerator()) {
        $name = $kv.Key
        $val = [int]$kv.Value
        $guid = $allKnobs[$name]
        if (-not $guid -or -not $saved.schemeOrig.Contains($guid)) {
            $applied[$name] = 'unsupported'
            continue
        }
        $r1 = Invoke-PowerCfg @('/setacvalueindex', $schemeGuid, $subProc, $guid, "$val")
        $r2 = Invoke-PowerCfg @('/setacvalueindex', $overlayGuid, $subProc, $guid, "$val")
        if ($r1.ExitCode -ne 0) {
            throw " ERROR - Failed to set $name ($guid) = $val on scheme $schemeGuid"
        }
        $applied[$name] = @{ requested = $val; scheme_rc = $r1.ExitCode; overlay_rc = $r2.ExitCode }
    }
    Invoke-PowerCfg @('/setactive', $schemeGuid) | Out-Null
    Start-Sleep -Seconds 2
    foreach ($kv in $overrides.GetEnumerator()) {
        $guid = $allKnobs[$kv.Key]
        if ($guid -and $applied[$kv.Key] -is [hashtable]) {
            $applied[$kv.Key]['effective_after'] = Get-HiddenAcValue $schemeGuid $guid
            $applied[$kv.Key]['overlay_effective_after'] = Get-HiddenAcValue $overlayGuid $guid
        }
    }
    $applied | ConvertTo-Json -Depth 4 | Set-Content -Encoding utf8 -LiteralPath (Join-Path $armDir 'ppm_applied.json')
    (Invoke-PowerCfg @('/qh', $schemeGuid, $subProc)).Output | Set-Content -Encoding utf8 -LiteralPath (Join-Path $armDir 'ppm_effective.txt')
    (Invoke-PowerCfg @('/qh', $overlayGuid, $subProc)).Output | Set-Content -Encoding utf8 -LiteralPath (Join-Path $armDir 'ppm_overlay_effective.txt')
}

# 1. Discover MSVC ARM64 toolchain via vswhere.exe
$vswhere = (Get-Command vswhere.exe -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (-not $vswhere) {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
}
if (-not (Test-Path -LiteralPath $vswhere)) {
    throw ' ERROR - Cannot locate vswhere.exe'
}
$vsPath = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.ARM64 -property installationPath
if (-not $vsPath) {
    throw ' ERROR - Missing MSVC ARM64 toolchain'
}
$devCmd = Join-Path $vsPath 'Common7\Tools\VsDevCmd.bat'
if (-not (Test-Path -LiteralPath $devCmd)) {
    throw " ERROR - Missing VsDevCmd.bat at $devCmd"
}
Write-Host "Using ARM64 toolchain: $devCmd"

# 2. Build native ARM64 benchmark binary once in a clean temp dir
$work = New-Item -ItemType Directory -Force -Path (Join-Path $env:TEMP ("core-freq-unlock-" + [Guid]::NewGuid()))
$exePath = Join-Path $work.FullName 'core_freq_sweep.exe'
$wprInstance = 'HoblCoreFreqPpm'
$wprStarted = $false
$savedState = $null
$ppmModified = $false
$runSw = [System.Diagnostics.Stopwatch]::StartNew()

try {
    $asmSrc = Join-Path $PSScriptRoot 'core_freq_kernels.asm'
    $cSrc   = Join-Path $PSScriptRoot 'core_freq_sweep.c'
    Push-Location -LiteralPath $work.FullName
    try {
        & $env:ComSpec /d /c "call `"$devCmd`" -arch=arm64 >nul 2>nul && armasm64 -nologo `"$asmSrc`" kernels.obj && cl /nologo /std:c11 /O2 /MT `"$cSrc`" kernels.obj powrprof.lib /link /INCREMENTAL:NO /OUT:core_freq_sweep.exe"
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $exePath)) {
            throw " ERROR - core_freq_sweep build failed (exit $LASTEXITCODE)"
        }
    } finally {
        Pop-Location
    }

    # 3. Record active power scheme & overlay baseline BEFORE any changes
    $activeRes = Invoke-PowerCfg @('/getactivescheme')
    if ($activeRes.ExitCode -ne 0) {
        throw ' ERROR - powercfg /getactivescheme failed'
    }
    $activeText = ($activeRes.Output | Out-String)
    $schemeGuid = if ($activeText -match '([0-9a-fA-F-]{36})') { $Matches[1] } else { 'SCHEME_CURRENT' }
    $overlayGuid = Get-ActiveOverlayGuid
    Write-Host "Active scheme=$schemeGuid overlay=$overlayGuid"

    (Invoke-PowerCfg @('/qh', $schemeGuid, $subProc)).Output | Set-Content -Encoding utf8 -LiteralPath (Join-Path $OutDir 'ppm_baseline_scheme.txt')
    (Invoke-PowerCfg @('/qh', $overlayGuid, $subProc)).Output | Set-Content -Encoding utf8 -LiteralPath (Join-Path $OutDir 'ppm_baseline_overlay.txt')
    $savedState = Save-BaselineState $schemeGuid $overlayGuid (Join-Path $OutDir 'saved_state.json')

    # 4. Start lightweight named WPR session for Microsoft-Windows-Kernel-Processor-Power (no SystemCollector conflict!)
    if (-not $SkipEtw) {
        $wpr = (Get-Command wpr.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
        $wprp = Join-Path $PSScriptRoot 'core_freq_ppm.wprp'
        if (-not $wpr -or -not (Test-Path -LiteralPath $wprp)) {
            throw " ERROR - Missing wpr.exe ($wpr) or profile ($wprp)"
        }
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            & $wpr -cancel -instancename $wprInstance *> $null
            & $wpr -start "${wprp}!PpmOnly.Verbose" -filemode -instancename $wprInstance *> (Join-Path $OutDir 'wpr-start.txt')
            $wprStartRc = $LASTEXITCODE
        } finally {
            $ErrorActionPreference = $prevEap
        }
        if ($wprStartRc -ne 0) {
            throw " ERROR - WPR PpmOnly start failed (exit $wprStartRc); see wpr-start.txt"
        }
        $wprStarted = $true
        Write-Host "Started WPR instance '$wprInstance' -> Kernel-Processor-Power + Kernel-Power"
    }

    function Run-Sweep([string]$armName, [string]$mode, [string]$cpus, [string]$qos = 'default', [string]$prio = 'high') {
        $armDir = Join-Path $OutDir $armName
        New-Item -ItemType Directory -Force -Path $armDir | Out-Null
        Write-Host "=== Running $armName (mode=$mode cpus=$cpus qos=$qos prio=$prio) ==="
        & $exePath $armDir --arm $armName --mode $mode --cpus $cpus --qos $qos --priority $prio | Out-Host
        if ($LASTEXITCODE -ne 0) {
            throw " ERROR - core_freq_sweep.exe failed on $armName (exit $LASTEXITCODE)"
        }
        return $armDir
    }

    if ($SmokeOnly) {
        Run-Sweep 'smoke_quick' 'quick' 'reps' 'default' 'high' | Out-Null
        Run-Sweep 'smoke_full_subset' 'full' 'subset:0,1,2' 'default' 'high' | Out-Null
        Run-Sweep 'smoke_qos_high' 'qos' 'reps' 'high' 'high' | Out-Null
        Run-Sweep 'smoke_qos_eco' 'qos' 'reps' 'eco' 'normal' | Out-Null
        $runSw.Stop()
        $elapsedSec = [math]::Round($runSw.Elapsed.TotalSeconds, 3)
        @(
            "metric,value"
            "scenario_runtime,$elapsedSec"
            "architecture,$($env:PROCESSOR_ARCHITECTURE)"
        ) | Set-Content -Encoding utf8 -LiteralPath (Join-Path $OutDir 'core_freq_unlock_results.csv')
        Write-Host "SmokeOnly completed cleanly (scenario_runtime=${elapsedSec}s)."
        return
    }

    # Define cumulative PPM arm overrides
    $arm1Knobs = @{
        CPMINCORES  = 100
        CPMINCORES1 = 100
    }
    $arm2Knobs = $arm1Knobs + @{
        PERFEPP          = 0
        PERFEPP1         = 0
        PERFEPP2         = 0
        LATENCYHINTEPP   = 0
        LATENCYHINTEPP1  = 0
        LATENCYHINTEPP2  = 0
        SCHEDPOLICY      = 2
        SHORTSCHEDPOLICY = 2
    }
    $arm3Knobs = $arm2Knobs + @{
        PERFBOOSTPOL            = 100
        PERFBOOSTMODE           = 2
        HETEROCONTAINMENTPOLICY = 0
        HETEROCLASS1INITIALPERF = 100
        LATENCYHINTPERF         = 100
        LATENCYHINTPERF1        = 100
        LATENCYHINTPERF2        = 100
    }
    $arm4aKnobs = $arm3Knobs + @{
        PROCTHROTTLEMIN  = 100
        PROCTHROTTLEMIN1 = 100
        PROCTHROTTLEMIN2 = 100
        PERFAUTONOMOUS   = 1
    }
    $arm4bKnobs = $arm4aKnobs.Clone()
    $arm4bKnobs['PERFAUTONOMOUS'] = 0

    # Arm 0: Baseline (default AC + Best Performance, reproduces Plan 20311)
    $d0 = Run-Sweep 'arm0_baseline' 'full' 'pcores' 'default' 'high'
    (Invoke-PowerCfg @('/qh', $schemeGuid, $subProc)).Output | Set-Content -Encoding utf8 -LiteralPath (Join-Path $d0 'ppm_effective.txt')

    if (-not $SkipPpmChanges) {
        $ppmModified = $true

        # Arm 1: Unpark only
        $d1 = Join-Path $OutDir 'arm1_unpark'
        New-Item -ItemType Directory -Force -Path $d1 | Out-Null
        Apply-PpmOverlay $savedState $arm1Knobs $d1
        Run-Sweep 'arm1_unpark' 'full' 'pcores' 'default' 'high' | Out-Null

        # Arm 2: Unpark + Zero all EPP + SchedPolicy=2 (Plan 20391 superset)
        $d2 = Join-Path $OutDir 'arm2_epp0'
        New-Item -ItemType Directory -Force -Path $d2 | Out-Null
        Apply-PpmOverlay $savedState $arm2Knobs $d2
        Run-Sweep 'arm2_epp0' 'full' 'pcores' 'default' 'high' | Out-Null

        # Arm 3: Arm 2 + BoostPol=100 + HeteroContainment=0
        $d3 = Join-Path $OutDir 'arm3_boost100_nohetero'
        New-Item -ItemType Directory -Force -Path $d3 | Out-Null
        Apply-PpmOverlay $savedState $arm3Knobs $d3
        Run-Sweep 'arm3_boost100_nohetero' 'full' 'pcores' 'default' 'high' | Out-Null

        # Arm 4a: Arm 3 + MinPerf=100% (keep Autonomous=1) - quick isolation on representative tiers + all_pcores
        $d4a = Join-Path $OutDir 'arm4a_min100_auto1'
        New-Item -ItemType Directory -Force -Path $d4a | Out-Null
        Apply-PpmOverlay $savedState $arm4aKnobs $d4a
        Run-Sweep 'arm4a_min100_auto1' 'quick' 'reps' 'default' 'high' | Out-Null

        # Arm 4b: Arm 3 + MinPerf=100% + Autonomous=0 (OS-driven P-states)
        $d4b = Join-Path $OutDir 'arm4b_min100_auto0'
        New-Item -ItemType Directory -Force -Path $d4b | Out-Null
        Apply-PpmOverlay $savedState $arm4bKnobs $d4b
        Run-Sweep 'arm4b_min100_auto0' 'full' 'pcores' 'default' 'high' | Out-Null

        # Arm 5a: Restored Baseline + Process/Thread QoS & Workload-Mix isolation
        Restore-BaselineState $savedState
        Run-Sweep 'arm5a_base_qos_high_hi' 'qos' 'reps' 'high' 'high' | Out-Null
        Run-Sweep 'arm5a_base_qos_high_norm' 'qos' 'reps' 'high' 'normal' | Out-Null
        Run-Sweep 'arm5a_base_qos_eco_norm' 'qos' 'reps' 'eco' 'normal' | Out-Null

        # Arm 5b: Arm 2 (EPP=0) + Process/Thread QoS & Workload-Mix isolation
        $d5b = Join-Path $OutDir 'arm5b_epp0_qos_high_hi'
        New-Item -ItemType Directory -Force -Path $d5b | Out-Null
        Apply-PpmOverlay $savedState $arm2Knobs $d5b
        Run-Sweep 'arm5b_epp0_qos_high_hi' 'qos' 'reps' 'high' 'high' | Out-Null
        Run-Sweep 'arm5b_epp0_qos_eco_norm' 'qos' 'reps' 'eco' 'normal' | Out-Null

        # Final Restore + Arm 0b restore sanity check (proves clean restore & zero thermal drift)
        Restore-BaselineState $savedState
        $ppmModified = $false
        $d0b = Run-Sweep 'arm0b_restore_check' 'quick' 'reps' 'default' 'high'
        (Invoke-PowerCfg @('/qh', $schemeGuid, $subProc)).Output | Set-Content -Encoding utf8 -LiteralPath (Join-Path $d0b 'ppm_effective.txt')
    }

    # Build a combined summary table across all solo_sweep.csv arms for quick console inspection
    $summaryRows = @()
    foreach ($csv in (Get-ChildItem -LiteralPath $OutDir -Recurse -Filter 'solo_sweep.csv' | Sort-Object FullName)) {
        $summaryRows += Import-Csv -LiteralPath $csv.FullName
    }
    if ($summaryRows.Count -gt 0) {
        $summaryPath = Join-Path $OutDir 'summary_solo_all_arms.csv'
        $summaryRows | Export-Csv -NoTypeInformation -LiteralPath $summaryPath
        Write-Host '=== COMBINED SOLO SUMMARY (arm, cpu, sched, ghz_100ms, ghz_400ms_med, ghz_1500ms) ==='
        $summaryRows | ForEach-Object {
            Write-Host ("{0,-24} cpu={1,2} sched={2} parked={3} 100ms={4} 400ms={5} 1500ms={6} chase_cyc={7}" -f $_.arm, $_.cpu, $_.sched_class, $_.parked_init, $_.ghz_100ms, $_.ghz_400ms_med, $_.ghz_1500ms, $_.chase4k_cycles)
        }
    }
    $mcRows = @()
    foreach ($csv in (Get-ChildItem -LiteralPath $OutDir -Recurse -Filter 'multicore_droop.csv' | Sort-Object FullName)) {
        $mcRows += Import-Csv -LiteralPath $csv.FullName
    }
    if ($mcRows.Count -gt 0) {
        $mcRows | Export-Csv -NoTypeInformation -LiteralPath (Join-Path $OutDir 'summary_multicore_all_arms.csv')
    }
    $qosRows = @()
    foreach ($csv in (Get-ChildItem -LiteralPath $OutDir -Recurse -Filter 'qos_mix.csv' | Sort-Object FullName)) {
        $qosRows += Import-Csv -LiteralPath $csv.FullName
    }
    if ($qosRows.Count -gt 0) {
        $qosRows | Export-Csv -NoTypeInformation -LiteralPath (Join-Path $OutDir 'summary_qos_mix.csv')
    }
    $runSw.Stop()
    $elapsedSec = [math]::Round($runSw.Elapsed.TotalSeconds, 3)
    @(
        "metric,value"
        "scenario_runtime,$elapsedSec"
        "architecture,$($env:PROCESSOR_ARCHITECTURE)"
    ) | Set-Content -Encoding utf8 -LiteralPath (Join-Path $OutDir 'core_freq_unlock_results.csv')
    Write-Host "=== METRICS SUMMARY: scenario_runtime=${elapsedSec}s architecture=$($env:PROCESSOR_ARCHITECTURE) ==="
} finally {
    if ($ppmModified -and $savedState) {
        try {
            Write-Host 'Restoring original PPM settings in finally...'
            Restore-BaselineState $savedState
        } catch {
            Write-Host " ERROR - Failed to restore PPM settings: $_"
        }
    }
    if ($wprStarted) {
        $wpr = (Get-Command wpr.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
        $etlPath = Join-Path $OutDir 'core_freq_unlock_ppm.etl'
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            & $wpr -stop $etlPath -compress -instancename $wprInstance *> (Join-Path $OutDir 'wpr-stop.txt')
            $wprStopRc = $LASTEXITCODE
        } finally {
            $ErrorActionPreference = $prevEap
        }
        if ($wprStopRc -ne 0) {
            Write-Host " ERROR - WPR stop failed (exit $wprStopRc); see wpr-stop.txt"
        } else {
            $lenMB = if (Test-Path -LiteralPath $etlPath) { [math]::Round((Get-Item -LiteralPath $etlPath).Length / 1MB, 2) } else { 0 }
            Write-Host "Saved PPM ETW trace: $etlPath ($lenMB MB)"
        }
    }
    Remove-Item -LiteralPath $work.FullName -Recurse -Force -ErrorAction SilentlyContinue
}
