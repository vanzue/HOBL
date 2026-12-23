# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

# No admin rights or power changes: stage a copy that cannot call the real powercfg.
$ErrorActionPreference = 'Stop'
$root = Join-Path ([IO.Path]::GetTempPath()) ('ppm-test-' + [guid]::NewGuid())
$bin = New-Item -ItemType Directory -Path (Join-Path $root 'hobl_bin') -Force
$tool = Join-Path $bin.FullName 'ppm_arm4a.ps1'
$pending = Join-Path $bin.FullName 'ppm_arm4a.pending.json'
$source = Join-Path $PSScriptRoot '..\..\..\..\utilities\open_source\ppm_arm4a.ps1'
$sweep = Join-Path $PSScriptRoot '..\spring_petclinic_resources\core_freq_unlock.ps1'
$baseId = '381b4222-f694-41f0-9685-ff5bb260df2e'
$modeId = 'ded574b5-45a0-4f42-8737-46345c09c238'
$mock = @{ mode=$modeId; writes=0; failAt=0; ignoreAt=0; omit=''; config=@{}; defaults=@{}
           denyRead=$false; denyRemove=$false; missingBase=''; asNone=$false; omitAlias=$false }
$mock.config[$baseId] = @{}
$mock.config[$modeId] = @{}

function Assert-True($Ok, $Message) { if (!$Ok) { throw $Message } }
function Assert-Error([scriptblock]$Call, $Pattern) {
    try { & $Call } catch {
        if ($_.Exception.Message -notmatch $Pattern) { throw }
        return
    }
    throw "Expected failure: $Pattern"
}
function Mock-Overlay { return $mock.mode }
function Mock-Index([guid]$Id) {
    if ($mock.denyRead) { throw 'Denied registry read' }
    return $mock.config[$modeId][$Id.ToString()]
}
function Mock-Remove([guid]$Id) {
    Assert-True (Test-Path -LiteralPath $pending) 'Delete before journal commit'
    if ($mock.denyRemove) { throw 'Denied removal' }
    $mock.config[$modeId].Remove($Id.ToString())
}
function Mock-PowerCfg {
    $global:LASTEXITCODE = 0
    $id = [string]$args[1]
    switch ($args[0]) {
        '/getactivescheme' { "Power Scheme GUID: $baseId" }
        '/qh' {
            "Power Scheme GUID: $id  (fixture)"
            '  Subgroup GUID: 54533251-82be-4824-96c1-47b60b740d00'
            foreach ($setting in $mock.ids.Keys) {
                if ($id -eq $modeId -and $mock.omit -eq $setting) { continue }
                if ($id -eq $baseId -and $mock.missingBase -eq $setting) { continue }
                $guid = $mock.ids[$setting]
                $value = $mock.config[$id][$guid]
                if ($null -eq $value) { $value = $mock.defaults[$guid] }
                if ($null -eq $value -and !$mock.asNone) { continue }
                "  Power Setting GUID: $guid  (fixture)"
                if ($id -eq $baseId -or !$mock.omitAlias) { "    GUID Alias: $setting" }
                if ($null -eq $value) { '    Current AC Power Setting Index: None' }
                else { '    Current AC Power Setting Index: 0x{0:x8}' -f $value }
                '    Current DC Power Setting Index: 0x000000ff'
            }
        }
        '/setacvalueindex' {
            Assert-True (Test-Path -LiteralPath $pending) 'Write before journal commit'
            $guid = [string]$args[3]
            Assert-True ($mock.config[$baseId].ContainsKey($guid)) "Invalid setting $id $guid"
            $mock.writes++
            if ($mock.writes -eq $mock.failAt) { $global:LASTEXITCODE = 1; return }
            if ($mock.writes -ne $mock.ignoreAt) { $mock.config[$id][$guid] = [int]$args[4] }
        }
        '/setactive' { Assert-True ($id -eq $baseId) 'Should only refresh the baseline scheme' }
        default { throw "Unexpected call: $args" }
    }
}
function Assert-Restored {
    Assert-True (!(Test-Path -LiteralPath $pending)) 'Unexpected pending state'
    foreach ($id in $ids.Values) {
        Assert-True ($mock.config[$baseId][$id] -eq 11 -and $mock.config[$modeId][$id] -eq 22) "Bad restore: $id"
    }
}

