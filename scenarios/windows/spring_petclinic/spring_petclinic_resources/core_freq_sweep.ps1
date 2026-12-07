# Copyright (c) Microsoft. Licensed under the MIT license.
param()
$ErrorActionPreference = 'Stop'

if ($env:PROCESSOR_ARCHITECTURE -ne 'ARM64') {
    throw ' ERROR - Native ARM64 shell required for core_freq_sweep'
}

$scriptDrive = Split-Path -Qualifier $PSScriptRoot
$outDir = Join-Path "$scriptDrive\hobl_data" 'core_freq_sweep'
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

$vswhere = (Get-Command vswhere.exe -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (-not $vswhere) {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
}
if (-not (Test-Path -LiteralPath $vswhere)) {
    throw ' ERROR - Cannot locate vswhere.exe'
}
$vsPath = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.ARM64 -property installationPath
if (-not $vsPath) {
    throw ' ERROR - Missing MSVC ARM64 toolchain'
}
$devCmd = Join-Path $vsPath 'Common7\Tools\VsDevCmd.bat'
if (-not (Test-Path -LiteralPath $devCmd)) {
    throw " ERROR - Missing VsDevCmd.bat at $devCmd"
}

Write-Host "Using ARM64 toolchain: $devCmd"
$work = New-Item -ItemType Directory -Force -Path (Join-Path $env:TEMP ("core-freq-sweep-" + [Guid]::NewGuid()))
Push-Location -LiteralPath $work.FullName
try {
    $asmSrc = Join-Path $PSScriptRoot 'core_freq_kernels.asm'
    $cSrc   = Join-Path $PSScriptRoot 'core_freq_sweep.c'
    & $env:ComSpec /d /c "call `"$devCmd`" -arch=arm64 >nul && armasm64 -nologo `"$asmSrc`" kernels.obj && cl /nologo /std:c11 /O2 /MT `"$cSrc`" kernels.obj powrprof.lib /link /INCREMENTAL:NO /OUT:core_freq_sweep.exe"
    if ($LASTEXITCODE -ne 0) {
        throw " ERROR - core_freq_sweep build failed (exit $LASTEXITCODE)"
    }
    Write-Host "Running core_freq_sweep.exe -> $outDir"
    & .\core_freq_sweep.exe $outDir
    if ($LASTEXITCODE -ne 0) {
        throw " ERROR - core_freq_sweep.exe failed (exit $LASTEXITCODE)"
    }
    foreach ($f in 'topology.csv', 'solo_sweep.csv', 'dvfs_ramp.csv', 'multicore_droop.csv') {
        $p = Join-Path $outDir $f
        if (-not (Test-Path -LiteralPath $p)) {
            throw " ERROR - Missing output file: $p"
        }
    }
    Write-Host "=== SOLO SWEEP SUMMARY ==="
    Get-Content -LiteralPath (Join-Path $outDir 'solo_sweep.csv') | ForEach-Object { Write-Host $_ }
    Write-Host "=== MULTICORE DROOP SUMMARY ==="
    Get-Content -LiteralPath (Join-Path $outDir 'multicore_droop.csv') | ForEach-Object { Write-Host $_ }
} finally {
    Pop-Location
    Remove-Item -LiteralPath $work.FullName -Recurse -Force -ErrorAction SilentlyContinue
}
