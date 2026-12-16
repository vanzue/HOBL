# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

param(
    [Parameter(Mandatory)][ValidateSet('Apply', 'Restore')][string]$Action,
    [ValidateRange(0, 100)][int]$CpMinCores = 100,
    [ValidateRange(0, 100)][int]$Epp = 0,
    [ValidateRange(0, 5)][int]$SchedPolicy = 2
)

$ErrorActionPreference = 'Stop'

$scriptDrive = Split-Path -Qualifier $PSScriptRoot
$dataDir = Join-Path "$scriptDrive\hobl_data" 'ppm_core_parking_epp_sched'
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
$stateFile = Join-Path $dataDir 'saved_state.json'

$subProc = '54533251-82be-4824-96c1-47b60b740d00'
$bestPerfOverlay = 'ded574b5-45a0-4f42-8737-46345c09c238'

$targets = @(
    @{ Name = 'CPMINCORES';       Guid = '0cc5b647-c1df-4637-891a-dec35c318583'; Value = $CpMinCores  },
    @{ Name = 'CPMINCORES1';      Guid = '0cc5b647-c1df-4637-891a-dec35c318584'; Value = $CpMinCores  },
    @{ Name = 'PERFEPP';          Guid = '36687f9e-e3a5-4dbf-b1dc-15eb381c6863'; Value = $Epp         },
    @{ Name = 'PERFEPP1';         Guid = '36687f9e-e3a5-4dbf-b1dc-15eb381c6864'; Value = $Epp         },
    @{ Name = 'PROCTHROTTLEMIN';  Guid = '893dee8e-2bef-41e0-89c6-b55d0929964c'; Value = 100          },
    @{ Name = 'PROCTHROTTLEMIN1'; Guid = '893dee8e-2bef-41e0-89c6-b55d0929964d'; Value = 100          },
    @{ Name = 'PROCTHROTTLEMIN2'; Guid = '893dee8e-2bef-41e0-89c6-b55d0929964e'; Value = 100          },
    @{ Name = 'SCHEDPOLICY';      Guid = '93b8b6dc-0698-4d1c-9ee4-0644e900c85d'; Value = $SchedPolicy },
    @{ Name = 'SHORTSCHEDPOLICY'; Guid = 'bae08b81-2d5e-4688-ad6a-132433566544'; Value = $SchedPolicy }
)

