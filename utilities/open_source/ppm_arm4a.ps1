# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

param([Parameter(Mandatory)][ValidateSet('Apply', 'Finish', 'Restore')][string]$Action)

$ErrorActionPreference = 'Stop'
$subProc = '54533251-82be-4824-96c1-47b60b740d00'
$overlay = 'ded574b5-45a0-4f42-8737-46345c09c238'
# hobl_data is cleared between scenarios. Keep the recovery record next to the tool instead.
$journal = Join-Path $PSScriptRoot 'ppm_arm4a.pending.json'
$dataDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'hobl_data\ppm_core_parking_epp_sched'

# Cumulative policy from core_freq_unlock.ps1, arm4a_min100_auto1. Resolve the
# actual setting GUIDs from the two powercfg snapshots, not the legacy tool.
$targets = [ordered]@{
    CPMINCORES = 100; CPMINCORES1 = 100
    PERFEPP = 0; PERFEPP1 = 0; PERFEPP2 = 0
    LATENCYHINTEPP = 0; LATENCYHINTEPP1 = 0; LATENCYHINTEPP2 = 0
    SCHEDPOLICY = 2; SHORTSCHEDPOLICY = 2
    PERFBOOSTPOL = 100; PERFBOOSTMODE = 2
    HETEROCONTAINMENTPOLICY = 0; HETEROCLASS1INITIALPERF = 100
    LATENCYHINTPERF = 100; LATENCYHINTPERF1 = 100; LATENCYHINTPERF2 = 100
    PROCTHROTTLEMIN = 100; PROCTHROTTLEMIN1 = 100; PROCTHROTTLEMIN2 = 100
    PERFAUTONOMOUS = 1
}

function Invoke-PowerCfg {
    $output = & powercfg.exe @args 2>&1
    if ($LASTEXITCODE -ne 0) { throw "powercfg $args failed ($LASTEXITCODE): $output" }
    return $output
}

function Get-ActiveScheme {
    $text = (Invoke-PowerCfg /getactivescheme) -join "`n"
    if ($text -notmatch '([a-f0-9-]{36})') { throw 'Cannot identify the active power scheme' }
    return ([guid]$Matches[1]).ToString()
}

function Assert-ActivePolicy([string]$Scheme) {
    $active = Get-ItemPropertyValue -LiteralPath 'HKLM:\SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes' -Name ActiveOverlayAcPowerScheme
    if ([guid]$active -ne [guid]$overlay -or (Get-ActiveScheme) -ne $Scheme) {
        throw 'Arm 4a requires the active scheme and Best Performance AC overlay'
    }
}

function Read-Layer([string]$Layer, [string]$File) {
    $lines = Invoke-PowerCfg /qh $Layer $subProc
    $lines | Set-Content -LiteralPath (Join-Path $dataDir $File) -Encoding utf8
    $text = $lines -join "`n"
    if ($text -notmatch "Power Scheme GUID:\s*$Layer\b") { throw "Unexpected scheme in $File" }
    $values = @{}
    foreach ($block in ($text -split 'Power Setting GUID:')) {
        if ($block -notmatch '^\s*([a-f0-9-]{36})') { continue }
        $id = ([guid]$Matches[1]).ToString()
        if ($block -notmatch 'GUID Alias:\s*(\w+)') { continue }
        $name = $Matches[1]
        if (!$targets.Contains($name)) { continue }
        if ($block -notmatch 'Current AC Power Setting Index:\s*0x([a-f0-9]+)') { throw "Missing AC index for $name in $File" }
        $values.Add($name, @{ id = $id; value = [Convert]::ToInt32($Matches[1], 16) })
    }
    # Never create an override whose previous value we cannot restore.
    foreach ($name in $targets.Keys) {
        if (!$values.ContainsKey($name)) { throw "Missing $name in $File" }
    }
    return $values
}

function Read-Policy([string]$Scheme, [string]$Phase) {
    $base = Read-Layer $Scheme "ppm_$Phase.txt"
    $mode = Read-Layer $overlay "ppm_overlay_$Phase.txt"
    $seen = @{}
    foreach ($name in $targets.Keys) {
        $id = $base[$name].id
        if ($mode[$name].id -ne $id) { throw "Mismatched GUID for $name" }
        $seen.Add($id, $name)
    }
    return @{ scheme = $base; overlay = $mode }
}

