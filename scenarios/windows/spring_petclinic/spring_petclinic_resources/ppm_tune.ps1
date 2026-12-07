# Copyright (c) Microsoft. Licensed under the MIT license.
param(
    [Parameter(Mandatory)][ValidateSet('Apply','Restore')][string]$Action
)
$ErrorActionPreference = 'Stop'

$scriptDrive = Split-Path -Qualifier $PSScriptRoot
$dataDir = Join-Path "$scriptDrive\hobl_data" 'ppm_tune'
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
$stateFile = Join-Path $dataDir 'saved_state.json'

$subProc = '54533251-82be-4824-96c1-47b60b740d00'
$bestPerfOverlay = 'ded574b5-45a0-4f42-8737-46345c09c238'

$targets = @(
    @{ Name = 'CPMINCORES';       Guid = '0cc5b647-c1df-4637-891a-dec35c318583'; Value = 100 },
    @{ Name = 'CPMINCORES1';      Guid = '0cc5b647-c1df-4637-891a-dec35c318584'; Value = 100 },
    @{ Name = 'PERFEPP';          Guid = '36687f9e-e3a5-4dbf-b1dc-15eb381c6863'; Value = 0   },
    @{ Name = 'PERFEPP1';         Guid = '36687f9e-e3a5-4dbf-b1dc-15eb381c6864'; Value = 0   },
    @{ Name = 'SCHEDPOLICY';      Guid = '93b8b6dc-0698-4d1c-9ee4-0644e900c85d'; Value = 2   },
    @{ Name = 'SHORTSCHEDPOLICY'; Guid = 'bae08b81-2d5e-4688-ad6a-132433566544'; Value = 2   }
)

Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

public static class CpuSetProbe {
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetSystemCpuSetInformation(IntPtr info, uint bufLen, out uint retLen, IntPtr proc, uint flags);

    public static string DumpParked() {
        uint len = 0;
        GetSystemCpuSetInformation(IntPtr.Zero, 0, out len, IntPtr.Zero, 0);
        if (len == 0) return "ERROR: len=0";
        IntPtr buf = Marshal.AllocHGlobal((int)len);
        try {
            if (!GetSystemCpuSetInformation(buf, len, out len, IntPtr.Zero, 0)) return "ERROR: call failed";
            var lines = new List<string>();
            int parkedCount = 0, total = 0;
            uint off = 0;
            while (off < len) {
                uint size = (uint)Marshal.ReadInt32(buf, (int)off);
                uint type = (uint)Marshal.ReadInt32(buf, (int)off + 4);
                if (type == 0) {
                    // SYSTEM_CPU_SET_INFORMATION.CpuSet layout (after 8-byte header):
                    // +0 Id(4), +4 Group(2), +6 LogicalProcessorIndex(1), +7 CoreIndex(1),
                    // +8 LastLevelCacheIndex(1), +9 NumaNodeIndex(1), +10 EfficiencyClass(1), +11 AllFlags(1), +12 SchedulingClass(1)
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
"@ -ErrorAction SilentlyContinue

function Get-AcValue([string]$scheme, [string]$settingGuid) {
    $out = & powercfg /q $scheme $subProc $settingGuid 2>$null
    if ($LASTEXITCODE -ne 0) { return $null }
    $line = $out | Select-String 'Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)' | Select-Object -First 1
    if ($line) { return [Convert]::ToInt32($line.Matches[0].Groups[1].Value, 16) }
    return $null
}

if ($Action -eq 'Apply') {
    $activeLine = (& powercfg /getactivescheme) -join "`n"
    $schemeGuid = if ($activeLine -match '([0-9a-fA-F-]{36})') { $Matches[1] } else { 'SCHEME_CURRENT' }

    & powercfg /qh $schemeGuid $subProc | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir 'ppm_before.txt')
    $parkBefore = [CpuSetProbe]::DumpParked()
    $parkBefore | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir 'parked_before.txt')
    Write-Host "PPM BEFORE ($schemeGuid):`n$($parkBefore.Split("`n")[0])"

    $saved = @{
        schemeGuid = $schemeGuid
        schemeOrig = @{}
        overlayApplied = $false
        overlayOrig = @{}
    }

    foreach ($t in $targets) {
        $orig = Get-AcValue $schemeGuid $t.Guid
        $saved.schemeOrig[$t.Guid] = $orig
        & powercfg /setacvalueindex $schemeGuid $subProc $t.Guid $t.Value | Out-Null
    }
    & powercfg /setactive $schemeGuid | Out-Null
    Start-Sleep -Seconds 2

    $parkAfterScheme = [CpuSetProbe]::DumpParked()
    Write-Host "PPM AFTER SCHEME ($schemeGuid):`n$($parkAfterScheme.Split("`n")[0])"

    # If Best Performance overlay still keeps cores parked, also apply to the overlay GUID
    if ($parkAfterScheme -match 'parked=([1-9]\d*)') {
        Write-Host "Overlay still parking cores; applying to Best Performance overlay $bestPerfOverlay..."
        $saved.overlayApplied = $true
        foreach ($t in $targets) {
            $origOv = Get-AcValue $bestPerfOverlay $t.Guid
            $saved.overlayOrig[$t.Guid] = $origOv
            & powercfg /setacvalueindex $bestPerfOverlay $subProc $t.Guid $t.Value 2>$null | Out-Null
        }
        & powercfg /setactive $schemeGuid | Out-Null
        Start-Sleep -Seconds 2
    }

    $saved | ConvertTo-Json -Depth 4 | Set-Content -Encoding utf8 -LiteralPath $stateFile
    & powercfg /qh $schemeGuid $subProc | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir 'ppm_after.txt')
    $parkFinal = [CpuSetProbe]::DumpParked()
    $parkFinal | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir 'parked_after.txt')
    Write-Host "PPM FINAL:`n$parkFinal"
} elseif ($Action -eq 'Restore') {
    if (-not (Test-Path -LiteralPath $stateFile)) {
        Write-Host "No saved PPM state to restore."
        return
    }
    $saved = Get-Content -Raw -LiteralPath $stateFile | ConvertFrom-Json
    $schemeGuid = $saved.schemeGuid
    foreach ($p in $saved.schemeOrig.PSObject.Properties) {
        if ($null -ne $p.Value) {
            & powercfg /setacvalueindex $schemeGuid $subProc $p.Name ([int]$p.Value) 2>$null | Out-Null
        }
    }
    if ($saved.overlayApplied) {
        foreach ($p in $saved.overlayOrig.PSObject.Properties) {
            if ($null -ne $p.Value) {
                & powercfg /setacvalueindex $bestPerfOverlay $subProc $p.Name ([int]$p.Value) 2>$null | Out-Null
            }
        }
    }
    & powercfg /setactive $schemeGuid | Out-Null
    Start-Sleep -Seconds 1
    $parkRestored = [CpuSetProbe]::DumpParked()
    $parkRestored | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir 'parked_restored.txt')
    Write-Host "PPM RESTORED:`n$($parkRestored.Split("`n")[0])"
}
