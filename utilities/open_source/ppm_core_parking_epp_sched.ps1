# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

param(
    [Parameter(Mandatory)][ValidateSet('Apply', 'Finish', 'Restore')][string]$Action,
    [ValidateRange(0, 100)][int]$CpMinCores = 100,
    [ValidateRange(0, 100)][int]$Epp = 0,
    [ValidateRange(0, 5)][int]$SchedPolicy = 2,
    [switch]$Min100,
    [switch]$Arm4a
)

$ErrorActionPreference = 'Stop'

$scriptDrive = Split-Path -Qualifier $PSScriptRoot
$dataDir = Join-Path "$scriptDrive\hobl_data" 'ppm_core_parking_epp_sched'
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
# hobl_data may be cleared before crash recovery; keep the journal beside the tool.
$stateFile = Join-Path $PSScriptRoot 'ppm_basic.pending.json'
if ($Action -eq 'Restore' -and !(Test-Path -LiteralPath $stateFile)) { return }

$subProc = '54533251-82be-4824-96c1-47b60b740d00'
$bestPerfOverlay = 'ded574b5-45a0-4f42-8737-46345c09c238'

$targets = @(
    @{ Name = 'CPMINCORES';       Guid = '0cc5b647-c1df-4637-891a-dec35c318583'; Value = $CpMinCores  },
    @{ Name = 'CPMINCORES1';      Guid = '0cc5b647-c1df-4637-891a-dec35c318584'; Value = $CpMinCores  },
    @{ Name = 'PERFEPP';          Guid = '36687f9e-e3a5-4dbf-b1dc-15eb381c6863'; Value = $Epp         },
    @{ Name = 'PERFEPP1';         Guid = '36687f9e-e3a5-4dbf-b1dc-15eb381c6864'; Value = $Epp         },
    @{ Name = 'SCHEDPOLICY';      Guid = '93b8b6dc-0698-4d1c-9ee4-0644e900c85d'; Value = $SchedPolicy },
    @{ Name = 'SHORTSCHEDPOLICY'; Guid = 'bae08b81-2d5e-4688-ad6a-13243356654b'; Value = $SchedPolicy }
)

# Finish and crash cleanup use the saved mode, not a potentially different caller default.
if ($Action -ne 'Apply') {
    $saved = Get-Content -Raw -LiteralPath $stateFile | ConvertFrom-Json
    $Min100 = $saved.version -in 2,3
    $Arm4a = $saved.version -eq 3
}
$version = 1
if ($Min100) {
    $version = 2
    $targets += @(
        @{ Name = 'PROCTHROTTLEMIN';  Guid = '893dee8e-2bef-41e0-89c6-b55d0929964c'; Value = 100 },
        @{ Name = 'PROCTHROTTLEMIN1'; Guid = '893dee8e-2bef-41e0-89c6-b55d0929964d'; Value = 100 },
        @{ Name = 'PROCTHROTTLEMIN2'; Guid = '893dee8e-2bef-41e0-89c6-b55d0929964e'; Value = 100 }
    )
}

# A missing overlay setting inherits the scheme value. Never materialize it.
$inherited = @('PROCTHROTTLEMIN2')
if ($Arm4a) {
    if (!$Min100 -or $CpMinCores -ne 100 -or $Epp -ne 0 -or $SchedPolicy -ne 2) {
        throw 'Arm 4a requires the complete Min100 baseline'
    }
    $version = 3
    $inherited += @('PERFEPP2','LATENCYHINTEPP2','PERFBOOSTPOL','PERFBOOSTMODE','HETEROCLASS1INITIALPERF','LATENCYHINTPERF2')
    $targets += @(
        @{ Name='PERFEPP2';                Guid='36687f9e-e3a5-4dbf-b1dc-15eb381c6865'; Value=0   },
        @{ Name='LATENCYHINTEPP';          Guid='4b70f900-cdd9-4e66-aa26-ae8417f98173'; Value=0   },
        @{ Name='LATENCYHINTEPP1';         Guid='4b70f900-cdd9-4e66-aa26-ae8417f98174'; Value=0   },
        @{ Name='LATENCYHINTEPP2';         Guid='4b70f900-cdd9-4e66-aa26-ae8417f98175'; Value=0   },
        @{ Name='PERFBOOSTPOL';            Guid='45bcc044-d885-43e2-8605-ee0ec6e96b59'; Value=100 },
        @{ Name='PERFBOOSTMODE';           Guid='be337238-0d82-4146-a960-4f3749d470c7'; Value=2   },
        @{ Name='HETEROCONTAINMENTPOLICY'; Guid='60fbe21b-efd9-49f2-b066-8674d8e9f423'; Value=0   },
        @{ Name='HETEROCLASS1INITIALPERF'; Guid='1facfc65-a930-4bc5-9f38-504ec097bbc0'; Value=100 },
        @{ Name='LATENCYHINTPERF';         Guid='619b7505-003b-4e82-b7a6-4dd29c300971'; Value=100 },
        @{ Name='LATENCYHINTPERF1';        Guid='619b7505-003b-4e82-b7a6-4dd29c300972'; Value=100 },
        @{ Name='LATENCYHINTPERF2';        Guid='619b7505-003b-4e82-b7a6-4dd29c300973'; Value=100 },
        @{ Name='PERFAUTONOMOUS';          Guid='8baa4a8a-14c6-4451-8e8b-14bdbd197537'; Value=1   }
    )
}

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
        $out = & powercfg.exe @PowerCfgArgs 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    return @{ ExitCode = $code; Output = $out }
}

