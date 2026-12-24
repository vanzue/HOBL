# Copyright (c) Microsoft. Licensed under the MIT license.
# No WPR or power changes. Reuse the real recorder start/validate/finally code with a mock WPR.
$ErrorActionPreference = 'Stop'
$scenario = Split-Path $PSScriptRoot -Parent
$src = Join-Path $scenario 'spring_petclinic_resources'
$repo = (Resolve-Path (Join-Path $scenario '..\..\..')).Path
$tree = [Management.Automation.Language.Parser]::ParseFile("$src\spring_petclinic_run.ps1", [ref]$null, [ref]$null)
$text = $tree.Extent.Text
foreach ($func in 'Invoke-PairedWpr','Confirm-PairedCounters') {
    $node=$tree.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $func},$true)
    . ([scriptblock]::Create($node.Extent.Text))
}
$start=$text.IndexOf('$recordEtl = ')
$end=$text.IndexOf('    if ($affinityMask) {',$start)
$cleanup=$text.IndexOf('} finally {',$text.IndexOf("Confirm-PairedCounters 'end'"))
$tail=$text.IndexOf('if ($threadPin -and $pairedRound)', $cleanup)
if ($start -lt 0 -or $end -lt $start -or $tail -lt $cleanup) {throw 'Missing recording lifecycle'}
$body=$text.Substring($start,$end-$start)+"`n Confirm-PairedCounters 'between'`n Confirm-PairedCounters 'end'`n"+$text.Substring($cleanup,$tail-$cleanup)
$body=$body.Replace('(Get-Command wpr.exe -CommandType Application | Select-Object -First 1).Source', '$mock').Replace('$PSScriptRoot', '$profiles')
if ($body -match 'wpr.exe|mvnw|powercfg|java.exe|\-cancel' -or !$body.Contains('$wpr = $mock')) {throw 'Mock isolation failure'}
$run=[scriptblock]::Create($body)
$profiles=Join-Path $repo providers
$root=New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) "branchfetch-$([guid]::NewGuid())")
$mock=Join-Path $root 'mock.ps1'
@'
$cmd=$args[0]
$cmd | Add-Content "$pairedDir\calls"
if ($cmd -eq '-pmcsessions') {
    if (($Name -eq 'pmc-before' -and $fault -ne 'busy') -or ($Name -eq 'pmc-after' -and $fault -ne 'leftover')) {
        'No PMC profile sources are being used.'
    } else {
        'Logger Id : 5'
        'Profile Sources : CycleCount(42)'
        'InstructionRetired(33)'
        if ($counterArm -eq 'DataRefill' -and $fault -ne 'wrongset') {
            'L2DCacheRefill(64)'
            if ($fault -eq 'id') { 'DCacheRefill(29)' } elseif ($fault -ne 'missing') { 'DCacheRefill(28)' }
        } elseif ($counterArm -eq 'BranchFetch' -or $fault -eq 'wrongset') {
            'ICacheRefill(26)'
            if ($fault -eq 'id') { 'BranchMisprediction(43)' } elseif ($fault -ne 'missing') { 'BranchMisprediction(41)' }
        }
        if ($fault -eq 'extra') { 'Logger Id : 9' }
        if ($fault -eq 'drift' -and $Name -eq 'pmc-between') { 'changed' }
        'Hook Ids : 1316'
    }
} elseif ($cmd -eq '-start') {
    if ($fault -eq 'start') {exit 2}
    $args[-1] | Set-Content "$pairedDir\owner"
} elseif ($cmd -eq '-stop') {
    if ($args[-1] -ne (Get-Content "$pairedDir\owner")) {throw 'stopped unrelated recorder'}
    'mock' | Set-Content $args[1]
} elseif ($cmd -ne '-pmcsources') { throw 'Unexpected mock command' }
exit 0
'@ | Set-Content $mock
function Write-RunPhaseMarker([string]$name) { $phaseLog.Add($name) }
$traceRun="1-$([guid]::NewGuid())";$pairedPmu=1;$origJavaToolOptions=$env:JAVA_TOOL_OPTIONS
try {
    foreach ($counterArm in 'Base','BranchFetch','DataRefill') {
        $pairedRound=if ($counterArm -eq 'Base') {1} else {2};$label="D$pairedRound"
        $faults=@('ok','busy','extra','drift','start','leftover')
        if ($counterArm -ne 'Base') {$faults+=@('id','missing')}
        if ($counterArm -eq 'DataRefill') {$faults+='wrongset'}
        foreach ($fault in $faults) {
            $pairedDir=(New-Item -ItemType Directory -Path "$root\$label-$counterArm-$fault").FullName
            $phaseLog=[Collections.Generic.List[string]]::new();$failure=''
            try { & $run } catch { $failure=$_.Exception.Message }
            if (($fault -eq 'ok') -ne (!$failure)) {throw "Unexpected $label $fault : $failure"}
            $pattern = @{busy='exclusive PMC'; extra='Invalid .* counter'; drift='session changed'; start='WPR wpr-start failed'; leftover='after named stop'; id='Invalid .* counter'; missing='Invalid .* counter'; wrongset='Invalid .* counter'}
            if ($fault -ne 'ok' -and $failure -notmatch $pattern[$fault]) {throw "Wrong failure $fault : $failure"}
            $calls=@(Get-Content "$pairedDir\calls");$stops=@($calls|Where-Object {$_ -eq '-stop'}).Count
            if ($stops -ne [int]($fault -notin 'busy','start')) {throw "Wrong cleanup for $fault"}
            if ($fault -eq 'busy' -and $calls.Count -ne 1) {throw 'Recorder started on busy system'}
            if ($fault -eq 'ok') {
                if ($calls -join ',' -ne '-pmcsessions,-pmcsources,-start,-pmcsessions,-pmcsessions,-pmcsessions,-stop,-pmcsessions') {throw 'Wrong lifecycle'}
                $selector=if ($pairedRound -eq 1) {'PairedPmu.Verbose'}else{"Cpi${counterArm}.Verbose"}
                if ($pairedRound -eq 2) {
                    $xml=[xml](Get-Content -Raw "$pairedDir\profile.wprp")
                    $expected=if ($counterArm -eq 'DataRefill') {'DCacheRefill,L2DCacheRefill'} else {'BranchMisprediction,ICacheRefill'}
                    if (($xml.WindowsPerformanceRecorder.Profiles.HardwareCounter.Counters.Counter.Value -join ',') -cne "InstructionRetired,CycleCount,$expected") { throw 'Wrong event set' }
                }
                if (!(Get-Content "$pairedDir\wpr-commands.txt" -Raw).Contains("!$selector ")) {throw 'Wrong profile'}
            }
            "PASS $label $counterArm $fault"
        }
    }
} finally {
    $env:JAVA_TOOL_OPTIONS=$origJavaToolOptions
    Remove-Item -LiteralPath $root.FullName -Recurse -Force
}
