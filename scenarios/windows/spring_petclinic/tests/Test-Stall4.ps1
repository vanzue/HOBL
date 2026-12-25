# Copyright (c) Microsoft. Licensed under the MIT license.
# Run the actual readiness checks, session validator, and named cleanup against local fixtures only.
param([ValidateSet('Stall4','BackendSplit')][string]$Kind='Stall4')
$ErrorActionPreference='Stop'
$split=$Kind -eq 'BackendSplit'
$first,$second=if ($split) {'HoblBeMem8164','HoblBeCpu816A'} else {'HoblStallFe23','HoblStallBe24'}
$scenario=Split-Path $PSScriptRoot -Parent
$src=Join-Path $scenario 'spring_petclinic_resources'
$profiles=(Resolve-Path "$scenario\..\..\..\providers").Path
. "$src\StallCounters.ps1"
$tree=[Management.Automation.Language.Parser]::ParseFile("$src\spring_petclinic_run.ps1",[ref]$null,[ref]$null)
foreach($fn in 'Invoke-PairedWpr','Confirm-PairedCounters') {
    $node=$tree.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $fn},$true)
    . ([scriptblock]::Create($node.Extent.Text))
}
$text=$tree.Extent.Text
$start=$text.IndexOf('$recordEtl = ')
$end=$text.IndexOf('    if ($affinityMask) {',$start)
$cleanup=$text.IndexOf('} finally {',$text.IndexOf("Confirm-PairedCounters 'end'"))
$tail=$text.IndexOf('if ($threadPin -and $pairedRound)', $cleanup)
if ($start -lt 0 -or $end -lt $start -or $cleanup -lt $end -or $tail -lt $cleanup) { throw 'Recorder stages not found' }
$body=$text.Substring($start,$end-$start)+@'
    $markers.Add('package')
    Confirm-PairedCounters 'between'
    $markers.Add('test')
    Confirm-PairedCounters 'end'