function PowerCfg {
    $res = Invoke-PowerCfg $args
    if ($res.ExitCode) { throw "powercfg $args failed ($($res.ExitCode)): $($res.Output)" }
    return $res.Output
}

function Active-Scheme {
    $text = (PowerCfg /getactivescheme) -join "`n"
    if ($text -notmatch '([a-f0-9-]{36})') { throw 'Cannot identify active scheme' }
    return ([guid]$Matches[1]).ToString()
}

function Assert-Active([string]$Scheme) {
    $active = Get-ItemPropertyValue -LiteralPath 'HKLM:\SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes' -Name ActiveOverlayAcPowerScheme
    if ([guid]$active -ne [guid]$bestPerfOverlay -or (Active-Scheme) -ne $Scheme) {
        throw 'Expected Best Performance AC overlay and unchanged scheme'
    }
}

function Read-Layer([string]$Layer, [string]$File, [switch]$Overlay) {
    $lines = PowerCfg /qh $Layer $subProc
    $lines | Set-Content -LiteralPath (Join-Path $dataDir $File) -Encoding utf8
    $text = $lines -join "`n"
    if ($text -notmatch "Power Scheme GUID:\s*$Layer\b" -or $text -notmatch "Subgroup GUID:\s*$subProc\b") {
        throw "Wrong layer or subgroup: $File"
    }
    $blocks = @{}
    foreach ($block in (($text -split 'Power Setting GUID:') | Select-Object -Skip 1)) {
        if ($block -match '^\s*([a-f0-9-]{36})') { $blocks.Add($Matches[1], $block) }
    }
    $values = @{}
    foreach ($t in $targets) {
        $id = $t.Guid; $block = $blocks[$id]
        # Never interpret an absent override as zero. Fail closed on other missing settings.
        if ($Overlay -and $t.Name -in $inherited -and !$blocks.ContainsKey($id)) {
            $values[$id] = $null
            continue
        }
        if (!$block -or (!$Overlay -and $block -notmatch "GUID Alias:\s*$($t.Name)\b") -or
            $block -notmatch 'Current AC Power Setting Index:\s*0x([a-f0-9]+)') {
            throw "Missing AC setting $($t.Name) in $File"
        }
        $values[$id] = [Convert]::ToInt32($Matches[1], 16)
        if ($Overlay) {
            # Do not turn inherited defaults into persistent overrides on this lab device.
            $key = "HKLM:\SYSTEM\CurrentControlSet\Control\Power\PowerSettings\$subProc\$id\DefaultPowerSchemeValues\$bestPerfOverlay"
            $stored = Get-ItemPropertyValue -LiteralPath $key -Name OverrideACSettingIndex -ErrorAction Stop
            if ($null -eq $stored -or $stored -ne $values[$id]) { throw "Missing or inconsistent overlay override for $($t.Name)" }
        }
    }
    return $values
}

