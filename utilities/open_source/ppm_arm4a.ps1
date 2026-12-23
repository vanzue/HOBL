# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

param([Parameter(Mandatory)][ValidateSet('Apply', 'Finish', 'Restore')][string]$Action,
      [switch]$Recover22440)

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

# For an overlay, powercfg uses PowerWriteACDefaultIndex, not the user scheme
# ACSettingIndex. Read the runtime override separately from OEM/OS defaults.
function Get-OverlayIndex([guid]$Id) {
    $root = Get-Item -LiteralPath "HKLM:\SYSTEM\CurrentControlSet\Control\Power\PowerSettings\$subProc\$Id" -ErrorAction Stop
    $key = $root.OpenSubKey("DefaultPowerSchemeValues\$overlay")
    if ($null -eq $key) { return $null }
    try {
        if ($key.GetValueNames() -notcontains 'OverrideACSettingIndex') { return $null }
        if ($key.GetValueKind('OverrideACSettingIndex') -ne 'DWord') { throw "Invalid overlay AC type: $Id" }
        return $key.GetValue('OverrideACSettingIndex')
    } finally { $key.Dispose() }
}

# Windows-specific PowrProf export: clear ONE runtime AC override through
# the power service. No direct registry edits, global reset or DC changes.
function Clear-OverlayIndex([guid]$Id) {
    if (!('Arm4aPower' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class Arm4aPower {
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    [DllImport("powrprof.dll", ExactSpelling=true)]
    public static extern uint PowerRestoreACDefaultIndex(IntPtr root, ref Guid scheme,
        ref Guid subgroup, ref Guid setting, uint reserved);
}
'@
    }
    $layer = [guid]$overlay; $sub = [guid]$subProc
    $rc = [Arm4aPower]::PowerRestoreACDefaultIndex([IntPtr]::Zero, [ref]$layer, [ref]$sub, [ref]$Id, 0)
    if ($rc) { throw "AC restore API failed for $Id ($rc)" }
}

function Undo-TemporaryIndex([guid]$Id, [int]$Applied) {
    $current = Get-OverlayIndex $Id
    if ($null -eq $current) { return }
    if ($current -ne $Applied) { throw "Unexpected temporary overlay index: $Id" }
    Clear-OverlayIndex $Id
    if ($null -ne (Get-OverlayIndex $Id)) { throw "Overlay override remains: $Id" }
}

function Read-Layer([string]$Layer, [string]$File, $Base) {
    $lines = Invoke-PowerCfg /qh $Layer $subProc
    $lines | Set-Content -LiteralPath (Join-Path $dataDir $File) -Encoding utf8
    $text = $lines -join "`n"
    if ($text -notmatch "Power Scheme GUID:\s*$Layer\b") { throw "Unexpected scheme in $File" }
    if ($text -notmatch "Subgroup GUID:\s*$subProc\b") { throw "Unexpected subgroup in $File" }
    $byId = @{}
    if ($Base) { foreach ($name in $targets.Keys) { $byId.Add($Base[$name].id, $name) } }
    $values = @{}
    foreach ($block in (($text -split 'Power Setting GUID:') | Select-Object -Skip 1)) {
        if ($block -notmatch '^\s*([a-f0-9-]{36})') { throw "Malformed setting in $File" }
        $id = ([guid]$Matches[1]).ToString()
        $name = if ($block -match 'GUID Alias:\s*(\w+)') { $Matches[1] }
        if ($Base -and $byId.ContainsKey($id)) {
            if ($name -and $name -ne $byId[$id]) { throw "Mismatched alias for $id in $File" }
            $name = $byId[$id]
        } elseif (!$name -or !$targets.Contains($name)) { continue }
        elseif ($Base) { throw "Mismatched GUID for $name in $File" }
        # Windows PowerShell 5.1 serializes an if with no output as {}, not null.
        $value = $null
        if ($block -match '(?m)Current AC Power Setting Index:\s*0x([a-f0-9]+)\s*$') {
            $value = [Convert]::ToInt32($Matches[1], 16)
        } elseif (!$Base -or $block -notmatch '(?m)Current AC Power Setting Index:\s*None\s*$') {
            throw "Missing AC index for $name in $File"
        }
        $values.Add($name, @{ id = $id; value = $value })
    }
    if (!$values.Count) { throw "No recognized processor settings in $File" }
    foreach ($name in $targets.Keys) {
        if ($values.ContainsKey($name)) { continue }
        if (!$Base) { throw "Missing $name in $File" }
        $values.Add($name, @{ id = $Base[$name].id; value = $null })
    }
    return $values
}

function Read-Policy([string]$Scheme, [string]$Phase) {
    $base = Read-Layer $Scheme "ppm_$Phase.txt"
    $mode = Read-Layer $overlay "ppm_overlay_$Phase.txt" $base
    $absent = @($targets.Keys | Where-Object { $null -eq $mode[$_].value })
    Write-Host "PPM ARM4A snapshot ${Phase}: absent overlay AC ($($absent.Count)): $($absent -join ',')"
    if ($Phase -in 'before', 'restored', 'legacy', 'recovered') {
        foreach ($name in $targets.Keys) {
            $entry = $mode[$name]
            $stored = Get-OverlayIndex $entry.id
            if ($null -ne $stored -and ($null -eq $entry.value -or $stored -ne $entry.value)) {
                throw "Overlay registry/powercfg disagree for $name"
            }
            $entry.stored = $null -ne $stored
        }
    }
    return @{ scheme = $base; overlay = $mode }
}

function Assert-Values($Actual, $Expected) {
    foreach ($row in $Expected) {
        foreach ($side in 'scheme', 'overlay') {
            $v = $Actual[$side][$row.name]
            if ($v.id -ne $row.id -or $v.value -ne $row.$side -or
                ($side -eq 'overlay' -and $null -ne $row.overlayStored -and $v.stored -ne $row.overlayStored)) {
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

function Get-Fingerprint([string]$Text) {
    $hash = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text))).Replace('-', '') }
    finally { $hash.Dispose() }
}

# Only the explicit migration can consume 22440's legacy journal. Its
# overlayStored flags described the wrong store. Pin the original AC data,
# volume and active scheme instead of treating 22440's residue as a baseline.
function Repair-22440([string]$Scheme) {
    $vol = (Get-Volume -DriveLetter D -ErrorAction Stop).Path
    if ($vol -notmatch 'Volume\{([0-9a-f-]{36})\}' -or
        (Get-Fingerprint $Matches[1].ToLowerInvariant()) -ne '894751e0921ab61d7c4122c3137e8f3d7756351b04bed36aec6c4324fb806f67' -or
        $Scheme -ne '381b4222-f694-41f0-9685-ff5bb260df2e') { throw 'Wrong recovery volume or scheme' }
    $live = Read-Policy $Scheme 'legacy'
    $hasJournal = Test-Path -LiteralPath $journal
    if ($hasJournal) {
        $old = Get-Content -LiteralPath $journal -Raw | ConvertFrom-Json
        if ($old.version -or $old.overlayGuid -ne $overlay -or $old.schemeGuid -ne $Scheme -or
            $old.settings.Count -ne 21) { throw 'Unexpected recovery journal' }
        $rows = $old.settings
    } else {
        # A missing journal is safe only if all live values already match the original.
        $rows = foreach ($name in $targets.Keys) {
            @{name=$name; id=$live.scheme[$name].id; scheme=$live.scheme[$name].value; overlay=$live.overlay[$name].value}
        }
    }
    $canonical = foreach ($r in $rows) { "$($r.name):$($r.id):$($r.scheme):$($r.overlay)" }
    if ((Get-Fingerprint ($canonical -join ';')) -ne 'a206ced41edf60e6e3f0a1ce109a3802464de5e52d69141b113c3429ba6e3ae4') {
        throw 'No matching 22440 baseline; refusing recovery'
    }
    foreach ($r in $rows) {
        $n = $r.name; $v = $live.overlay[$n]
        if ($live.scheme[$n].id -ne $r.id -or $live.scheme[$n].value -ne $r.scheme -or
            ($v.value -ne $r.overlay -and ($v.value -ne $targets[$n] -or !$v.stored))) {
            throw "22440 recovery: unexpected state for $n"
        }
    }
    if ($hasJournal) {
        Copy-Item -LiteralPath $journal -Destination (Join-Path $dataDir 'ppm_legacy_journal.json')
        $repairErrors = @()
        foreach ($r in $rows) {
            if ($live.overlay[$r.name].value -eq $r.overlay) { continue }
            try {
                if ((Get-OverlayIndex $r.id) -ne $targets[$r.name]) { throw "Overlay drift: $($r.name)" }
                if ($null -eq $r.overlay) { Undo-TemporaryIndex $r.id $targets[$r.name] }
                else { Invoke-PowerCfg /setacvalueindex $overlay $subProc $r.id ([int]$r.overlay) | Out-Null }
            } catch { $repairErrors += $_.Exception.Message }
        }
        if ((Get-ActiveScheme) -ne $Scheme) { throw 'Active scheme changed during recovery' }
        Invoke-PowerCfg /setactive $Scheme | Out-Null
        Start-Sleep -Seconds 1
        $restored = Read-Policy $Scheme 'recovered'
        if ($repairErrors) { throw ($repairErrors -join '; ') }
        foreach ($r in $rows) {
            # The old storage metadata was unreliable. Verify actual AC state including null.
            $r.PSObject.Properties.Remove('overlayStored')
        }
        Assert-Values $restored $rows
        Remove-Item -LiteralPath $journal -Force
    }
    Write-Host 'PPM ARM4A RECOVERED 22440: original 21+21 AC states verified'
}

function Restore-Policy([switch]$CheckEnd) {
    $saved = Get-Content -LiteralPath $journal -Raw | ConvertFrom-Json
    if ($saved.version -ne 2) { throw 'Legacy journal requires explicit verified recovery' }
    $scheme = ([guid]$saved.schemeGuid).ToString()
    if ($saved.overlayGuid -ne $overlay -or $saved.settings.Count -ne $targets.Count) { throw 'Invalid recovery record' }
    $names = @{}; $ids = @{}
    foreach ($row in $saved.settings) {
        if (!$targets.Contains($row.name) -or $null -eq $row.scheme -or
            $row.overlayStored -isnot [bool] -or
            ($null -eq $row.overlay -and $false -ne $row.overlayStored)) {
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
                if ($side -eq 'overlay' -and $false -eq $row.overlayStored) {
                    Undo-TemporaryIndex $row.id $targets[$row.name]
                } else {
                    Invoke-PowerCfg /setacvalueindex $layer $subProc ([guid]$row.id) ([int]$row.$side) | Out-Null
                }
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
    Write-Host 'PPM ARM4A RESTORED: 21 scheme and 21 overlay AC states verified'
    if ($endError) { throw "Arm 4a end check failed before restoration: $endError" }
}

if ($Action -eq 'Restore' -and !(Test-Path -LiteralPath $journal)) { return }
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
if ($Action -eq 'Restore') { Restore-Policy; return }
if ($Action -eq 'Finish') { Restore-Policy -CheckEnd; return }
$scheme = Get-ActiveScheme
Assert-ActivePolicy $scheme
if ($Recover22440) { Repair-22440 $scheme; Assert-ActivePolicy $scheme }
if (Test-Path -LiteralPath $journal) { throw "Pending Arm 4a restore: $journal" }
$before = Read-Policy $scheme 'before'
$original = foreach ($name in $targets.Keys) {
    @{ name = $name; id = $before.scheme[$name].id
       scheme = $before.scheme[$name].value; overlay = $before.overlay[$name].value
       overlayStored = $before.overlay[$name].stored }
}
$original | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $dataDir 'ppm_original.json') -Encoding utf8
$desired = Get-DesiredValues $original
# File.Move fails rather than overwriting an existing recovery record.
$tmp = "$journal.$PID.tmp"
@{ version = 2; schemeGuid = $scheme; overlayGuid = $overlay; settings = $original } |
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
