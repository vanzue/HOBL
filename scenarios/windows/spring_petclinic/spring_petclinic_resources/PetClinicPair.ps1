# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.
# Experiment helpers for the pinned Windows foreground workload, not part of the upstream checkout.

function Assert-PinnedText([string]$Path, [string]$Expected) {
    $content = [IO.File]::ReadAllText($Path).ReplaceLineEndings("`n")
    $digest = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($content)))
    if ($digest -ne $Expected) { throw " ERROR - Unexpected pinned input $Path ($digest)" }
}

function New-PathPair([string]$Output, [string]$Repository) {
    $ErrorActionPreference = 'Stop'
    $java = "$env:JAVA_HOME\bin\java.exe"
    $javac = "$env:JAVA_HOME\bin\javac.exe"
    $zip = [IO.Compression.ZipFile]::OpenRead("$env:JAVA_HOME\lib\src.zip")
    try {
        $entry = $zip.GetEntry('java.base/sun/nio/fs/WindowsLinkSupport.java')
        if (!$entry) { throw ' ERROR - No WindowsLinkSupport source in pinned JDK' }
        $reader = [IO.StreamReader]::new($entry.Open())
        try { $source = $reader.ReadToEnd().ReplaceLineEndings("`n") } finally { $reader.Dispose() }
    } finally { $zip.Dispose() }
    $digest = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($source)))
    if ($digest -ne 'B205E8EB91C35DDE7D64E39E5C1D8AE83C5A6873E94B6F8C1FEFDD10A7040E8D') { throw " ERROR - Unexpected WindowsLinkSupport source: $digest" }
    if ($Repository -notmatch '^[A-Za-z]:\\[a-zA-Z0-9_.\\ -]+$') { throw ' ERROR - Expected a local repository path' }
    foreach ($p in @($Repository, (Split-Path $Repository), (Split-Path (Split-Path $Repository)))) {
        if ((Get-Item -LiteralPath $p -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw ' ERROR - Redirected repository' }
    }
    $reparse = Get-ChildItem -LiteralPath $Repository -Recurse -Force -Attributes ReparsePoint | Select-Object -First 1
    if ($reparse) { throw ' ERROR - Repository contains reparse points' }
    # Compile from the installed JDK sources into two private module directories. Both
    # Maven arms use the same module loading and counters. No JDK installation writes.
    $header = 'class WindowsLinkSupport {'
    $anchor = '        // iterate through each component to get its actual name in the'
    if ($source.Split([string[]]@($header),[StringSplitOptions]::None).Count -ne 2 -or
        $source.Split([string[]]@($anchor),[StringSplitOptions]::None).Count -ne 2) { throw ' ERROR - Unexpected patch point' }
    $probe = @'
    private static final class Lab {
        static final java.util.concurrent.atomic.LongAdder stock = new java.util.concurrent.atomic.LongAdder();
        static final java.util.concurrent.atomic.LongAdder fast = new java.util.concurrent.atomic.LongAdder();
        static {
            Runtime.getRuntime().addShutdownHook(new Thread(() -> System.err.println(
                "PETCLINIC REALPATH arm=@ARM@ stock=" + stock.sum() + " fast=" + fast.sum())));
        }
    }
'@
    $body = @'
        // Lab restriction: only follow-link lookups in this exact local cache tree.
        // Reject ambiguous names, aliases, redirects and errors back to the original path walk.
        if (resolveLinks && input.isAbsolute() && path.startsWith("@ROOT@") && path.equals(input.toString())) {
            if (@CANDIDATE@) {
                try {
                    String byHandle = getFinalPath(input);
                    if (path.equals(byHandle)) {
                        Lab.fast.increment();
                        return byHandle;
                    }
                } catch (IOException ignored) { /* preserve the original path walk and exception */ }
            }
            Lab.stock.increment();
        }
'@
    $body = $body.Replace('@ROOT@', ($Repository + '\').Replace('\','\\'))
    $work = Join-Path $env:TEMP ('hobl-rp-' + [guid]::NewGuid())
    $null = New-Item -ItemType Directory -Path "$work\src\sun\nio\fs" -Force
    try {
        & $javac -encoding UTF-8 -d $work "$PSScriptRoot\CheckRealPath.java"
        if ($LASTEXITCODE) { throw ' ERROR - Cannot compile path check' }
        foreach ($variant in 'A','B') {
            $file = "$work\src\sun\nio\fs\WindowsLinkSupport.java"
            $patched = $source.Replace($header, $header + "`n" + $probe.Replace('@ARM@',$variant)).Replace($anchor, $body.Replace('@CANDIDATE@', ($variant -eq 'B').ToString().ToLowerInvariant()) + "`n" + $anchor)
            [IO.File]::WriteAllText($file,$patched)
            & $javac -encoding UTF-8 --patch-module "java.base=$work\src" -d "$Output\$variant" $file
            if ($LASTEXITCODE) { throw " ERROR - Cannot compile path arm $variant" }
        }
        foreach ($variant in 'stock','A','B') {
            $opts = @()
            if ($variant -ne 'stock') { $opts = @('-Xshare:off',"--patch-module=java.base=$Output\$variant") }
            & $java @opts -cp $work CheckRealPath $Repository "$work\$variant.tsv" *> "$Output\check-$variant.log"
            if ($LASTEXITCODE) { throw " ERROR - Path preflight failed on $variant" }
            $digest = (Get-FileHash -LiteralPath "$work\$variant.tsv").Hash
            if ($variant -eq 'stock') { $reference = $digest }
            if ($reference -ne $digest) { throw " ERROR - Path results differ for $variant" }
            if ($variant -eq 'B' -and !(Select-String -Path "$Output\check-B.log" -Pattern 'arm=B stock=\d+ fast=[1-9]\d*' -Quiet)) {
                throw ' ERROR - No candidate hits in the preflight'
            }
        }
        Set-Content -LiteralPath "$Output\checked.txt" -Value $reference
    } finally {
        if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force }
    }
}

function Initialize-Pair([string]$Mode,[string]$Arm,[int]$Loop,[string]$Repository,[string]$Data) {
    $ErrorActionPreference = 'Stop'
    $order = 'ABABBAABBA'; $width = 2
    if ($Mode -eq 'combined') {
        $order = 'ABC' + 'ABC' + 'BCA' + 'CAB' + 'CBA' + 'ACB' + 'BAC'; $width = 3
    }
    if ($Mode -eq 'rebuilt') {
        $order = 'RAB' + 'RAB' + 'ABR' + 'BRA' + 'BAR' + 'RBA' + 'ARB'; $width = 3
    }
    if ($Mode -notin 'wrapper','realpath','combined','rebuilt' -or $Loop -lt 1 -or $Loop -gt $order.Length -or [string]$order[$Loop-1] -cne $Arm) { throw ' ERROR - Wrong arm order' }
    if ($env:MAVEN_OPTS -or $env:MVNW_REPOURL -or $env:MVNW_VERBOSE -or $env:JDK_JAVA_OPTIONS -or $env:_JAVA_OPTIONS) { throw ' ERROR - Unexpected Maven/JDK options' }
    $checkout = (Get-Location).Path
    Assert-PinnedText "$checkout\mvnw.cmd" 'BDDEECD8B479696FB18394C3347CF6CD97AE87A2272D5CD20BEB4CABE85F65FE'
    Assert-PinnedText "$checkout\.mvn\wrapper\maven-wrapper.properties" '5253B98E621741C98D3F73647973DCC44B22511C96AF73971CE6D88F12FB84C7'
    $mvn = "$env:MAVEN_USER_HOME\wrapper\dists\apache-maven-3.10.2\029671b4cede4cdd1ecdf50317a87c5a891b68e78ab1d012b4086b815835387d\bin\mvn.cmd"
    if (!(Test-Path -LiteralPath $mvn -PathType Leaf)) { throw ' ERROR - No pinned Maven cache hit' }
    $run = [ordered]@{mode=$Mode; arm=$Arm; loop=$Loop; pair=[int][Math]::Floor(($Loop-1)/$width); launcher='.\mvnw.cmd'; mvn=(Get-FileHash -LiteralPath $mvn).Hash}
    if ($Mode -in 'combined','rebuilt' -or ($Mode -eq 'wrapper' -and $Arm -eq 'B')) {
        $run.launcher = "$PSScriptRoot\PetClinicCacheHit.cmd"
    }
    if ($Mode -in 'realpath','combined') {
        # Use exactly 22501's two modules. With Fast Wrapper in all three arms,
        # A=unmodified runtime, B=stock walk module, C=handle lookup module.
        $variant = if ($Mode -eq 'combined') { @{A='none'; B='A'; C='B'}[$Arm] } else { $Arm }
        $run['pathArm'] = $variant
        $out = "$Data\path-modules"
        if ($out -match '\s') { throw ' ERROR - Expected a simple lab path' }
        if ($Loop -eq 1) {
            $null = New-Item -ItemType Directory -Path $out
            New-PathPair $out $Repository
        }
        $run['preflight'] = (Get-Content -LiteralPath "$out\checked.txt" -Raw).Trim()
        if ($variant -ne 'none') {
            $run['module'] = (Get-FileHash -LiteralPath "$out\$variant\sun\nio\fs\WindowsLinkSupport.class").Hash
            # Only Maven receives these options, never Surefire or the post-run verifier.
            $env:MAVEN_OPTS = "-Xshare:off --patch-module=java.base=$out\$variant"
        }
    }
    return $run
}

function Save-Pair($Run,[string]$BuildLog,[string]$TestLog,[string]$Destination) {
    $ErrorActionPreference = 'Stop'
    foreach ($phase in 'package','test') {
        $file = if ($phase -eq 'package') { $BuildLog } else { $TestLog }
        $body = [IO.File]::ReadAllText($file) -replace '\x1b\[[0-9;]*m',''
        $hit = $body.Contains('PETCLINIC WRAPPER CACHE HIT 3.10.2')
        if ($hit -ne ($Run.mode -in 'combined','rebuilt' -or ($Run.mode -eq 'wrapper' -and $Run.arm -eq 'B'))) { throw " ERROR - Unexpected launcher for $phase" }
        if ($Run.mode -eq 'rebuilt') {
            if (!$body.Contains('Picked up JAVA_TOOL_OPTIONS: ' + $env:JAVA_TOOL_OPTIONS) -or
                !$body.Contains('-Xshare:on') -or $body -match 'Xshare:off|--patch-module|PETCLINIC REALPATH|Unable to use shared archive') {
                throw " ERROR - Invalid CDS options for $phase"
            }
        }
        $count = [regex]::Matches($body,'PETCLINIC REALPATH arm=([AB]) stock=(\d+) fast=(\d+)')
        if ($count.Count -ne [int]($Run.pathArm -in 'A','B')) { throw " ERROR - Wrong path probe count for $phase ($($count.Count))" }
        $phaseResult = [ordered]@{cacheHit=$hit}
        if ($count.Count) {
            $fields = $count[0].Groups
            if ($fields[1].Value -ne $Run.pathArm) { throw ' ERROR - Wrong path arm' }
            $phaseResult['stock'] = [long]$fields[2].Value
            $phaseResult['fast'] = [long]$fields[3].Value
        }
        if ($body -notmatch 'Total time:\s*([\d.]+) s') { throw " ERROR - No inner timer for $phase" }
        $phaseResult['maven'] = $Matches[1]
        $Run[$phase] = $phaseResult
    }
    $Run | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath "$Destination\arm.json" -Encoding utf8
}
