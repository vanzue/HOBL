# Copyright (c) Microsoft. Licensed under the MIT license.
param([Parameter(Mandatory)][string]$Jdk, [Parameter(Mandatory)][string]$Source,
      [Parameter(Mandatory)][string]$OutputDirectory)
$ErrorActionPreference = 'Stop'
$where = Get-Command vswhere.exe -CommandType Application -ErrorAction SilentlyContinue
$locator = if ($where) { $where.Source } else { Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe' }
if (!(Test-Path -LiteralPath $locator -PathType Leaf)) { throw ' ERROR - Cannot discover the ARM64 compiler: vswhere.exe missing' }
$vs = & $locator -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.ARM64 -property installationPath
if (!$vs) { throw ' ERROR - Attribution requires an installed MSVC ARM64 toolchain' }
$dev = Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
foreach ($file in $dev, $Source, "$Jdk\include\jvmti.h", "$Jdk\include\win32\jni_md.h") {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw " ERROR - Missing compiler input: $file" }
}
Write-Host "Building JVMTI map with $dev and headers from $Jdk in $OutputDirectory"
$null = New-Item -ItemType Directory -Force -Path $OutputDirectory
Push-Location -LiteralPath $OutputDirectory
$originalPath = $env:Path
try {
    $env:Path = "$(Split-Path -Parent $locator);$originalPath"
    & $env:ComSpec /d /c "call `"$dev`" -arch=arm64 >nul && cl /nologo /std:c11 /O2 /MT /LD /I`"$Jdk\include`" /I`"$Jdk\include\win32`" `"$Source`" /link /OUT:hobl_jitmap.dll"
    if ($LASTEXITCODE -or !(Test-Path -LiteralPath 'hobl_jitmap.dll' -PathType Leaf)) {
        throw ' ERROR - Cannot build the ARM64 JVMTI map library'
    }
} finally {
    $env:Path = $originalPath
    Pop-Location
}
