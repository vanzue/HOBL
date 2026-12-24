# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.
# Lab-only. R = released image, A/B = two isolated images from the same release source.
param([switch]$Stage, [Alias('WorkloadDrive')][string]$SelectedDrive)

function Check-Image([string]$Directory, $Expected) {
    $ErrorActionPreference = 'Stop'
    $hashes = [ordered]@{}
    foreach ($file in 'bin/java.exe','bin/server/jvm.dll','bin/server/classes.jsa','lib/modules','release') {
        $actual = (Get-FileHash -LiteralPath (Join-Path $Directory $file)).Hash
        if ($actual -ne $Expected.files.$file) { throw " ERROR - Unexpected image content: $file under $Directory" }
        $hashes[$file] = $actual
    }
    return $hashes
}

function Select-LabImage([string]$Control,[string]$Variant,[string]$Repository,[int]$Loop,[string]$Data) {
    $ErrorActionPreference = 'Stop'
    $spec = Get-Content -LiteralPath "$PSScriptRoot\cds25-images.json" -Raw | ConvertFrom-Json
    if ($Variant -notin 'R','A','B' -or $Loop -notin 1..21) { throw ' ERROR - Invalid image arm' }
    if ($env:MAVEN_OPTS -or $env:JDK_JAVA_OPTIONS -or $env:_JAVA_OPTIONS -or
        $env:JAVA_TOOL_OPTIONS -match '(?i)Xshare:|patch-module|SharedArchiveFile|petclinic.lab.repository') {
        throw ' ERROR - Inherited JVM override'
    }
    $images = Join-Path (Split-Path -Parent $Control) $spec.directory
    $homes = @{ R=$Control; A="$images\A"; B="$images\B" }
    $chosen = $homes[$Variant]
    $evidence = "$Data\cds25"
    # Force normal built-in CDS or fail. No class patch or lookup counters.
    $env:JAVA_TOOL_OPTIONS += " -Xshare:on -Dpetclinic.lab.repository=$Repository"
    if ($Loop -eq 1) {
        $null = New-Item -ItemType Directory -Path $evidence
        Copy-Item -LiteralPath "$PSScriptRoot\cds25-images.json" -Destination $evidence
        if (Get-ChildItem -LiteralPath $Repository -Recurse -Force -Attributes ReparsePoint | Select-Object -First 1) {
            throw ' ERROR - Redirected repository entry'
        }
        foreach ($parent in $Repository,(Split-Path $Repository),(Split-Path (Split-Path $Repository))) {
            if ((Get-Item -LiteralPath $parent -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw ' ERROR - Redirected repository' }
        }
        $work = Join-Path $env:TEMP ('hobl-cds25-' + [guid]::NewGuid())
        $null = New-Item -ItemType Directory -Path $work
        try {
            & "$Control\bin\javac.exe" -encoding UTF-8 -d $work "$PSScriptRoot\CheckRealPath.java"
            if ($LASTEXITCODE) { throw ' ERROR - Path preflight compilation failed' }
            foreach ($key in 'R','A','B') {
                $imagePath = $homes[$key]
                $null = Check-Image $imagePath $spec.$key
                $preflight = "$evidence\preflight-$key.log"
                & "$imagePath\bin\java.exe" '-Xlog:cds=info' -cp $work CheckRealPath $Repository "$work\$key.tsv" *> $preflight
                if ($LASTEXITCODE -or !(Select-String -LiteralPath $preflight -Pattern 'Mapped static\s+region #0' -Quiet)) {
                    throw " ERROR - CDS or path verification failed for $key"
                }
                $digest = (Get-FileHash -LiteralPath "$work\$key.tsv").Hash
                if ($key -eq 'R') { $reference = $digest }
                if ($digest -ne $reference) { throw " ERROR - Repository results differ for $key" }
                "$key $digest" | Add-Content -LiteralPath "$evidence\paths.txt" -Encoding utf8
            }
        } finally {
            if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force }
        }
    }
    if (!(Test-Path -LiteralPath "$evidence\paths.txt")) { throw ' ERROR - Missing preflight evidence' }
    $hashes = Check-Image $chosen $spec.$Variant
    return [ordered]@{ home=$chosen; variant=$Variant; vendorVersion=$spec.$Variant.vendorVersion; files=$hashes; options=$env:JAVA_TOOL_OPTIONS }
}

