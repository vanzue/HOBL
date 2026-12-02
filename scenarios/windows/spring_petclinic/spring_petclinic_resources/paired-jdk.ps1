# Copyright (c) Microsoft. Licensed under the MIT license.
function Get-PairedJdk($root, $pin, [bool]$prepare) {
    $name = "microsoft-jdk-$($pin.package)-windows-aarch64.zip"
    $sha = $pin.'windows-aarch64.zip'
    $homeDir = Join-Path $root "jdk-$($pin.runtime)"
    if ($prepare -and !(Test-Path -LiteralPath $homeDir)) {
        $stage = (New-Item -ItemType Directory -Path (Join-Path $root "jdk-stage-$([guid]::NewGuid())")).FullName
        try {
            $zip = Join-Path $stage $name
            & curl.exe -fsSL --retry 2 --max-time 600 -o $zip "https://aka.ms/download-jdk/$name"
            if ($LASTEXITCODE -or (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $sha) {
                throw " ERROR - Download or SHA-256 verification failed: $name"
            }
            & tar.exe -xf $zip -C $stage
            if ($LASTEXITCODE) { throw " ERROR - Cannot unpack $name" }
            $dirs = @(Get-ChildItem -LiteralPath $stage -Directory)
            if ($dirs.Count -ne 1 -or !(Test-Path -LiteralPath "$($dirs[0].FullName)\bin\javac.exe")) {
                throw " ERROR - Invalid JDK archive: $name"
            }
            Set-Content -LiteralPath "$($dirs[0].FullName)\.hobl-sha256" -Value $sha
            [IO.Directory]::Move($dirs[0].FullName, $homeDir)
        } finally {
            Remove-Item -LiteralPath $stage -Recurse -Force
        }
    }
    $stamp = Join-Path $homeDir '.hobl-sha256'
    if (!(Test-Path -LiteralPath $stamp) -or (Get-Content -LiteralPath $stamp -Raw).Trim() -ne $sha) {
        throw " ERROR - Missing verified paired JDK: $homeDir"
    }
    $settings = & "$homeDir\bin\java.exe" -XshowSettings:properties -version 2>&1 | Out-String
    if ($LASTEXITCODE) { throw " ERROR - Cannot run $homeDir\bin\java.exe" }
    foreach ($pair in @{ 'java.vendor'='Microsoft'; 'os.arch'='aarch64'; 'java.runtime.version'=$pin.runtime }.GetEnumerator()) {
        if ($settings -cnotmatch ('(?m)^\s*' + [regex]::Escape($pair.Key) + ' = ' + [regex]::Escape($pair.Value) + '\s*$')) {
            throw " ERROR - Unexpected $($pair.Key) in $homeDir"
        }
    }
    Write-Host "Paired JDK: $homeDir (Microsoft $($pin.runtime), aarch64; archive SHA-256 $sha)"
    return $homeDir
}
