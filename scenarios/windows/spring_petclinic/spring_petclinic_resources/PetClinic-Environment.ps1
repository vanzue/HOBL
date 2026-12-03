# Copyright (c) Microsoft. Licensed under the MIT license.
$ErrorActionPreference = 'Stop'
$PetClinicRevision = '6feeae0f13e0e258eedc99832416b42bb13779b1'

function Assert-PetClinicExit([string]$Task) {
    if ($LASTEXITCODE -ne 0) { throw " ERROR - $Task failed (exit $LASTEXITCODE)" }
}

function Get-PetClinicJdk($Root, $Pin, [bool]$Prepare) {
    $name = "microsoft-jdk-$($Pin.package)-windows-aarch64.zip"
    $sha = $Pin.'windows-aarch64.zip'
    $jdk = Join-Path $Root "jdk-$($Pin.runtime)"
    if ($Prepare -and !(Test-Path -LiteralPath $jdk)) {
        $stage = (New-Item -ItemType Directory -Path (Join-Path $Root "jdk-stage-$([guid]::NewGuid())")).FullName
        try {
            $zip = Join-Path $stage $name
            & curl.exe -fsSL --retry 2 --max-time 600 -o $zip "https://aka.ms/download-jdk/$name"
            Assert-PetClinicExit 'Downloading pinned JDK'
            if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $sha) {
                throw ' ERROR - Pinned JDK SHA-256 mismatch'
            }
            & tar.exe -xf $zip -C $stage
            Assert-PetClinicExit 'Extracting pinned JDK'
            $dirs = @(Get-ChildItem -LiteralPath $stage -Directory)
            if ($dirs.Count -ne 1 -or !(Test-Path -LiteralPath "$($dirs[0].FullName)\bin\javac.exe")) {
                throw ' ERROR - Invalid JDK archive'
            }
            Set-Content -LiteralPath "$($dirs[0].FullName)\.hobl-sha256" -Value $sha
            [IO.Directory]::Move($dirs[0].FullName, $jdk)
        } finally {
            Remove-Item -LiteralPath $stage -Recurse -Force
        }
    }
    if (!(Test-Path -LiteralPath "$jdk\.hobl-sha256") -or
        (Get-Content -LiteralPath "$jdk\.hobl-sha256" -Raw).Trim() -ne $sha) {
        throw " ERROR - Missing verified JDK at $jdk; re-run prep"
    }
    $settings = (& "$jdk\bin\java.exe" -XshowSettings:properties -version 2>&1 | Out-String)
    Assert-PetClinicExit 'Checking pinned JDK'
    foreach ($pair in @{ 'java.vendor'='Microsoft'; 'os.arch'='aarch64'; 'java.runtime.version'=$Pin.runtime }.GetEnumerator()) {
        if ($settings -cnotmatch ('(?m)^\s*' + [regex]::Escape($pair.Key) + ' = ' + [regex]::Escape($pair.Value) + '\s*$')) {
            throw " ERROR - Unexpected $($pair.Key) in $jdk"
        }
    }
    Write-Host "Pinned JDK: $jdk (Microsoft $($Pin.runtime), aarch64)"
    return $jdk
}