'@+"`n"+$text.Substring($cleanup,$tail-$cleanup)
$body=$body.Replace('(Get-Command wpr.exe -CommandType Application | Select-Object -First 1).Source','$mock').Replace('$PSScriptRoot','$profiles')
if ($body -match 'wpr.exe|\-cancel|powercfg|mvnw|java\.exe') { throw 'Mock isolation failure' }
$run=[scriptblock]::Create($body)
function Write-RunPhaseMarker([string]$name) { $phaseLog.Add($name) }
function Get-StallPlatform {
    $cpu=@(foreach ($i in 0..19) {
        $part=if ($i%10 -ge 5 -or $fault -eq 'wrongCpu') {'D85'} else {'D87'}
        [pscustomobject]@{ProcessorNameString='fixture N1X CPU'; Identifier="ARMv8 (64-bit) Family 8 Model $part Revision   1"}
    })
    $machine=if ($fault -eq 'wrongHost') {'OTHER'} else {'TEST-N1X'}
    [pscustomobject]@{Machine=$machine;Count=20;Arch='ARM64';Inbox=$mock;Cpus=$cpu}
}
$root=(New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) "stall4-$([guid]::NewGuid())")).FullName
$mock=$wpr=Join-Path $root 'mock.ps1'
@'
$action=$args[0]
$action | Add-Content "$pairedDir\calls"
switch($action) {
    '-profiles' {
        if ($fault -eq 'schema') {exit 4}
        if ($fault -eq 'wrongProfile') {' CpiStall4  old pair'} else {" Cpi$Kind  PetClinic sample"}
    }
    '-pmcsessions' {
        if (($Name -eq 'pmc-before' -and $fault -ne 'busy') -or ($Name -eq 'pmc-after' -and $fault -ne 'leftover')) {
            'No PMC profile sources are being used.'
        } else {
            if ($fault -eq 'drift' -and $Name -eq 'pmc-between') {"Logger Id`t: 8"}
            elseif ($fault -eq 'changed' -and $Name -eq 'pmc-between') {'Logger Id : 7'}
            else {"Logger Id`t: 7"}
            "Profile Sources`t: CycleCount(42)"
            if ($counterArm -eq $Kind) {"`t  $second($be)"}
            "`t  InstructionRetired(33)"
            if ($counterArm -eq $Kind -and $fault -ne 'missing') {
                if ($fault -eq 'wrongId') {"  $first(35)"} else {"`t  $first($fe)"}
            }
            if ($fault -eq 'extra') {'  ExtraSource(65)'}
            if ($fault -eq 'hook') {'Hook Ids : 1316 51'} else {"Hook Ids`t: 1316"}
        }
    }
    '-pmcsources' {
        'Maximum selectable profile sources: 20.'
        'Id Name Interval Min Max Logger'
        ' 0 Timer 10000 1221 1000000'
        ' 35 ExceptionReturn 65536 4096 2147483647'
        ' 36 WriteContextID 65536 4096 2147483647'
        $owner=if ($Name -eq 'pmc-active-sources') {' 7'} else {''}
        " 33 InstructionRetired 65536 4096 2147483647$owner"
        " 42 CycleCount 65536 4096 2147483647$owner"
        if ($split -and $fault -ne 'cleanBoot') {
            $oldOwner=if ($fault -eq 'occupied') {' 11'} else {''}
            ' 74 HoblStallBe24 33554435 4096 2147483647'
            if ($fault -ne 'oldLost' -or $Name -eq 'pmc-sources') {" 75 HoblStallFe23 33554435 4096 2147483647$oldOwner"}
        }
        if ($fault -eq 'preexisting' -or ($counterArm -eq $Kind -and ($owner -or ($Name -eq 'pmc-after-sources' -and $fault -eq 'retained')))) {
            if ($fault -eq 'owner') {$owner=' 11'}
            if ($fault -eq 'unowned') {$owner=''}
            if ($fault -eq 'collision') {$fe=35}
            " $fe $first 33554435 4096 2147483647$owner"
            " $be $second 33554435 4096 2147483647$owner"
        }
    }
    '-start' {
        if ($fault -eq 'start') {exit 2}
        $args[-1] | Set-Content "$pairedDir\owner"
    }
    '-stop' {
        if ($args[-1] -ne (Get-Content "$pairedDir\owner")) {throw 'Stopped foreign instance'}
        if ($fault -eq 'stop') {exit 2}
        'mock trace' | Set-Content $args[1]
    }
    default {throw 'Unexpected mock command'}
}
exit 0
'@ | Set-Content -LiteralPath $mock
$stallHost='TEST-N1X';$pairedPmu=1;$origJavaToolOptions=$env:JAVA_TOOL_OPTIONS
try {
    foreach ($counterArm in 'Base',$Kind) {
        $pairedRound=if ($counterArm -eq 'Base') {1} else {2}
        $label="D$pairedRound";$traceRun="$pairedRound-$([guid]::NewGuid())"
        $patterns=@{ok='';wrongCpu='model for CPU';wrongHost='selected native';schema='WPR stall-profiles failed';busy='exclusive PMC';
            stale="Unexpected $Kind profile bytes";
            preexisting="Preexisting $Kind";start='WPR wpr-start failed';hook='logger or hook';extra='Invalid .* counter';
            drift='Mismatched PMC source owner';changed='session changed';
            stop='WPR wpr-stop failed';leftover='after named stop'}
        if ($split) {$patterns+=@{cleanBoot='';occupied='Occupied PMC';oldLost='catalog changed';wrongProfile='did not enumerate'}}
        if ($counterArm -eq $Kind) {
            $patterns+=@{retained='';differentIds='';missing='Mismatched PMC source owner';collision='Duplicate PMC';owner='Mismatched PMC source owner';wrongId='Invalid .* counter'}
            if ($split) {$patterns+=@{unowned='Mismatched PMC source owner'}}
        }
        foreach ($fault in ($patterns.Keys|Sort-Object)) {
            $fe=201;$be=202
            if ($fault -eq 'differentIds') {$fe=362;$be=141}
            $markers=[Collections.Generic.List[string]]::new();$phaseLog=[Collections.Generic.List[string]]::new()
            $pairedDir=(New-Item -ItemType Directory -Path "$root\$label-$fault").FullName
            $failure=''
            try {
                $fixture=if ($fault -eq 'stale') {'CpiDataRefill.wprp'} else {"Cpi$Kind.wprp"}
                $stallSpec=Initialize-StallQualification $stallHost "$profiles\$fixture" $Kind
                & $run
            } catch {$failure=$_.Exception.Message}
            if ([bool]$failure -ne [bool]$patterns[$fault] -or $failure -notmatch $patterns[$fault]) {
                throw "Unexpected result for $label $fault : $failure"
            }
            $calls=@(if (Test-Path "$pairedDir\calls") {Get-Content "$pairedDir\calls"})
            $attempted=$fault -notin 'wrongCpu','wrongHost','schema','busy','preexisting','stale','wrongProfile','occupied'
            $started=$attempted -and $fault -ne 'start'
            if (@($calls|Where-Object {$_ -eq '-start'}).Count -ne [int]$attempted -or
                @($calls|Where-Object {$_ -eq '-stop'}).Count -ne [int]$started) {throw "Wrong lifecycle: $fault"}
            if ($attempted -and (!(Test-Path "$pairedDir\pmc-after.txt") -or !(Test-Path "$pairedDir\pmc-after-sources.txt"))) {
                throw "Missing cleanup evidence: $fault"
            }
            $expected=if ($fault -in 'ok','retained','differentIds','leftover','stop','cleanBoot') {'package,test'}elseif ($fault -in 'drift','changed') {'package'}else{''}
            if (($markers -join ',') -cne $expected) {throw "Unexpected application invocation: $fault"}
            if (!$failure) {
                if (($calls -join ',') -ne '-profiles,-pmcsessions,-pmcsources,-start,-pmcsessions,-pmcsources,-pmcsessions,-pmcsessions,-stop,-pmcsessions,-pmcsources') {throw 'Wrong recorder call order'}
                $stored=Get-Content -LiteralPath "$pairedDir\stall-definitions.txt" -Raw
                if (($stored.Contains($first) -and $stored.Contains($second)) -ne ($fault -eq 'retained')) {throw 'Incorrect definition state'}
            }
            "PASS $label $counterArm $fault"
        }
    }
} finally {
    $env:JAVA_TOOL_OPTIONS=$origJavaToolOptions
    Remove-Item -LiteralPath $root -Recurse -Force
}