function Snapshot([string]$Scheme, [string]$Phase) {
    $base = Read-Layer $Scheme "ppm_$Phase.txt"
    $mode = Read-Layer $bestPerfOverlay "ppm_overlay_$Phase.txt" -Overlay
    $parked = [HoblCpuSetProbe]::DumpParked()
    $parked | Set-Content -Encoding utf8 -LiteralPath (Join-Path $dataDir "parked_$Phase.txt")
    Write-Host "PPM $($Phase.ToUpperInvariant()): $($parked.Split("`n")[0])"
    foreach ($t in $targets) {
        [pscustomobject]@{ name=$t.Name; id=$t.Guid; scheme=$base[$t.Guid]; overlay=$mode[$t.Guid]; target=$t.Value }
    }
}

function Assert-State($Actual, $Expected, [switch]$Original) {
    foreach ($row in $Expected) {
        $v = @($Actual | Where-Object id -eq $row.id)
        foreach ($side in 'scheme','overlay') {
            $wanted = $row.target
            if ($Original -or $null -eq $row.$side) { $wanted = $row.$side }
            if ($v.Count -ne 1 -or $v[0].$side -ne $wanted) { throw "Unexpected $side $($row.name), expected $wanted" }
        }
    }
}

function Restore-Policy([switch]$CheckEnd) {
    $saved = Get-Content -Raw -LiteralPath $stateFile | ConvertFrom-Json
    $scheme = ([guid]$saved.schemeGuid).ToString()
    if ($saved.version -ne $version -or $saved.overlayGuid -ne $bestPerfOverlay -or $saved.settings.Count -ne $targets.Count) {
        throw 'Invalid recovery record'
    }
    foreach ($t in $targets) {
        $rows = @($saved.settings | Where-Object id -eq $t.Guid)
        if ($rows.Count -ne 1 -or $rows[0].name -ne $t.Name -or $null -eq $rows[0].scheme -or
            'overlay' -notin $rows[0].PSObject.Properties.Name -or
            ($null -eq $rows[0].overlay -and $t.Name -notin $inherited) -or
            $null -eq $rows[0].target) { throw 'Incomplete recovery record' }
    }
    $endError = $null
    if ($CheckEnd) {
        try { Assert-State (Snapshot $scheme 'end') $saved.settings }
        catch { $endError = $_.Exception.Message }
    }
    $errors = @()
    foreach ($row in $saved.settings) {
        foreach ($side in 'scheme','overlay') {
            if ($null -eq $row.$side) { continue }
            $layer = if ($side -eq 'scheme') { $scheme } else { $bestPerfOverlay }
            try { PowerCfg /setacvalueindex $layer $subProc $row.id ([int]$row.$side) | Out-Null }
            catch { $errors += $_.Exception.Message }
        }
    }
    if ((Active-Scheme) -ne $scheme) { throw "Active scheme changed; check $stateFile" }
    PowerCfg /setactive $scheme | Out-Null
    Start-Sleep -Seconds 1
    Assert-State (Snapshot $scheme 'restored') $saved.settings -Original
    if ($errors) { throw ($errors -join '; ') }
    Remove-Item -LiteralPath $stateFile -Force
    Write-Host 'PPM RESTORE VERIFIED: scheme and overlay'
    if ($endError) { throw "PPM end check failed: $endError" }
}

if ($Action -eq 'Restore') { Restore-Policy; return }
if ($Action -eq 'Finish') { Restore-Policy -CheckEnd; return }
if ((Test-Path -LiteralPath $stateFile) -or (Test-Path -LiteralPath "$dataDir\saved_state.json") -or
    (Test-Path -LiteralPath "$PSScriptRoot\ppm_arm4a.pending.json")) { throw 'Pending PPM recovery' }
$scheme = Active-Scheme
Assert-Active $scheme
$original = @(Snapshot $scheme 'before')
$original | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath "$dataDir\ppm_original.json" -Encoding utf8
$tmp = "$stateFile.$PID.tmp"
@{ version=$version; schemeGuid=$scheme; overlayGuid=$bestPerfOverlay; settings=$original } |
    ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $tmp -Encoding utf8
[IO.File]::Move($tmp, $stateFile)
try {
    foreach ($row in $original) {
        PowerCfg /setacvalueindex $scheme $subProc $row.id $row.target | Out-Null
        if ($null -ne $row.overlay) {
            PowerCfg /setacvalueindex $bestPerfOverlay $subProc $row.id $row.target | Out-Null
        } else {
            Write-Host "PPM $($row.name): no overlay entry; scheme target $($row.target)"
        }
    }
    PowerCfg /setactive $scheme | Out-Null
    Start-Sleep -Seconds 2
    Assert-Active $scheme
    Assert-State (Snapshot $scheme 'after') $original
    Write-Host 'PPM APPLY VERIFIED: scheme and overlay'
} catch {
    $reason = $_.Exception.Message
    try { Restore-Policy } catch { throw "Apply: $reason. Rollback failed: $_. Check $stateFile" }
    throw "PPM rolled back: $reason"
}
