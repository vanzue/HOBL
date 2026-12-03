# Copyright (c) Microsoft. Licensed under the MIT license.
param([Parameter(Mandatory)][string]$Jdk, [Parameter(Mandatory)][string]$Repo,
      [Parameter(Mandatory)][string]$Source, [Parameter(Mandatory)][string]$OutputDirectory,
      [ValidateRange(128,1048576)][int]$Passes=131072)
$ErrorActionPreference = 'Stop'
$out = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
$where = Get-Command vswhere.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
$locator = if ($where) { $where.Source } else { Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe' }
if (!(Test-Path -LiteralPath $locator -PathType Leaf)) { throw ' ERROR - Cannot discover Visual Studio' }
$vs = & $locator -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.ARM64 -property installationPath
if (!$vs) { throw ' ERROR - Missing MSVC ARM64 toolchain' }
$dev = Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
$agent = Join-Path $Repo 'org\jacoco\org.jacoco.agent\0.8.13\org.jacoco.agent-0.8.13-runtime.jar'
foreach ($file in $dev, "$Source\lookup.c","$Source\reference.inc","$Source\Lookup.java","$Jdk\include\jni.h","$Jdk\bin\javac.exe",$agent,
          "$PSScriptRoot\lookup-canary.asm","$PSScriptRoot\lookup-canary.c") {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw " ERROR - Missing lookup input: $file" }
}
Write-Host "Building lookup with $dev and $Jdk using $Repo"
$asm = @('        AREA |.text|, CODE, READONLY, ALIGN=6','        EXPORT lookup_ref','        EXPORT lookup_ref_end')
$asm += (Get-Content -LiteralPath "$Source\reference.inc") -replace ':$',''
$asm += '        END'
$asm | Set-Content -LiteralPath "$out\reference.asm" -Encoding ascii
$oldPath = $env:Path
Push-Location -LiteralPath $out
try {
    $env:Path = "$(Split-Path -Parent $locator);$oldPath"
    & $env:ComSpec /d /c "call `"$dev`" -arch=arm64 >nul && armasm64 -nologo reference.asm ref.obj && cl /nologo /std:c11 /O2 /MT /LD /I`"$Jdk\include`" /I`"$Jdk\include\win32`" `"$Source\lookup.c`" ref.obj /link /MAP:lookup.map /OUT:lookup.dll"
    if ($LASTEXITCODE -or !(Test-Path -LiteralPath "$out\lookup.dll")) { throw ' ERROR - ARM64 lookup build failed' }
    & $env:ComSpec /d /c "call `"$dev`" -arch=arm64 >nul && armasm64 -nologo `"$PSScriptRoot\lookup-canary.asm`" counted.obj && cl /nologo /std:c11 /W4 /WX /O2 /MT `"$PSScriptRoot\lookup-canary.c`" counted.obj /link /INCREMENTAL:NO /OUT:lookup-canary.exe"
    if ($LASTEXITCODE -or !(Test-Path -LiteralPath "$out\lookup-canary.exe" -PathType Leaf)) { throw ' ERROR - ARM64 lookup calibration build failed' }
} finally {
    $env:Path = $oldPath
    Pop-Location
}
$classes=(New-Item -ItemType Directory -Path "$out\classes").FullName
& "$Jdk\bin\javac.exe" -proc:none -d $classes "$Source\Lookup.java"
if ($LASTEXITCODE) { throw ' ERROR - Lookup Java build failed' }
& "$Jdk\bin\java.exe" -cp $classes Lookup prepare $Source $Repo $out $agent
if ($LASTEXITCODE) { throw ' ERROR - Lookup cache/argument preparation failed' }
Set-Content -LiteralPath "$out\passes.txt" -Value $Passes -Encoding ascii
