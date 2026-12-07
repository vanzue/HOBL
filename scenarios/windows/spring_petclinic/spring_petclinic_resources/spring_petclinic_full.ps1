# Copyright (c) Microsoft. Licensed under the MIT license.
param(
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z]$')][string]$workspaceDrive,
    [Parameter(Mandatory)][ValidateSet('Prep','Run')][string]$Mode,
    [switch]$HibernateProbe,
    [switch]$ValidatedPmu,
    [switch]$Attribution,
    [switch]$NoTrace,
    [ValidatePattern('^$|^\d+$')][string]$PinCore = '',
    [switch]$PinExclusive,
    [ValidateSet('package','test','all')][string]$PinScope = 'package',
    [ValidateSet('default','epsilon','serial')][string]$PackageGc = 'default'
)
$ErrorActionPreference = 'Stop'
$round = $null
trap {
    if ($Attribution -and $round -and !(Test-Path -LiteralPath (Join-Path $data (Split-Path -Leaf $round)))) {
        Copy-Item -LiteralPath $round -Destination $data -Recurse -ErrorAction Continue
    }
    break
}
$volume = [IO.DriveInfo]::new("${workspaceDrive}:\")
if (!$volume.IsReady -or $volume.DriveType -ne 'Fixed' -or $volume.DriveFormat -ne 'ReFS') {
    throw " ERROR - Expected a ready local ReFS volume at $workspaceDrive"
}
$rev = '6feeae0f13e0e258eedc99832416b42bb13779b1'
$root = Join-Path $volume.RootDirectory 'hobl-petclinic-paired'
$src = Join-Path $root 'spring-petclinic'
$repo = Join-Path $root 'm2\repository'
. (Join-Path $PSScriptRoot 'paired-jdk.ps1')
$pin = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'paired-jdk.json') | ConvertFrom-Json
$git = Join-Path $root 'git'
$marker = Join-Path $root '.hobl-paired-v1'
$data = "$(Split-Path -Qualifier $PSScriptRoot)\hobl_data"
$isPrep = $Mode -eq 'Prep'

function Assert-Exit($task) {
    if ($LASTEXITCODE -ne 0) { throw " ERROR - $task failed (exit $LASTEXITCODE)" }
}
function Copy-ToolTree($source, $dest) {
    Write-Host "Staging $source at $dest"
    robocopy $source $dest /E /XJ /R:1 /W:1 /MT:8 /NFL /NDL /NP /NJH /NJS | Out-Null
    if ($LASTEXITCODE -ge 8) { throw " ERROR - Failed to stage $source at $dest" }
}

