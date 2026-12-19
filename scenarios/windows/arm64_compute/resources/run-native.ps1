param([Parameter(Mandatory)][string]$OutputRoot)
$ErrorActionPreference = 'Stop'
if ($env:PROCESSOR_ARCHITECTURE -ne 'ARM64') { throw ' ERROR - Native ARM64 shell required' }
$vswhere = (Get-Command vswhere.exe -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (!$vswhere) { $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe' }
if (!(Test-Path -LiteralPath $vswhere)) { throw ' ERROR - Cannot locate vswhere' }
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.ARM64 -property installationPath
if (!$vs) { throw ' ERROR - Missing MSVC ARM64 toolchain' }
$dev = Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
if (!(Test-Path -LiteralPath $dev)) { throw " ERROR - Missing $dev" }
Write-Host "Using ARM64 toolchain: $dev"
$env:Path = "$(Split-Path -Parent $vswhere);$env:Path"
$out = New-Item -ItemType Directory -Force -Path (Join-Path $OutputRoot 'arm64-reference')
$work = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ("arm64-reference-" + [Guid]::NewGuid()))
Push-Location -LiteralPath $work.FullName
try {
    & $env:ComSpec /d /c "call `"$dev`" -arch=arm64 >nul && armasm64 -nologo `"$PSScriptRoot\kernels.asm`" kernels.obj && cl /nologo /std:c11 /O2 /MT `"$PSScriptRoot\reference.c`" kernels.obj /link /INCREMENTAL:NO /OUT:reference.exe"
    if ($LASTEXITCODE) { throw ' ERROR - Native reference build failed' }
    & $env:ComSpec /d /c '.\reference.exe > samples.csv'
    if ($LASTEXITCODE -or @(Import-Csv samples.csv).Count -ne 36) { throw ' ERROR - Incomplete native samples' }
    $sources = @{}
    foreach ($name in 'reference.c','kernels.S','run.py','kernels.asm','run-native.ps1') {
        $text = [IO.File]::ReadAllText((Join-Path $PSScriptRoot $name)).Replace("`r`n","`n")
        $sha = [Security.Cryptography.SHA256]::Create()
        try { $hash = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($text))).Replace('-','').ToLowerInvariant() } finally { $sha.Dispose() }
        $sources[$name] = $hash
    }
    $refSources = @{}
    foreach ($n in 'reference.c','kernels.S','run.py') { $refSources[$n] = $sources[$n] }
    @{os='Windows'; host=$env:COMPUTERNAME; system=[Environment]::OSVersion.VersionString; sources=$refSources; build_inputs=$sources} |
        ConvertTo-Json | Set-Content -Encoding utf8 -LiteralPath (Join-Path $out.FullName 'machine.json')
    Copy-Item samples.csv -Destination $out.FullName
} finally {
    Pop-Location
    foreach ($n in 'reference.exe','reference.obj','kernels.obj','samples.csv') {
        $f = Join-Path $work.FullName $n
        if (Test-Path -LiteralPath $f) { Remove-Item -LiteralPath $f }
    }
    if (!(Get-ChildItem -LiteralPath $work.FullName -Force)) { Remove-Item -LiteralPath $work.FullName }
}
