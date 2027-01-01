# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

# Parse both entry guards and exercise the actual argument/option builders without a DUT.
$ErrorActionPreference = 'Stop'
$src = Join-Path $PSScriptRoot '..\spring_petclinic_resources'
foreach ($name in 'foreground','run') {
    $tokens = $errors = $null
    $ast = [Management.Automation.Language.Parser]::ParseFile("$src\spring_petclinic_$name.ps1", [ref]$tokens, [ref]$errors)
    if ($errors) { throw $errors }
    $text = $ast.Extent.Text
    $guard = $text.Substring(0, $text.IndexOf('$scriptDrive = '))
    if ($guard -notmatch 'mavenAbcQ0' -or $guard -match 'mvnw|New-Item|Start-Process|Set-Content') { throw 'Invalid guard' }
    $entry = [scriptblock]::Create($guard)
    foreach ($loopNo in 1,9,10,11,19) {
        $key = if ($name -eq 'foreground') { 'loop' } else { 'pairedRound' }
        $par = @{mavenAbcScore=1; workspaceDrive='D'; expectedFileSystem='REFS'}
        if ($name -eq 'foreground') { $par.startTime='a'; $par.pairedAC=1 }
        $par[$key]=$loopNo
        & $entry @par
        foreach ($bad in 'mixed','j4','pin','trace','twenty','zero') {
            $test = $par.Clone()
            switch ($bad) {
                mixed { $test.mavenAbcQ0=1 }
                j4 { $test.j4Order=1 }
                pin { $test.threadPin='19:0x7FFFF' }
                trace { if ($name -eq 'foreground') { $test.concurrencyTrace=1 } else { $test.traceRun="1-$([guid]::NewGuid())" } }
                twenty { $test[$key]=20 }
                zero { $test[$key]=0 }
            }
            $refused=$false
            try { & $entry @test } catch { $refused=$true }
            if (!$refused) { throw "Accepted $name $bad score $loopNo" }
            "PASS score guard $name $loopNo $bad"
        }
    }
    foreach ($loopNo in 1..3) {
        foreach ($case in 'pass','extra','zero','invalid','pmu','trace','old','orderJ4','h1','order','mask','pin','counter','drive','fs','unpaired') {
            $opt = @{mavenAbcQ0=1; workspaceDrive='D'; expectedFileSystem='REFS'}
            $key = if ($name -eq 'foreground') { 'loop' } else { 'pairedRound' }
            if ($name -eq 'foreground') { $opt.startTime='a'; $opt.pairedAC=1 }
            $opt[$key]=$loopNo
            switch ($case) {
                extra { $opt[$key]=4 }
                zero { $opt[$key]=0 }
                invalid { $opt.mavenAbcQ0=4 }
                pmu { $opt.pairedPmu=1 }
                trace { if ($name -eq 'foreground') { $opt.concurrencyTrace=1 } else { $opt.traceRun="1-$([guid]::NewGuid())" } }
                old { $opt.j4Q0=1 }
                orderJ4 { $opt.j4Order=1 }
                h1 { if ($name -eq 'foreground') { $opt.h1='score' } else { $opt.h1Anchor=$true } }
                order { $opt.orderArm='A' }
                mask { $opt.affinityMask='0x123' }
                pin { $opt.threadPin='19:0x7FFFF' }
                counter { $opt.counterArm='Base' }
                drive { $opt.workspaceDrive='E' }
                fs { $opt.expectedFileSystem='NTFS' }
                unpaired { if ($name -eq 'foreground') { $opt.pairedAC=0 } else { $opt.pairedRound=0 } }
            }
            $ok=$true
            try { & $entry @opt } catch { $ok=$false; if ($case -eq 'pass') { throw } }
            if ($ok -ne ($case -eq 'pass')) { throw "Unexpected guard result: $name $loopNo $case" }
            "PASS $name $loopNo $case"
        }
    }
}
$start = $text.IndexOf('$testGoals = ')
$end = $text.IndexOf('function Confirm-MavenAbc', $start)
$goals = [scriptblock]::Create($text.Substring($start, $end - $start))
$recorder = $ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Set-PhaseRecording'},$true)
. ([scriptblock]::Create($recorder.Extent.Text))
$expected = @('test', 'process-test-classes org.apache.maven.plugins:maven-surefire-plugin:3.6.1:test@default-test',
    'org.jacoco:jacoco-maven-plugin:0.8.16:prepare-agent@default org.apache.maven.plugins:maven-surefire-plugin:3.6.1:test@default-test')
if (!$text.Contains('@testGoals *> $mavenTestLog')) { throw 'Unexpected Maven argv suffix' }
$orderOptions = @()
$mavenAbcQ0 = 1
$baseOptions = '-Duser.home=D:\home -Djava.io.tmpdir=D:\tmp'
$settings = 'D:\bin\maven-abc.jfc'
$orig = $env:JAVA_TOOL_OPTIONS
try {
    foreach ($pairedRound in 1..3) {
        . $goals
        if ($testGoals.Count -ne $expected[$pairedRound-1].Split(' ').Count -or
            ($testGoals -join ' ') -cne $expected[$pairedRound-1]) { throw "Wrong goal vector: $pairedRound" }
        $traceDir = "C:\hobl_data\paired-L$pairedRound"
        foreach ($phase in 'build','test') {
            Set-PhaseRecording $phase
            if ($env:JAVA_TOOL_OPTIONS -cne "$baseOptions `"-XX:StartFlightRecording=settings=$settings,filename=$traceDir\$phase-%p.jfr,dumponexit=true`" -Xlog:jfr+startup=off") {
                throw 'Unexpected effective options'
            }
            "PASS arguments $abcArm $phase"
        }
    }
    $mavenAbcQ0 = 0
    $mavenAbcScore = 1
    $select = [scriptblock]::Create(($text -split '\r?\n' | Where-Object { $_ -match '^    \$label = if|^            \$previous = if|^\$captureJvm = ' }) -join "`n")
    $traceRun=$j4Q0=$j4Order=$null
    foreach ($pairedRound in 1..19) {
        . $select
        . $goals
        $index = $pairedRound - 1
        $arm = 'AABCCABBCAACBBACCBA'.Substring($index,1)
        if ($label -cne ('M{0:D2}' -f $index) -or $captureJvm -or $arm -cne $abcArm -or
            ($index -gt 0 -and $previous -cne ('M{0:D2}' -f ($index - 1))) -or
            ($testGoals -join ' ') -cne $expected['ABC'.IndexOf($arm)]) { throw "Invalid score $pairedRound" }
        "PASS score vector $label $arm"
    }
    $mavenAbcScore = 0
    . $goals
    if ($testGoals.Count -ne 1 -or $testGoals[0] -cne 'test') { throw 'Changed normal goal' }
    $orderOptions = @('-Dexample=a', '-Dexample=b')
    . $goals
    if (($testGoals -join ' ') -cne '-Dexample=a -Dexample=b test') { throw 'Changed order goal' }
    'PASS legacy arguments'
} finally {
    $env:JAVA_TOOL_OPTIONS = $orig
}