try {
    $text = [IO.File]::ReadAllText($source).Replace('powercfg.exe', 'Mock-PowerCfg').Replace('Get-ItemPropertyValue', 'Mock-Overlay')
    $text = $text -replace 'Start-Sleep -Seconds \d+', ''
    $text = $text -replace '(?s)function Get-OverlayIndex.*?\r?\n}', 'function Get-OverlayIndex([guid]$Id) { Mock-Index $Id }'
    $text = $text -replace '(?s)function Clear-OverlayIndex.*?\r?\n}\r?\n\r?\nfunction Undo-', 'function Clear-OverlayIndex([guid]$Id) { Mock-Remove $Id }\nfunction Undo-'.Replace('\n', "`n")
    Assert-True ($text -notmatch 'powercfg\.exe|Get-ItemPropertyValue|Remove-ItemProperty|OpenSubKey|powrprof.dll|Add-Type') 'Missing mock'
    [IO.File]::WriteAllText($tool, $text)
    # Independent oracle: extract only the four cumulative maps from the original sweep. Never execute it.
    $s = [IO.File]::ReadAllText($sweep)
    $ids = @{}; $mock.ids = $ids; $wanted = @{}
    foreach ($m in [regex]::Matches($s, "(?m)^    (\w+)\s+= '([0-9a-f-]{36})'")) {
        $ids[$m.Groups[1].Value] = $m.Groups[2].Value
    }
    $arms = $s.Substring($s.IndexOf('$arm1Knobs ='), $s.IndexOf('$arm4bKnobs =') - $s.IndexOf('$arm1Knobs ='))
    foreach ($m in [regex]::Matches($arms, '(?m)^        (\w+)\s+= (\d+)')) {
        $wanted.Add($m.Groups[1].Value, [int]$m.Groups[2].Value)
    }
    Assert-True ($wanted.Count -eq 21 -and $ids.Count -eq 21) 'Reference sweep changed'
    foreach ($id in $ids.Values) { $mock.config[$baseId][$id] = 11; $mock.config[$modeId][$id] = 22 }

    $mock.omit = 'PERFEPP2'
    Assert-Error { & $tool Apply } 'registry/powercfg disagree for PERFEPP2'
    $mock.omit = ''; $mock.missingBase = 'PERFEPP2'
    Assert-Error { & $tool Apply } 'Missing PERFEPP2 in ppm_before.txt'
    $mock.missingBase = ''; $mock.denyRead = $true
    Assert-Error { & $tool Apply } 'Denied registry read'
    $mock.denyRead = $false; $mock.mode = [guid]::Empty.ToString()
    Assert-Error { & $tool Apply } 'Best Performance'
    $mock.mode = $modeId
    Assert-True ($mock.writes -eq 0) 'Changed power during preflight'
    & $tool Apply
    foreach ($k in $wanted.Keys) {
        foreach ($id in $baseId,$modeId) {
            Assert-True ($mock.config[$id][$ids[$k]] -eq $wanted[$k]) "Mismatch: $k"
        }
    }
    Assert-Error { & $tool Apply } 'Pending Arm 4a restore'
    Assert-True ($mock.writes -eq 42) 'Unexpected write count'
    & $tool Finish
    & $tool Restore
    Assert-Restored
    Assert-True ($mock.writes -eq 84) 'Repeated restore wrote settings'

    & $tool Apply
    $mock.config[$modeId][$ids['PERFBOOSTPOL']] = 60
    Assert-Error { & $tool Finish } 'end check failed'
    Assert-Restored

    $mock.failAt = $mock.writes + 14
    Assert-Error { & $tool Apply } 'rolled back: powercfg'
    Assert-Restored
    $mock.ignoreAt = $mock.writes + 42
    Assert-Error { & $tool Apply } 'rolled back: Arm 4a overlay'
    Assert-Restored
    & $tool Apply
    $mock.ignoreAt = $mock.writes + 1
    Assert-Error { & $tool Restore } 'Arm 4a scheme'
    Assert-True (Test-Path -LiteralPath $pending) 'Lost recovery state on restore failure'
    & $tool Restore
    Assert-Restored
    $gap = $ids['PERFEPP2']; $inherited = $ids['LATENCYHINTEPP']
    $mode = $mock.config[$modeId]
    $mode.Remove($gap); $mode.Remove($inherited); $mock.defaults[$inherited] = 0
    foreach ($asNone in $false, $true) {
        $mock.asNone = $asNone; $mock.omitAlias = $asNone
        & $tool Apply
        $orig = (Get-Content -Raw -LiteralPath $pending | ConvertFrom-Json).settings
        $row = $orig | Where-Object name -eq PERFEPP2
        Assert-True ($null -eq $row.overlay -and $false -eq $row.overlayStored) 'Absent coerced to zero'
        Assert-True ($mode[$gap] -eq 0 -and $mode.Count -eq 21) 'Missing override not applied'
        & $tool Finish
        Assert-True (!$mode.ContainsKey($gap) -and !$mode.ContainsKey($inherited)) 'Leaked override'
    }
    $mock.asNone = $false; $mock.omitAlias = $false
    $mock.ignoreAt = $mock.writes + 10
    Assert-Error { & $tool Apply } 'rolled back: Arm 4a overlay PERFEPP2'
    Assert-True (!(Test-Path $pending) -and !$mode.ContainsKey($gap)) 'Rollback created sparse override'
    & $tool Apply
    $mock.denyRemove = $true
    Assert-Error { & $tool Restore } 'Denied removal|registry/powercfg disagree'
    Assert-True (Test-Path $pending) 'Delete failure discarded journal'
    $mock.denyRemove = $false
    & $tool Restore
    Assert-True (!$mode.ContainsKey($gap) -and $mode.Count -eq 19) 'Retry left temporary entries'
    $mode[$gap] = 22; $mode[$inherited] = 22
    Assert-Restored
    Write-Host 'PASS: Arm 4a 21x2, sparse/None/default/zero overlay, preflight, rollback, retry and cleanup'
} finally {
    Remove-Item -LiteralPath $root -Recurse -Force
}
