# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

function Get-PetClinicICacheJdk {
    param([string]$Root, [ValidateSet('A','B','C','D')][string]$Arm)
    $ErrorActionPreference = 'Stop'

    switch ($Arm) {
        'A' {
            $name = 'jdk'
            $dllHash = '3CA2ADA0482233F6C5C30EC61EF6346FD125CF4C27005CEA0FCBB53223A4EC4F'
        }
        'B' {
            $name = 'jdk-original'
            $zipHash = '7DB09C267CE37A8393A8F92C9402C252CDABCEE40EC59E9725AAE57A379DD8AC'
            $dllHash = '6EBBE234F776C3B8F10B9726133BC19A74CD2578685EC1AD20AA7CA6173FEDE8'
        }
        default {
            $name = 'jdk-batch'
            $zipHash = '12D9EB9BF9247A3D06D4629A27AC629E16D5B80908B4BFAE4EAE54E80C4B409E'
            $dllHash = 'C5BF0357954289C4DEF989F80C8C38F60526A00528B38EF72341CE5015F6319E'
        }
    }

    $jdk = Join-Path $Root $name
    $marker = '.hobl-icache.sha256'
    if ($Arm -ne 'A' -and !(Test-Path -LiteralPath $jdk)) {
        $zip = Join-Path $PSScriptRoot "$name.zip"
        if (!(Test-Path -LiteralPath $zip -PathType Leaf) -or (Get-FileHash -LiteralPath $zip).Hash -ne $zipHash) {
            throw " ERROR - Missing or mismatched PetClinic JDK archive: $zip"
        }
        # Publish only a complete, verified JDK. Never merge with an existing installation.
        $stage = Join-Path $Root "$name-$([guid]::NewGuid())"
        [IO.Compression.ZipFile]::ExtractToDirectory($zip, $stage)
        if ((Get-FileHash -LiteralPath "$stage\bin\server\jvm.dll").Hash -ne $dllHash) {
            throw " ERROR - Unexpected JVM extracted at $stage"
        }
        Set-Content -LiteralPath "$stage\$marker" -Value $zipHash -Encoding ascii
        # Windows can briefly hold a newly extracted file open without delete sharing.
        for ($attempt = 1; ; $attempt++) {
            try {
                [IO.Directory]::Move($stage, $jdk)
                break
            } catch [UnauthorizedAccessException], [IO.IOException] {
                if ($attempt -ge 6 -or (Test-Path -LiteralPath $jdk)) {
                    throw " ERROR - Cannot publish $stage to $jdk`: $($_.Exception.Message)"
                }
                Start-Sleep -Milliseconds (200 * $attempt)
            }
        }
    }
    if (!(Test-Path -LiteralPath $jdk -PathType Container) -or
        ((Get-Item -LiteralPath $jdk).Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        ($Arm -ne 'A' -and (!(Test-Path -LiteralPath "$jdk\$marker") -or
            (Get-Content -LiteralPath "$jdk\$marker" -Raw).Trim() -ne $zipHash))) {
        throw " ERROR - Missing, unmanaged or stale JDK at $jdk; check the selected volume"
    }
    $dll = Join-Path $jdk 'bin\server\jvm.dll'
    if (!(Test-Path -LiteralPath $dll -PathType Leaf) -or (Get-FileHash -LiteralPath $dll).Hash -ne $dllHash) {
        throw " ERROR - I-cache arm $Arm requires the pinned Windows ARM64 JVM at $dll"
    }
    "I-cache arm $Arm verified $dll SHA256=$dllHash" | log
    return $jdk
}

function Test-PetClinicICacheOptions {
    param([string]$JavaHome, [string]$Arm)
    $info = & "$JavaHome\bin\java.exe" -XshowSettings:properties -XX:+PrintFlagsFinal -version 2>&1 | Out-String
    $version = if ($Arm -eq 'A') { '25+36-LTS' } else { '25+36-local' }
    $batch = if ($Arm -eq 'D') { 'true' } else { 'false' }
    if ($LASTEXITCODE -ne 0 -or $info -notmatch 'os\.arch = aarch64\b' -or
        !$info.Contains("java.runtime.version = $version") -or
        $info -notmatch '\bTieredStopAtLevel\s+=\s+1\b' -or
        $info -notmatch '\bCICompilerCount\s+=\s+2\b' -or
        $info -notmatch '\bUseSerialGC\s+=\s+true\b' -or
        ($Arm -in 'C','D' -and $info -notmatch "\bBatchNMethodICacheFlushes\s+=\s+$batch\b")) {
        throw " ERROR - Unexpected JVM or flags for I-cache arm $Arm at $JavaHome"
    }
    "I-cache arm $Arm verified Java $version aarch64; JAVA_TOOL_OPTIONS=$env:JAVA_TOOL_OPTIONS" | log
}

function Save-PetClinicICacheEvidence {
    param([string]$Arm, [string]$JavaHome, [string]$Options, [string]$OutputDir,
        [string]$BuildLog, [string]$TestLog, [double]$BuildSeconds, [double]$TestSeconds)
    $ErrorActionPreference = 'Stop'
    if ($BuildSeconds -le 0 -or $TestSeconds -le 0) {
        throw " ERROR - Invalid I-cache phase timings: package=$BuildSeconds test=$TestSeconds"
    }
    $optionsLine = "Picked up JAVA_TOOL_OPTIONS: $Options"
    if (!(Select-String -LiteralPath $BuildLog -SimpleMatch $optionsLine -Quiet) -or
        @(Select-String -LiteralPath $TestLog -SimpleMatch $optionsLine).Count -lt 2) {
        throw " ERROR - Missing Maven or Surefire JVM options for I-cache arm $Arm"
    }
    $reports = Get-ChildItem -LiteralPath '.\target\surefire-reports' -Filter 'TEST-*.xml'
    if (!$reports) { throw ' ERROR - Missing Surefire reports' }
    $cases = foreach ($report in $reports) {
        [xml]$xml = Get-Content -LiteralPath $report.FullName -Raw
        if ($xml.SelectSingleNode('/testsuite/properties/property[@name="java.home"]').value -ne $JavaHome) {
            throw " ERROR - Wrong test JVM in $($report.Name)"
        }
        foreach ($test in $xml.testsuite.testcase) {
            if ($null -ne $test.failure -or $null -ne $test.error) {
                throw " ERROR - Failed test in $($report.Name)"
            }
            $status = if ($null -ne $test.skipped) { 'SKIP' } else { 'PASS' }
            "$status`t$($test.classname)`t$($test.name)"
        }
    }
    $dir = New-Item -ItemType Directory -Path (Join-Path $OutputDir "icache-$Arm-$([guid]::NewGuid())")
    $hash = (Get-FileHash -LiteralPath "$JavaHome\bin\server\jvm.dll").Hash
    "arm=$Arm`njava_home=$JavaHome`njvm_sha256=$hash`noptions=$Options" | Set-Content -LiteralPath "$dir\jvm.txt"
    "phase`tseconds`npackage`t$BuildSeconds`ntest`t$TestSeconds" | Set-Content -LiteralPath "$dir\phase-times.tsv"
    $cases | Sort-Object | Set-Content -LiteralPath "$dir\test-cases.tsv"
    Copy-Item -LiteralPath '.\target\jacoco.exec' -Destination $dir
    "I-cache arm $Arm evidence: $dir" | log
}