function Set-PetClinicEnvironment {
    param(
        [string]$WorkspaceDrive,
        [ValidateSet('ReFS','NTFS')][string]$ExpectedFilesystem = 'ReFS',
        [ValidateSet('powershell','pwsh')][string]$WrapperShell = 'pwsh',
        [string]$Root = '',
        [switch]$Prepare
    )
    if ([Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'Arm64') {
        throw ' ERROR - This matched-JDK experiment requires native Windows ARM64'
    }
    if (!$WorkspaceDrive) { $WorkspaceDrive = (Split-Path -Qualifier $PSScriptRoot).TrimEnd(':') }
    $volume = [IO.DriveInfo]::new("${WorkspaceDrive}:\")
    if (!$volume.IsReady -or $volume.DriveType -ne 'Fixed' -or $volume.DriveFormat -ne $ExpectedFilesystem) {
        throw " ERROR - Expected a ready local $ExpectedFilesystem volume at $WorkspaceDrive; no volume will be created or formatted"
    }
    foreach ($key in 'MAVEN_OPTS','MAVEN_ARGS','JAVA_TOOL_OPTIONS','_JAVA_OPTIONS','JDK_JAVA_OPTIONS','MAVEN_EXT_CLASS_PATH','MVNW_REPOURL') {
        if ([Environment]::GetEnvironmentVariable($key)) { throw " ERROR - Unexpected $key in baseline experiment" }
    }
    $shell = Get-Command "$WrapperShell.exe" -CommandType Application -ErrorAction Stop | Select-Object -First 1
    if (!$Root) { $Root = Join-Path $volume.RootDirectory 'hobl_bin\petclinic-optimized' }
    $root = [IO.Path]::GetFullPath($Root)
    if (![IO.Path]::GetPathRoot($root).Equals($volume.RootDirectory.FullName, [StringComparison]::OrdinalIgnoreCase)) {
        throw " ERROR - Workspace root is not on the selected volume: $root"
    }
    $ancestor = $root
    while (!(Test-Path -LiteralPath $ancestor)) { $ancestor = Split-Path -Parent $ancestor }
    $parent = Get-Item -LiteralPath $ancestor
    while ($parent) {
        if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw " ERROR - Redirected workspace ancestor: $($parent.FullName)" }
        $parent = $parent.Parent
    }
    $marker = Join-Path $root '.hobl-optimized-v1'
    if (!(Test-Path -LiteralPath $root) -and $Prepare) {
        New-Item -ItemType Directory -Path $root -Force | Out-Null
        Set-Content -LiteralPath $marker -Value $PetClinicRevision
    }
    if (!(Test-Path -LiteralPath $marker) -or (Get-Content -LiteralPath $marker -Raw).Trim() -ne $PetClinicRevision) {
        throw " ERROR - Missing or unrecognized optimized workspace at $root; re-run prep"
    }
    if (Get-ChildItem -LiteralPath $root -Force -Recurse -Attributes ReparsePoint | Select-Object -First 1) {
        throw " ERROR - Redirected path in full-volume workspace: $root"
    }
    $pin = Get-Content -LiteralPath "$PSScriptRoot\jdk.json" -Raw | ConvertFrom-Json
    $jdk = Get-PetClinicJdk $root $pin $Prepare.IsPresent
    $git = Join-Path $root 'git'
    if ($Prepare) {
        if (!(Test-Path -LiteralPath "$git\cmd\git.exe")) {
            $installedGit = (Get-Command git.exe -CommandType Application -ErrorAction Stop).Source
            $gitRoot = Split-Path (Split-Path $installedGit)
            if (!(Test-Path -LiteralPath "$gitRoot\cmd\git.exe")) {
                throw " ERROR - Cannot locate the complete Git installation from $installedGit"
            }
            robocopy $gitRoot $git /E /XJ /R:1 /W:1 /MT:8 /NFL /NDL /NP /NJH /NJS | Out-Null
            if ($LASTEXITCODE -ge 8) { throw " ERROR - Cannot stage Git at $git" }
        }
        foreach ($path in 'tmp','home\AppData\Local','home\AppData\Roaming','m2\repository','logs') {
            New-Item -ItemType Directory -Force -Path (Join-Path $root $path) | Out-Null
        }
    }
    foreach ($path in "$git\cmd\git.exe", "$root\tmp", "$root\home", "$root\m2\repository") {
        if (!(Test-Path -LiteralPath $path)) { throw " ERROR - Missing prep artifact: $path; re-run prep" }
    }
    $env:JAVA_HOME = $jdk
    $env:MAVEN_USER_HOME = "$root\m2"
    $env:MAVEN_SKIP_RC = '1'
    $env:TEMP = $env:TMP = "$root\tmp"
    $env:USERPROFILE = $env:HOME = "$root\home"
    $env:LOCALAPPDATA = "$env:USERPROFILE\AppData\Local"
    $env:APPDATA = "$env:USERPROFILE\AppData\Roaming"
    $env:HOMEDRIVE = "${WorkspaceDrive}:"
    $env:HOMEPATH = $env:USERPROFILE.Substring(2)
    $env:JAVA_TOOL_OPTIONS = "`"-Duser.home=$env:USERPROFILE`" `"-Djava.io.tmpdir=$env:TEMP`""
    $env:Path = "$jdk\bin;$git\cmd;$env:Path"
    $env:GIT_CONFIG_NOSYSTEM = '1'
    $env:GIT_CONFIG_GLOBAL = "$env:USERPROFILE\.gitconfig"
    $env:MVNW_PREFER_PWSH = if ($WrapperShell -eq 'pwsh') { 'true' } else { 'false' }
    $src = Join-Path $root 'spring-petclinic'
    if (!(Test-Path -LiteralPath $src) -and $Prepare) {
        & "$git\cmd\git.exe" clone --no-checkout https://github.com/spring-projects/spring-petclinic.git $src
        Assert-PetClinicExit 'Cloning PetClinic'
        & "$git\cmd\git.exe" -C $src checkout --detach $PetClinicRevision
        Assert-PetClinicExit 'Checking out pinned revision'
    }
    Set-Location -LiteralPath $src
    if ((& "$git\cmd\git.exe" rev-parse HEAD) -ne $PetClinicRevision) { throw " ERROR - Unexpected PetClinic revision at $src" }
    & "$git\cmd\git.exe" diff --quiet HEAD --
    Assert-PetClinicExit 'Checking unmodified PetClinic sources'
    if (& "$git\cmd\git.exe" status --porcelain --untracked-files=normal) { throw ' ERROR - Unexpected files in PetClinic checkout' }
    Assert-PetClinicExit 'Checking PetClinic worktree'
    $wrapper = "$root\experiment-wrapper\mvnw.cmd"
    if ($Prepare) {
        & "$PSScriptRoot\Install-PetClinicWrapper.ps1" -Project $src -Destination "$root\experiment-wrapper"
    }
    if (!(Test-Path -LiteralPath $wrapper)) { throw " ERROR - Missing experiment wrapper: $wrapper; re-run prep" }
    Write-Host "Workspace: $src; filesystem=$($volume.DriveFormat); wrapper=$($shell.Source)"
    return @{ Root=$root; Source=$src; Repo="$root\m2\repository"; Wrapper=$wrapper
              Jdk=$jdk; Pin=$pin; Filesystem=$volume.DriveFormat; Shell=$shell.Source }
}

function Save-PetClinicEvidence($Context, [string]$Round) {
    $reports = @(Get-ChildItem -LiteralPath "$($Context.Source)\target\surefire-reports" -Filter 'TEST-*.xml')
    if (!$reports.Count -or !(Select-String -Quiet -LiteralPath "$Round\test.log" -SimpleMatch 'Tests run: 56, Failures: 0, Errors: 0, Skipped: 2') -or
        !(Test-Path -LiteralPath "$($Context.Source)\target\jacoco.exec") -or
        (Get-Item -LiteralPath "$($Context.Source)\target\jacoco.exec").Length -le 0) {
        throw ' ERROR - Test/JaCoCo evidence differs from the pinned baseline'
    }
    $forks = 0
    foreach ($report in $reports) {
        $suite = ([xml](Get-Content -LiteralPath $report.FullName -Raw)).testsuite
        $props = @{}
        foreach ($p in $suite.SelectNodes('properties/property')) { $props[$p.name] = $p.value }
        $cases = @($suite.SelectNodes('testcase'))
        if (!$props.Count -and $cases.Count -and !@($cases | Where-Object { !$_.SelectSingleNode('skipped') }).Count) { continue }
        $forks++
        if ($props['java.runtime.version'] -cne $Context.Pin.runtime -or $props['java.vendor'] -cne 'Microsoft' -or
            $props['os.arch'] -cne 'aarch64' -or $props['java.home'] -ne $Context.Jdk) {
            throw " ERROR - Wrong actual Surefire JDK in $($report.Name)"
        }
        foreach ($key in 'java.home','java.io.tmpdir','user.home','basedir','localRepository','java.class.path','surefire.real.class.path','surefire.test.class.path') {
            if (!$props[$key]) { throw " ERROR - Missing fork property $key in $($report.Name)" }
            foreach ($path in $props[$key].TrimEnd(';').Split(';')) {
                if (![IO.Path]::GetFullPath($path).StartsWith("$($Context.Root)\", [StringComparison]::OrdinalIgnoreCase)) {
                    throw " ERROR - $key is outside the selected volume workspace: $path"
                }
            }
        }
    }
    if (!$forks) { throw ' ERROR - No executed Surefire fork evidence' }
    $version = (& $Context.Wrapper -v 2>&1 | Out-String)
    Assert-PetClinicExit 'Reading Maven version'
    if (!$version.Contains('Apache Maven 3.9.11') -or
        !$version.Contains("Maven home: $env:MAVEN_USER_HOME\", [StringComparison]::OrdinalIgnoreCase)) {
        throw " ERROR - Unexpected Maven distribution: $version"
    }
    @($version, "revision=$PetClinicRevision", "workspace=$($Context.Source)", "filesystem=$($Context.Filesystem)",
      "jdk=$($Context.Jdk)", "java_runtime=$($Context.Pin.runtime)", "wrapper_shell=$($Context.Shell)",
      "local_repository=$($Context.Repo)", "home=$env:USERPROFILE", "temp=$env:TEMP") | Set-Content "$Round\placement.txt"
    Compress-Archive -LiteralPath $reports.FullName -DestinationPath "$Round\tests.zip"
    Copy-Item -LiteralPath "$($Context.Source)\target\jacoco.exec" -Destination $Round
}