if (!(Test-Path -LiteralPath $root) -and $isPrep) {
    New-Item -ItemType Directory -Path $root | Out-Null
    Set-Content -LiteralPath $marker -Value $rev
}
if (!(Test-Path -LiteralPath $marker -PathType Leaf) -or (Get-Content -LiteralPath $marker -Raw).Trim() -ne $rev -or
    (Get-Item -LiteralPath $root).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw " ERROR - Missing or unrecognized paired workspace: $root"
}
if (Get-ChildItem -LiteralPath $root -Force -Recurse -Attributes ReparsePoint | Select-Object -First 1) {
    throw " ERROR - Redirected path in ReFS workspace: $root"
}
foreach ($key in 'MAVEN_OPTS','MAVEN_ARGS','JAVA_TOOL_OPTIONS','_JAVA_OPTIONS','JDK_JAVA_OPTIONS','MAVEN_EXT_CLASS_PATH') {
    if ([Environment]::GetEnvironmentVariable($key)) { throw " ERROR - Unexpected $key in paired experiment" }
}
$jdk = Get-PairedJdk $root $pin $isPrep
if ($isPrep) {
    if ($Attribution) {
        & "$PSScriptRoot\build-jitmap.ps1" -Jdk $jdk -Source "$PSScriptRoot\phaseclock\jit-map.c" -OutputDirectory "$root\jit-tools"
    }
    if (!(Test-Path -LiteralPath "$git\cmd\git.exe")) {
        $gitRoot = Split-Path (Split-Path (Get-Command git.exe -CommandType Application).Source)
        if (!(Test-Path "$gitRoot\cmd\git.exe")) { throw " ERROR - Git installation not found: $gitRoot" }
        Copy-ToolTree $gitRoot $git
    }
    foreach ($path in 'tmp','home\AppData\Local','home\AppData\Roaming','logs') {
        New-Item -ItemType Directory -Force (Join-Path $root $path) | Out-Null
    }
}
$env:JAVA_HOME = $jdk
$env:HOBL_PAIRED_JAVA_RUNTIME = $pin.runtime
$env:MAVEN_USER_HOME = "$root\m2"
$env:MAVEN_SKIP_RC = '1'
$env:TEMP = $env:TMP = "$root\tmp"
$env:USERPROFILE = $env:HOME = "$root\home"
$env:LOCALAPPDATA = "$env:USERPROFILE\AppData\Local"
$env:APPDATA = "$env:USERPROFILE\AppData\Roaming"
$env:HOMEDRIVE = "${workspaceDrive}:"
$env:HOMEPATH = $env:USERPROFILE.Substring(2)
$env:JAVA_TOOL_OPTIONS = "-Duser.home=$env:USERPROFILE -Djava.io.tmpdir=$env:TEMP"
$env:Path = "$jdk\bin;$git\cmd;$env:Path"
$env:GIT_CONFIG_NOSYSTEM = '1'
$env:GIT_CONFIG_GLOBAL = "$env:USERPROFILE\.gitconfig"
if (!(Test-Path -LiteralPath $src) -and $isPrep) {
    & "$git\cmd\git.exe" clone --no-checkout https://github.com/spring-projects/spring-petclinic.git $src
    Assert-Exit 'Cloning PetClinic'
    git -C $src checkout --detach $rev
    Assert-Exit 'Checking out pinned revision'
}
Set-Location -LiteralPath $src
if ((git rev-parse HEAD) -ne $rev) { throw " ERROR - Unexpected revision in $src" }
git diff --quiet HEAD --
Assert-Exit 'Verifying clean PetClinic sources'
$repoArg = "-Dmaven.repo.local=$repo"
if ($isPrep) {
    & .\mvnw.cmd $repoArg clean verify *> "$root\logs\prep.log"
    Assert-Exit "Warming Maven dependencies (see $root\logs\prep.log)"
    exit 0
}