if ($Stage) {
    $ErrorActionPreference = 'Stop'
    function log { process { Write-Host $_ } }
    $paths = & "$PSScriptRoot\spring_petclinic_workload.ps1" -WorkloadDrive $SelectedDrive
    if (!$paths.Runtime) { throw ' ERROR - Missing prepared Dev Drive' }
    $spec = Get-Content -LiteralPath "$PSScriptRoot\cds25-images.json" -Raw | ConvertFrom-Json
    if ($spec.directory -notmatch '^cds25-[a-f0-9]{16}$') { throw ' ERROR - Invalid experiment directory' }
    $null = Check-Image $paths.Runtime $spec.R
    $root = Join-Path (Split-Path -Parent $paths.Runtime) $spec.directory
    if (Test-Path -LiteralPath $root) {
        if ((Get-Item -LiteralPath $root -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw ' ERROR - Redirected image root' }
        foreach ($key in 'A','B') { $null = Check-Image "$root\$key" $spec.$key }
    } else {
        $tempRoot = "$root-$([guid]::NewGuid())"
        $null = New-Item -ItemType Directory -Path $tempRoot
        foreach ($key in 'A','B') {
            $zip = "$PSScriptRoot\cds25-$key.zip"
            if ((Get-FileHash -LiteralPath $zip).Hash -ne $spec.$key.zip) { throw " ERROR - Archive mismatch: $key" }
            [IO.Compression.ZipFile]::ExtractToDirectory($zip, "$tempRoot\$key")
            $null = Check-Image "$tempRoot\$key" $spec.$key
        }
        [IO.Directory]::Move($tempRoot,$root)
    }
    # Untimed first use of each java.exe, before the PPM and foreground callbacks.
    # Keep the original warm-ups, scoring, console monitor and all rejection rules intact.
    $repo = $paths.Repository
    $checkout = $paths.Checkout
    $rev = git -C $checkout rev-parse HEAD
    if ($LASTEXITCODE -or $rev -ne '1a87d2987d2cb7bd4247859db286b068cad1c40c') { throw ' ERROR - Wrong prime checkout' }
    $changes = git -C $checkout status --porcelain --untracked-files=all
    if ($LASTEXITCODE -or $changes) { throw ' ERROR - Modified prime checkout' }
    if ($env:MAVEN_OPTS -or $env:JDK_JAVA_OPTIONS -or $env:_JAVA_OPTIONS -or
        $env:JAVA_TOOL_OPTIONS -match '(?i)Xshare:|patch-module|SharedArchiveFile|petclinic.lab.repository') {
        throw ' ERROR - Inherited prime JVM override'
    }
    $env:JAVA_TOOL_OPTIONS += " -Xshare:on -Dpetclinic.lab.repository=$repo"
    $basePath = $env:Path
    $primeDir = Join-Path (Split-Path -Qualifier $PSScriptRoot) 'hobl_data\cds25-prime'
    $null = New-Item -ItemType Directory -Path $primeDir
    $launcher = Join-Path $PSScriptRoot 'PetClinicCacheHit.cmd'
    Set-Location -LiteralPath $checkout
    foreach ($key in 'R','A','B') {
        $env:JAVA_HOME = if ($key -eq 'R') { $paths.Runtime } else { "$root\$key" }
        $env:Path = "$env:JAVA_HOME\bin;$basePath"
        $logPath = Join-Path $primeDir "$key.log"
        & $launcher -o "-Dmaven.repo.local=$repo" clean test *> $logPath
        if ($LASTEXITCODE) { throw " ERROR - Offline startup failed for $key" }
        $body = [IO.File]::ReadAllText($logPath) -replace '\x1b\[[0-9;]*m',''
        if (!$body.Contains('PETCLINIC WRAPPER CACHE HIT 3.10.2') -or !$body.Contains('BUILD SUCCESS') -or
            !$body.Contains('Tests run: 83, Failures: 0, Errors: 0, Skipped: 4') -or !$body.Contains('Tomcat started on port')) {
            throw " ERROR - Incomplete offline startup for $key"
        }
        Write-Host "CDS PRIME VALID $key"
    }
    Write-Host 'CDS IMAGES READY'
}
