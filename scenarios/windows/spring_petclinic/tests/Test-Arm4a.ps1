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
$mock = @{ mode=$modeId; writes=0; failAt=0; ignoreAt=0; omit=''; config=@{} }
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
function Mock-PowerCfg {
    $global:LASTEXITCODE = 0
    $id = [string]$args[1]
    switch ($args[0]) {
        '/getactivescheme' { "Power Scheme GUID: $baseId" }
        '/qh' {
            "Power Scheme GUID: $id  (fixture)"
            foreach ($setting in $mock.ids.Keys) {
                if ($id -eq $modeId -and $mock.omit -eq $setting) { continue }
                "  Power Setting GUID: $($mock.ids[$setting])  (fixture)"
                "    GUID Alias: $setting"
                '    Current AC Power Setting Index: 0x{0:x8}' -f $mock.config[$id][$mock.ids[$setting]]
                '    Current DC Power Setting Index: 0x000000ff'
            }
        }
        '/setacvalueindex' {
            Assert-True (Test-Path -LiteralPath $pending) 'Write before journal commit'
            $guid = [string]$args[3]
            Assert-True ($mock.config[$id].ContainsKey($guid)) "Invalid setting $id $guid"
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
    Assert-True ($text -notmatch 'powercfg\.exe|Get-ItemPropertyValue') 'Missing mock'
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
    Assert-Error { & $tool Apply } 'Missing PERFEPP2'
    $mock.omit = ''; $mock.mode = [guid]::Empty.ToString()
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
    Write-Host 'PASS: Arm 4a preflight, 21x2 policy, rollback, retry and idempotent cleanup'
} finally {
    Remove-Item -LiteralPath $root -Recurse -Force
}
