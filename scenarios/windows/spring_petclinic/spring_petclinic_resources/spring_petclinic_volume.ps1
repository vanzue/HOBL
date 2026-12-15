# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

function Test-PetClinicDefaultJdk {
    param([string]$JavaHome)
    $dll = Join-Path $JavaHome 'bin\server\jvm.dll'
    return (Test-Path -LiteralPath "$JavaHome\bin\java.exe" -PathType Leaf) -and
        (Test-Path -LiteralPath $dll -PathType Leaf) -and
        (Get-FileHash -LiteralPath $dll -ErrorAction Stop).Hash -eq '3CA2ADA0482233F6C5C30EC61EF6346FD125CF4C27005CEA0FCBB53223A4EC4F'
}

function Set-PetClinicVolume {
    param([ValidatePattern('^[a-zA-Z]$')][string]$Drive, [switch]$Prep, [switch]$DefaultJvm)

    $ErrorActionPreference = 'Stop'
    $volume = [IO.DriveInfo]::new("${Drive}:\")
    if (!$volume.IsReady -or $volume.DriveType -ne 'Fixed') {
        throw " ERROR - Expected a ready local fixed volume at ${Drive}:"
    }
    $root = Join-Path $volume.RootDirectory 'hobl-petclinic-volume'
    $marker = Join-Path $root '.hobl-petclinic-v1'
    if ($Prep -and !(Test-Path -LiteralPath $root)) {
        New-Item -ItemType Directory -Path $root | Out-Null
        New-Item -ItemType File -Path $marker | Out-Null
    }
    if (!(Test-Path -LiteralPath $marker -PathType Leaf) -or
        ((Get-Item -LiteralPath $root).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw " ERROR - Missing or unmanaged PetClinic workspace: $root"
    }
    if ($Prep) {
        foreach ($dir in 'home', 'tmp', 'm2') {
            New-Item -ItemType Directory -Force -Path (Join-Path $root $dir) | Out-Null
        }
    }
    if ($DefaultJvm) {
        foreach ($name in 'JAVA_TOOL_OPTIONS', 'JDK_JAVA_OPTIONS', '_JAVA_OPTIONS', 'JDK_JAVAC_OPTIONS',
                 'MAVEN_OPTS', 'MAVEN_ARGS', 'MAVEN_DEBUG_OPTS', 'JVM_CONFIG_MAVEN_OPTS', 'MAVEN_BASEDIR',
                 'MAVEN_CONFIG', 'MVNW_REPOURL', 'MVNW_VERBOSE', 'HOBL_MVNW_CACHE_ONLY') {
            Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
        }
    }
    $env:USERPROFILE = $env:HOME = "$root\home"
    $env:TEMP = $env:TMP = "$root\tmp"
    $env:MAVEN_USER_HOME = "$root\m2"
    $env:MAVEN_SKIP_RC = '1'
    $env:JAVA_TOOL_OPTIONS = "$env:JAVA_TOOL_OPTIONS -Duser.home=$root\home -Djava.io.tmpdir=$root\tmp".Trim()
    "PetClinic volume: $($volume.Name) ($($volume.DriveFormat)); root=$root" | log
    return $root
}