function Assert-Values($Actual, $Expected) {
    foreach ($row in $Expected) {
        foreach ($side in 'scheme', 'overlay') {
            $v = $Actual[$side][$row.name]
            if ($v.id -ne $row.id -or $v.value -ne $row.$side) {
                throw "Arm 4a $side $($row.name): expected $($row.$side), observed $($v.value)"
            }
        }
    }
}

function Get-DesiredValues($Original) {
    foreach ($row in $Original) {
        @{ name = $row.name; id = $row.id; scheme = $targets[$row.name]; overlay = $targets[$row.name] }
    }
}

function Restore-Policy([switch]$CheckEnd) {
    $saved = Get-Content -LiteralPath $journal -Raw | ConvertFrom-Json
    $scheme = ([guid]$saved.schemeGuid).ToString()
    if ($saved.overlayGuid -ne $overlay -or $saved.settings.Count -ne $targets.Count) { throw 'Invalid recovery record' }
    $names = @{}; $ids = @{}
    foreach ($row in $saved.settings) {
        if (!$targets.Contains($row.name) -or $null -eq $row.scheme -or $null -eq $row.overlay) {
            throw 'Incomplete recovery record'
        }
        $names.Add($row.name, $true)
        $ids.Add(([guid]$row.id).ToString(), $true)
    }
    # The power_mode callback may already have switched overlays. Check the
    # stored values for both original GUIDs, but restore even if they drifted.
    $endError = $null
    if ($CheckEnd) {
        try { Assert-Values (Read-Policy $scheme 'end') (Get-DesiredValues $saved.settings) }
        catch { $endError = $_.Exception.Message }
    }
    $errors = @()
    foreach ($row in $saved.settings) {
        foreach ($side in 'scheme', 'overlay') {
            $layer = if ($side -eq 'scheme') { $scheme } else { $overlay }
            try {
                Invoke-PowerCfg /setacvalueindex $layer $subProc ([guid]$row.id) ([int]$row.$side) | Out-Null
            } catch { $errors += $_.Exception.Message }
        }
    }
    # The separate power_mode tool owns overlay selection. Do not switch back
    # to an old active scheme if another process changed it during the test.
    if ((Get-ActiveScheme) -ne $scheme) { throw "Active scheme changed; check $journal" }
    Invoke-PowerCfg /setactive $scheme | Out-Null
    Start-Sleep -Seconds 1
    $actual = Read-Policy $scheme 'restored'
    if ($errors) { throw ($errors -join '; ') }
    Assert-Values $actual $saved.settings
    Remove-Item -LiteralPath $journal -Force
    Write-Host 'PPM ARM4A RESTORED: 21 scheme and 21 overlay AC values verified'
    if ($endError) { throw "Arm 4a end check failed before restoration: $endError" }
}

if ($Action -eq 'Restore' -and !(Test-Path -LiteralPath $journal)) { return }
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
if ($Action -eq 'Restore') { Restore-Policy; return }
if ($Action -eq 'Finish') { Restore-Policy -CheckEnd; return }
if (Test-Path -LiteralPath $journal) { throw "Pending Arm 4a restore: $journal" }
$scheme = Get-ActiveScheme
Assert-ActivePolicy $scheme
$before = Read-Policy $scheme 'before'
$original = foreach ($name in $targets.Keys) {
    @{ name = $name; id = $before.scheme[$name].id
       scheme = $before.scheme[$name].value; overlay = $before.overlay[$name].value }
}
$desired = Get-DesiredValues $original
# File.Move fails rather than overwriting an existing recovery record.
$tmp = "$journal.$PID.tmp"
@{ schemeGuid = $scheme; overlayGuid = $overlay; settings = $original } |
    ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $tmp -Encoding utf8
[IO.File]::Move($tmp, $journal)
try {
    foreach ($row in $desired) {
        Invoke-PowerCfg /setacvalueindex $scheme $subProc $row.id $row.scheme | Out-Null
        Invoke-PowerCfg /setacvalueindex $overlay $subProc $row.id $row.overlay | Out-Null
    }
    Invoke-PowerCfg /setactive $scheme | Out-Null
    Start-Sleep -Seconds 2
    Assert-ActivePolicy $scheme
    Assert-Values (Read-Policy $scheme 'after') $desired
    Write-Host 'PPM ARM4A APPLIED: 21 scheme and 21 overlay AC values verified'
} catch {
    $message = $_.Exception.Message
    try { Restore-Policy } catch { throw "Apply failed: $message. Restore failed: $_. Check $journal" }
    throw "Arm 4a rolled back: $message"
}
