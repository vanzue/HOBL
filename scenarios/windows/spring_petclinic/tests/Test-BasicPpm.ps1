# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.
# Test the real policy transaction on a disposable fixture. No actual power changes.
param([string]$SnapshotDirectory)
$ErrorActionPreference = 'Stop'
$src = Join-Path $PSScriptRoot '..\..\..\..\utilities\open_source\ppm_core_parking_epp_sched.ps1'
$box = Join-Path ([IO.Path]::GetTempPath()) ('basic-ppm-' + [guid]::NewGuid())
$bin = New-Item -ItemType Directory -Path "$box\hobl_bin" -Force
$tool = "$bin\ppm_core_parking_epp_sched.ps1"
$pending = "$bin\ppm_basic.pending.json"
$baseId = '381b4222-f694-41f0-9685-ff5bb260df2e'
$modeId = 'ded574b5-45a0-4f42-8737-46345c09c238'
$fixture = @{
    mode=$modeId; calls=0; fail=0; ignore=0; missing=$false; layers=@{}; initial=@{}
    ids=[ordered]@{CPMINCORES='0cc5b647-c1df-4637-891a-dec35c318583';CPMINCORES1='0cc5b647-c1df-4637-891a-dec35c318584';PERFEPP='36687f9e-e3a5-4dbf-b1dc-15eb381c6863';PERFEPP1='36687f9e-e3a5-4dbf-b1dc-15eb381c6864';SCHEDPOLICY='93b8b6dc-0698-4d1c-9ee4-0644e900c85d';SHORTSCHEDPOLICY='bae08b81-2d5e-4688-ad6a-13243356654b'}
}
foreach ($id in $baseId,$modeId) {
    $layer=@{}; $fixture.layers[$id]=$layer
    $j=0
    foreach ($key in $fixture.ids.Values) {
        $layer[$key]=if ($id -eq $baseId) { @(15,0,30,45,2,2)[$j] } else { @(25,25,2,2,2,2)[$j] };$j++
    }
    $fixture.initial[$id]=$layer.Clone()
}
function Assert-Ok($condition, $msg) { if (!$condition) {throw $msg} }
function Reject([scriptblock]$block, $match) {
    try { & $block } catch { if ($_.Exception.Message -notmatch $match) {throw}; return }
    throw "Expected rejection: $match"
}
function Mock-Read([string]$LiteralPath,[string]$Name,[string]$ErrorAction) {
    if ($Name -eq 'ActiveOverlayAcPowerScheme') {return $fixture.mode}
    if ($fixture.missing) {throw 'Missing override'}
    $key=$LiteralPath.Split('\')[-3];return $fixture.layers[$modeId][$key]
}
function Mock-Cfg {
    $global:LASTEXITCODE=0
    $id=[string]$args[1];$layer=$fixture.layers[$id]
    switch ($args[0]) {
        '/getactivescheme' { "Power Scheme GUID: $baseId" }
        '/qh' {
            if ($SnapshotDirectory -and $fixture.calls -eq 0) {
                $file=if($id -eq $baseId){'ppm_before.txt'}else{'ppm_overlay_before.txt'}
                Get-Content -LiteralPath (Join-Path $SnapshotDirectory $file); return
            }
            "Power Scheme GUID: $id"
            '  Subgroup GUID: 54533251-82be-4824-96c1-47b60b740d00'
            foreach ($name in $fixture.ids.Keys) {
                $key=$fixture.ids[$name]
                if (!$layer.ContainsKey($key)) {continue}
                "  Power Setting GUID: $key"
                if($id -eq $baseId){"    GUID Alias: $name"}
                '    Current AC Power Setting Index: 0x{0:x8}' -f $layer[$key]
            }
        }
        '/setacvalueindex' {
            $key=[string]$args[3]
            Assert-Ok ((Test-Path -LiteralPath $pending) -and $layer.ContainsKey($key)) 'Unexpected or unjournaled write'
            $fixture.calls++
            if($fixture.calls -eq $fixture.fail){$global:LASTEXITCODE=1; return}
            if($fixture.calls -ne $fixture.ignore){$layer[$key]=[int]$args[4]}
        }
        '/setactive' { Assert-Ok ($id -eq $baseId) 'Unexpected scheme change' }
        default { throw "Unexpected call: $args" }
    }
}
function Check-Restored {
    Assert-Ok (!(Test-Path -LiteralPath $pending)) 'Stale pending record'
    foreach($layer in $baseId,$modeId) {foreach($key in $fixture.ids.Values) {
        Assert-Ok ($fixture.layers[$layer].ContainsKey($key) -eq $fixture.initial[$layer].ContainsKey($key)) "Presence changed: $key"
        Assert-Ok ($fixture.layers[$layer][$key] -eq $fixture.initial[$layer][$key]) "Bad restore $key"
    }}
}
try {
    $source=[IO.File]::ReadAllText($src).Replace('& powercfg.exe','& Mock-Cfg').Replace('Get-ItemPropertyValue','Mock-Read')
    $source=$source.Replace('Split-Path -Qualifier $PSScriptRoot','Split-Path -Parent $PSScriptRoot') -replace 'Start-Sleep -Seconds \d+',''
    Assert-Ok ($source -notmatch 'powercfg\.exe|Get-ItemPropertyValue|Split-Path -Qualifier') 'Unsafe fixture'
    [IO.File]::WriteAllText($tool,$source)
    $fixture.missing=$true; Reject { & $tool Apply } 'Missing override'; $fixture.missing=$false
    $fixture.mode=[guid]::Empty.ToString(); Reject { & $tool Apply } 'Best Performance';$fixture.mode=$modeId
    Assert-Ok ($fixture.calls -eq 0) 'Preflight changed policy'
    & $tool Apply
    Assert-Ok ($fixture.calls -eq 12) 'Wrong target count'
    foreach ($layer in $baseId,$modeId) {
        $j=0; foreach ($key in $fixture.ids.Values) {
            Assert-Ok ($fixture.layers[$layer][$key] -eq @(100,100,0,0,2,2)[$j]) "Bad target $key"; $j++
        }
    }
    Reject { & $tool Apply } 'Pending PPM'
    & $tool Finish; & $tool Restore; Check-Restored
    Assert-Ok ($fixture.calls -eq 24) 'Unexpected repeat write'
    $fixture.fail=$fixture.calls+4; Reject { & $tool Apply } 'rolled back: powercfg'; Check-Restored
    $fixture.ignore=$fixture.calls+2; Reject { & $tool Apply } 'rolled back: Unexpected overlay'; Check-Restored
    & $tool Apply; $fixture.layers[$modeId][$fixture.ids.PERFEPP]=8
    Reject { & $tool Finish } 'end check failed'; Check-Restored
    & $tool Apply; $fixture.ignore=$fixture.calls+1
    Reject { & $tool Restore } 'Unexpected scheme'
    Assert-Ok (Test-Path -LiteralPath $pending) 'Lost recovery record'
    & $tool Restore; Check-Restored
    'PASS: Basic PPM preflight, exact six targets, separate restore, rollback, drift, recovery'

    foreach ($i in 0..2) {
        $name = @('PROCTHROTTLEMIN','PROCTHROTTLEMIN1','PROCTHROTTLEMIN2')[$i]
        $key = '893dee8e-2bef-41e0-89c6-b55d0929964' + 'cde'[$i]
        $fixture.ids[$name]=$key
        $fixture.layers[$baseId][$key]=@(46,42,5)[$i]
        if ($i -lt 2) { $fixture.layers[$modeId][$key]=50 }
    }
    foreach ($layer in $baseId,$modeId) { $fixture.initial[$layer]=$fixture.layers[$layer].Clone() }
    $fixture.calls=0; $fixture.ignore=0; $fixture.fail=0
    & $tool Apply -Min100
    Assert-Ok ($fixture.calls -eq 17) 'Expected 9 scheme and 8 overlay writes'
    $state = Get-Content -Raw -LiteralPath $pending | ConvertFrom-Json
    Assert-Ok ($state.version -eq 2 -and $state.settings.Count -eq 9 -and $null -eq $state.settings[-1].overlay) 'Missing sparse state'
    foreach ($layer in $baseId,$modeId) {
        foreach ($key in $fixture.layers[$layer].Keys) {
            if ($key -like '893dee8e-*') { Assert-Ok ($fixture.layers[$layer][$key] -eq 100) "Min state not applied $key" }
        }
    }
    & $tool Finish; Check-Restored
    Assert-Ok ($fixture.calls -eq 34) 'Unexpected override written during restore'
    $fixture.fail=$fixture.calls+17; Reject { & $tool Apply -Min100 } 'rolled back: powercfg'; Check-Restored
    & $tool Apply -Min100; & $tool Restore; Check-Restored
    $last=$fixture.ids.PROCTHROTTLEMIN2
    $fixture.layers[$modeId][$last]=0; $fixture.initial[$modeId][$last]=0
    & $tool Apply -Min100; & $tool Finish; Check-Restored
    'PASS: Min100 nine targets, absent vs zero overlay, interrupted last write and journal-only cleanup'

    Reject { & $tool Apply -Arm4a } 'requires the complete Min100 baseline'
    if ($SnapshotDirectory) {
        # Build the oracle from the preceding plan's actual powercfg dumps, not the tool's GUIDs.
        $desired = @{CPMINCORES=100;CPMINCORES1=100;SCHEDPOLICY=2;SHORTSCHEDPOLICY=2;
            PROCTHROTTLEMIN=100;PROCTHROTTLEMIN1=100;PROCTHROTTLEMIN2=100;
            PERFEPP=0;PERFEPP1=0;PERFEPP2=0;LATENCYHINTEPP=0;LATENCYHINTEPP1=0;LATENCYHINTEPP2=0;
            LATENCYHINTPERF=100;LATENCYHINTPERF1=100;LATENCYHINTPERF2=100;
            PERFBOOSTPOL=100;PERFBOOSTMODE=2;HETEROCONTAINMENTPOLICY=0;HETEROCLASS1INITIALPERF=100;PERFAUTONOMOUS=1}
        $fixture.ids=[ordered]@{}
        foreach ($layer in $baseId,$modeId) {
            $fixture.layers[$layer]=@{}
            $file=if($layer -eq $baseId){'ppm_before.txt'}else{'ppm_overlay_before.txt'}
            $dump=Get-Content -Raw -LiteralPath (Join-Path $SnapshotDirectory $file)
            foreach ($block in (($dump -split 'Power Setting GUID:') | Select-Object -Skip 1)) {
                if ($block -notmatch '^\s*([a-f0-9-]{36})') {throw 'Malformed snapshot'}
                $key=$Matches[1]
                if ($layer -eq $baseId -and $block -match 'GUID Alias:\s*(\w+)' -and $desired.ContainsKey($Matches[1])) {
                    $fixture.ids[$Matches[1]]=$key
                }
                if ($key -in $fixture.ids.Values -and $block -match 'Current AC Power Setting Index:\s*0x([a-f0-9]+)') {
                    $fixture.layers[$layer][$key]=[Convert]::ToInt32($Matches[1],16)
                }
            }
            $fixture.initial[$layer]=$fixture.layers[$layer].Clone()
        }
        Assert-Ok ($fixture.layers[$baseId].Count -eq 21 -and $fixture.layers[$modeId].Count -eq 14) 'Unexpected snapshot'
        $fixture.calls=0; $fixture.ignore=0; $fixture.fail=0
        & $tool Apply -Min100 -Arm4a
        Assert-Ok ($fixture.calls -eq 35) 'Expected 21 scheme and 14 overlay writes'
        foreach ($layer in $baseId,$modeId) { foreach ($name in $desired.Keys) {
            $key=$fixture.ids[$name]
            if ($fixture.initial[$layer].ContainsKey($key)) {
                Assert-Ok ($fixture.layers[$layer][$key] -eq $desired[$name]) "Wrong target $name"
            } else { Assert-Ok (!$fixture.layers[$layer].ContainsKey($key)) "Created absent override $name" }
        }}
        & $tool Finish; Check-Restored
        $fixture.fail=$fixture.calls+34; Reject { & $tool Apply -Min100 -Arm4a } 'rolled back: powercfg'; Check-Restored
        & $tool Apply -Min100 -Arm4a; & $tool Restore; Check-Restored
        'PASS: Arm 4a snapshot replay, 21 scheme settings, 14 overrides, 7 absent, rollback and recovery'
    }
} finally {
    Remove-Item -LiteralPath $box -Recurse -Force
}