if (-not ('HoblCpuSetProbe' -as [type])) {
    Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

public static class HoblCpuSetProbe {
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetSystemCpuSetInformation(IntPtr info, uint bufLen, out uint retLen, IntPtr proc, uint flags);

    public static string DumpParked() {
        uint len = 0;
        GetSystemCpuSetInformation(IntPtr.Zero, 0, out len, IntPtr.Zero, 0);
        if (len == 0) return " ERROR - GetSystemCpuSetInformation returned len=0";
        IntPtr buf = Marshal.AllocHGlobal((int)len);
        try {
            if (!GetSystemCpuSetInformation(buf, len, out len, IntPtr.Zero, 0)) {
                return " ERROR - GetSystemCpuSetInformation failed";
            }
            var lines = new List<string>();
            int parkedCount = 0, total = 0;
            uint off = 0;
            while (off < len) {
                uint size = (uint)Marshal.ReadInt32(buf, (int)off);
                uint type = (uint)Marshal.ReadInt32(buf, (int)off + 4);
                if (type == 0) {
                    byte cpu   = Marshal.ReadByte(buf, (int)off + 14);
                    byte llc   = Marshal.ReadByte(buf, (int)off + 16);
                    byte eff   = Marshal.ReadByte(buf, (int)off + 18);
                    byte flags = Marshal.ReadByte(buf, (int)off + 19);
                    byte sched = Marshal.ReadByte(buf, (int)off + 20);
                    int parked = flags & 1;
                    if (parked != 0) parkedCount++;
                    total++;
                    lines.Add(string.Format("cpu={0:D2} eff={1} sched={2} llc={3:D2} parked={4}", cpu, eff, sched, llc, parked));
                }
                if (size == 0) break;
                off += size;
            }
            lines.Insert(0, string.Format("SUMMARY: total={0} parked={1} awake={2}", total, parkedCount, total - parkedCount));
            return string.Join("\n", lines);
        } finally {
            Marshal.FreeHGlobal(buf);
        }
    }
}
"@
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

if ($Action -eq 'Apply') {
    $activeRes = Invoke-PowerCfg @('/getactivescheme')
    if ($activeRes.ExitCode -ne 0) {
        Write-Host " ERROR - powercfg /getactivescheme failed."
        exit 1
    }
    $activeLine = ($activeRes.Output | Out-String)
    $schemeGuid = if ($activeLine -match '([0-9a-fA-F-]{36})') { $Matches[1] } else { 'SCHEME_CURRENT' }

    $overlayGuid = $bestPerfOverlay
    try {
        $reg = Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes' -Name 'ActiveOverlayAcPowerScheme' -ErrorAction SilentlyContinue
        if ($reg -and $reg.ActiveOverlayAcPowerScheme -and $reg.ActiveOverlayAcPowerScheme -ne '00000000-0000-0000-0000-000000000000') {
            $overlayGuid = $reg.ActiveOverlayAcPowerScheme.Trim('{}')
        }
    } catch {}

    (Invoke-PowerCfg @('/qh', $schemeGuid, $subProc)).Output | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir 'ppm_before.txt')
    $parkBefore = [HoblCpuSetProbe]::DumpParked()
    $parkBefore | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir 'parked_before.txt')
    Write-Host "PPM BEFORE ($schemeGuid, overlay=$overlayGuid): $($parkBefore.Split("`n")[0])"

    $saved = @{
        schemeGuid      = $schemeGuid
        effectiveOrig   = @{}
        overlayOrig     = @{}
        overlayApplied  = $true
        overlayGuid     = $overlayGuid
    }

    $toApply = @()
    foreach ($t in $targets) {
        $orig = Get-HiddenAcValue $schemeGuid $t.Guid
        if ($null -eq $orig) {
            Write-Host "Skipping unsupported PPM setting $($t.Name) ($($t.Guid))"
            continue
        }
        $saved.effectiveOrig[$t.Guid] = $orig
        $ovOrig = Get-HiddenAcValue $overlayGuid $t.Guid
        if ($null -ne $ovOrig) {
            $saved.overlayOrig[$t.Guid] = $ovOrig
        }
        $toApply += $t
    }

    # Persist original values BEFORE modifying any setting so crash-recovery Restore always has them
    $saved | ConvertTo-Json -Depth 4 | Set-Content -Encoding utf8 -LiteralPath $stateFile

    foreach ($t in $toApply) {
        $setRes = Invoke-PowerCfg @('/setacvalueindex', $schemeGuid, $subProc, $t.Guid, "$($t.Value)")
        if ($setRes.ExitCode -ne 0) {
            Write-Host " ERROR - Failed to set $($t.Name) on scheme $schemeGuid"
            exit 1
        }
        # Also apply to the active Windows 11 power mode overlay so it does not override scheme values
        Invoke-PowerCfg @('/setacvalueindex', $overlayGuid, $subProc, $t.Guid, "$($t.Value)") | Out-Null
    }
    Invoke-PowerCfg @('/setactive', $schemeGuid) | Out-Null
    Start-Sleep -Seconds 2

    (Invoke-PowerCfg @('/qh', $schemeGuid, $subProc)).Output | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir 'ppm_after.txt')
    (Invoke-PowerCfg @('/qh', $overlayGuid, $subProc)).Output | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir 'ppm_overlay_after.txt')
    $appliedSummary = @()
    foreach ($t in $toApply) {
        $eff = Get-HiddenAcValue $schemeGuid $t.Guid
        $ovEff = Get-HiddenAcValue $overlayGuid $t.Guid
        $appliedSummary += "$($t.Name)=$eff(ov=$ovEff)"
        if ($eff -ne $t.Value) {
            Write-Host " ERROR - PPM setting $($t.Name) ($($t.Guid)) did not take effect: expected $($t.Value), effective=$eff, overlay=$ovEff"
            exit 1
        }
    }
    $parkFinal = [HoblCpuSetProbe]::DumpParked()
    $parkFinal | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir 'parked_after.txt')
    Write-Host "PPM FINAL: $($parkFinal.Split("`n")[0]) | $($appliedSummary -join ', ')"
} elseif ($Action -eq 'Restore') {
    if (-not (Test-Path -LiteralPath $stateFile)) {
        Write-Host "No saved PPM state to restore."
        return
    }
    $saved = Get-Content -Raw -LiteralPath $stateFile | ConvertFrom-Json
    $schemeGuid = $saved.schemeGuid
    $overlayGuid = if ($saved.overlayGuid) { $saved.overlayGuid } else { $bestPerfOverlay }

    foreach ($p in $saved.effectiveOrig.PSObject.Properties) {
        if ($null -ne $p.Value) {
            Invoke-PowerCfg @('/setacvalueindex', $schemeGuid, $subProc, $p.Name, "$([int]$p.Value)") | Out-Null
            if ($saved.overlayApplied) {
                $ovVal = $p.Value
                if ($saved.PSObject.Properties['overlayOrig'] -and $saved.overlayOrig -and $saved.overlayOrig.PSObject.Properties[$p.Name] -and $null -ne $saved.overlayOrig.$($p.Name)) {
                    $ovVal = $saved.overlayOrig.$($p.Name)
                }
                Invoke-PowerCfg @('/setacvalueindex', $overlayGuid, $subProc, $p.Name, "$([int]$ovVal)") | Out-Null
            }
        }
    }
    Invoke-PowerCfg @('/setactive', $schemeGuid) | Out-Null
    Start-Sleep -Seconds 1

    (Invoke-PowerCfg @('/qh', $schemeGuid, $subProc)).Output | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir 'ppm_restored.txt')
    (Invoke-PowerCfg @('/qh', $overlayGuid, $subProc)).Output | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir 'ppm_overlay_restored.txt')
    $parkRestored = [HoblCpuSetProbe]::DumpParked()
    $parkRestored | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir 'parked_restored.txt')
    Remove-Item -LiteralPath $stateFile -Force -ErrorAction SilentlyContinue
    Write-Host "PPM RESTORED: $($parkRestored.Split("`n")[0])"
}