$round = (New-Item -ItemType Directory -Path "$root\logs\round-$([guid]::NewGuid())").FullName
$probe = Join-Path $round 'phaseclock'
$tools = Join-Path $PSScriptRoot 'phaseclock'
$java = "$jdk\bin\java.exe"
& .\mvnw.cmd -o $repoArg clean *> "$round\clean.log"
Assert-Exit 'Offline clean'
if (-not $NoTrace -or $PinCore) {
    & $java "$tools\BuildPhaseBundle.java" $tools $repo $probe
    Assert-Exit 'Building phase agent'
} else {
    New-Item -ItemType Directory -Force $probe | Out-Null
}
if ($Attribution) { Copy-Item -LiteralPath "$root\jit-tools\hobl_jitmap.dll" -Destination $probe }
$stock = $env:JAVA_TOOL_OPTIONS
$times = [ordered]@{}
$clocks = @('phase,start_utc_ms,end_utc_ms,wall_ns')
foreach ($phase in 'package','test') {
    $argsMaven = @('-o', $repoArg)
    if ($Attribution -and $phase -eq 'test') { $argsMaven += '-Dsurefire.runOrder=alphabetical' }
    if ($phase -eq 'package') { $argsMaven += '-DskipTests' }
    $argsMaven += $phase
    $pinThisPhase = [bool]$PinCore -and ($PinScope -eq 'all' -or $PinScope -eq $phase)
    if ($NoTrace) {
        $env:JAVA_TOOL_OPTIONS = $stock
        if ($pinThisPhase) {
            $env:JAVA_TOOL_OPTIONS += " `"-javaagent:$probe\phase-agent.jar=pinonly:$phase`" --enable-native-access=ALL-UNNAMED -Dhobl.pinCore=$PinCore -Dhobl.pinScope=$PinScope"
            if ($PinExclusive) { $env:JAVA_TOOL_OPTIONS += ' -Dhobl.pinExclusive=true' }
        }
    } else {
        $env:JAVA_TOOL_OPTIONS = "$stock `"-javaagent:$probe\phase-agent.jar=full:$phase`""
        if ($pinThisPhase) {
            $env:JAVA_TOOL_OPTIONS += " --enable-native-access=ALL-UNNAMED -Dhobl.pinCore=$PinCore -Dhobl.pinScope=$PinScope"
            if ($PinExclusive) { $env:JAVA_TOOL_OPTIONS += ' -Dhobl.pinExclusive=true' }
        }
    }
    if ($phase -eq 'package' -and $PackageGc -eq 'epsilon') {
        $env:JAVA_TOOL_OPTIONS += ' -XX:+UnlockExperimentalVMOptions -XX:+UseEpsilonGC -Xms4g -Xmx8g'
    } elseif ($phase -eq 'package' -and $PackageGc -eq 'serial') {
        $env:JAVA_TOOL_OPTIONS += ' -XX:+UseSerialGC -Xms4g -Xmx8g'
    }
    if ($HibernateProbe -and $phase -eq 'test') { $env:JAVA_TOOL_OPTIONS += ' -Dhobl.hibernateProbe=true' }
    if ($Attribution -and $phase -eq 'test') {
        $nativeFlag = if ($pinThisPhase) { '' } else { ' --enable-native-access=ALL-UNNAMED' }
        $env:JAVA_TOOL_OPTIONS += "$nativeFlag " + ((Get-Content -LiteralPath "$tools\attribution.options") -join ' ')
    }
    $begin = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    $duration = Measure-Command { & .\mvnw.cmd @argsMaven *> "$round\$phase.log" }
    $finish = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    Assert-Exit "Offline $phase (see $round\$phase.log)"
    if ($pinThisPhase) {
        $pinFiles = if ($phase -eq 'package') { @('pin-core.txt') } else { @('pin-core-test.txt', 'pin-core-fork.txt') }
        foreach ($pf in $pinFiles) {
            $pinFile = Join-Path $probe $pf
            if (!(Test-Path -LiteralPath $pinFile -PathType Leaf) -or
                !(Select-String -Quiet -LiteralPath $pinFile -Pattern "^requested_core=$PinCore$")) {
                throw " ERROR - Expected calling-thread pin evidence for core $PinCore in $pinFile"
            }
            if ($PinExclusive -and !(Select-String -Quiet -LiteralPath $pinFile -Pattern '^exclusive=true$')) {
                throw " ERROR - Expected exclusive pin evidence in $pinFile"
            }
        }
    }
    $times[$phase] = $duration.TotalSeconds
    $clocks += "$phase,$begin,$finish,$($duration.Ticks * 100)"
}
$env:JAVA_TOOL_OPTIONS = $stock
$clocks | Set-Content "$probe\commands.csv"
if (-not $NoTrace) {
    foreach ($role in 'package','test','fork') {
        $readArgs = @("$probe\$role.jfr", $role)
        if ($HibernateProbe -and $role -eq 'fork') {
            $readArgs += $(if ($ValidatedPmu) { '--windows-pmu' } else { '--hibernate' })
            if ($Attribution) { $readArgs += '--attribution' }
        }
        & $java -cp "$probe\classes" ReadPhases @readArgs > "$probe\$role-spans.tsv"
        Assert-Exit "Validating $role JFR"
    }
}
$reports = @(Get-ChildItem "$src\target\surefire-reports\TEST-*.xml")
if (!$reports.Count -or !(Select-String -Quiet -LiteralPath "$round\test.log" -Pattern 'Tests run: 56, Failures: 0, Errors: 0, Skipped: 2') -or
    (Get-Item "$src\target\jacoco.exec").Length -le 0) { throw ' ERROR - Test/coverage evidence is missing or differs from baseline' }
foreach ($report in $reports) {
    $suite = ([xml](Get-Content $report.FullName -Raw)).testsuite
    $properties = @($suite.SelectNodes('properties/property'))
    $cases = @($suite.SelectNodes('.//testcase'))
    # Surefire writes no fork properties when the very first suite is entirely skipped.
    if ($Attribution -and !$properties.Count -and $cases.Count -and !@($cases | Where-Object { !$_.SelectSingleNode('skipped') }).Count) { continue }
    $props = @{}
    foreach ($p in $properties) { $props[$p.name] = $p.value }
    if ($props['java.runtime.version'] -cne $pin.runtime -or $props['java.vendor'] -cne 'Microsoft' -or
        $props['os.arch'] -cne 'aarch64' -or $props['java.home'] -ne $jdk) {
        throw " ERROR - Wrong Surefire JDK in $($report.Name): $($props['java.runtime.version']) at $($props['java.home'])"
    }
    foreach ($key in 'java.home','java.io.tmpdir','user.home','basedir','localRepository','java.class.path','surefire.real.class.path','surefire.test.class.path') {
        if (!$props[$key]) { throw " ERROR - Missing $key in $($report.Name)" }
        foreach ($path in $props[$key].TrimEnd(';').Split(';')) {
            if (!$path.StartsWith("$root\", [StringComparison]::OrdinalIgnoreCase)) { throw " ERROR - Unexpected $key path: $path" }
        }
    }
}
$version = (& .\mvnw.cmd -v 2>&1 | Out-String)
Assert-Exit 'Reading Maven version'
if (!$version.Contains("Maven home: $env:MAVEN_USER_HOME\", [StringComparison]::OrdinalIgnoreCase) -or
    !$version.Contains('Apache Maven 3.9.11')) { throw " ERROR - Unexpected Maven distribution: $version" }
@($version, "revision=$rev", "workspace=$src", "filesystem=$($volume.DriveFormat)", "reports=$($reports.Count)") +
    @('java.home','java.io.tmpdir','user.home','localRepository','java.runtime.version','java.vendor','os.arch' |
        ForEach-Object { "$_=$($props[$_])" }) | Set-Content "$round\placement.txt"
Compress-Archive -LiteralPath $reports.FullName -DestinationPath "$probe\tests.zip"
Copy-Item -LiteralPath "$src\target\jacoco.exec" -Destination $probe
if ($Attribution) {
    & .\mvnw.cmd -o $repoArg org.jacoco:jacoco-maven-plugin:0.8.13:report *> "$round\coverage.log"
    Assert-Exit 'Exporting offline application coverage'
    Copy-Item -LiteralPath "$src\target\site\jacoco\jacoco.xml" -Destination $probe
}
$total = $times.package + $times.test
$metrics = @("scenario_runtime,$total", "build_time,$($times.package)", "test_time,$($times.test)")
$metrics | Set-Content "$round\metrics.csv"
$metrics | Set-Content "$data\spring_petclinic_results.csv"
if ($NoTrace) {
    $loopsCsv = Join-Path $data 'clean_baseline_loops.csv'
    if (!(Test-Path -LiteralPath $loopsCsv)) {
        'round,build_time,test_time,scenario_runtime' | Set-Content -LiteralPath $loopsCsv
    }
    "$(Split-Path -Leaf $round),$($times.package),$($times.test),$total" | Add-Content -LiteralPath $loopsCsv
}
Copy-Item -LiteralPath $round -Destination $data -Recurse
Write-Host "Spring PetClinic metrics: build_time=$($times.package)s test_time=$($times.test)s scenario_runtime=${total}s"
