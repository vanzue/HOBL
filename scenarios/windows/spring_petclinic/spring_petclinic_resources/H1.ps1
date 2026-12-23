# Copyright (c) Microsoft. Licensed under the MIT license.
param([Parameter(Mandatory)][ValidateSet('compile','qualify','score')][string]$Stage,
      [Parameter(Mandatory)][ValidatePattern('^[A-Za-z]$')][string]$workspaceDrive,
      [string]$expectedVolumeId, [string]$expectedFileSystem, [object]$foregroundMonitor, [switch]$StateReplay)
$ErrorActionPreference = 'Stop'
function log { process { Write-Host $_ } }
foreach ($k in 'JAVA_TOOL_OPTIONS','_JAVA_OPTIONS','JDK_JAVA_OPTIONS','MAVEN_OPTS','MAVEN_ARGS','MAVEN_EXT_CLASS_PATH') {
    if ([Environment]::GetEnvironmentVariable($k)) { throw "Unexpected option $k" }
}
. "$PSScriptRoot\spring_petclinic_volume.ps1"
$volumeRoot = Set-PetClinicVolume $workspaceDrive -ExpectedVolumeId $expectedVolumeId -ExpectedFileSystem $expectedFileSystem
$bin = "$volumeRoot\jdk\bin"
$repo = "$volumeRoot\m2\repository"
$agent = "$repo\org\jacoco\org.jacoco.agent\0.8.16\org.jacoco.agent-0.8.16-runtime.jar"
$data = "$(Split-Path -Qualifier $PSScriptRoot)\hobl_data"
$dir = "$data\h1"
$classes = "$dir\classes"
$cp = "$classes;$agent"
function Java([string[]]$Options,[string]$File) {
    & "$bin\java.exe" @Options *> $File
    if ($LASTEXITCODE) { throw " ERROR - Java exit $LASTEXITCODE, see $File" }
}
if ((Get-FileHash -LiteralPath $agent).Hash -ne '37ae2f374ad77e85c59c6e5b46565226c3ac3cb460ac19de0bcb844ac2f43e33') {throw 'Unexpected JaCoCo runtime'}
if ($Stage -eq 'compile') {
    New-Item -ItemType Directory -Path $dir | Out-Null
    Copy-Item -LiteralPath "$PSScriptRoot\s14.tsv","$PSScriptRoot\expected.sha" -Destination $dir
    if ($StateReplay) {Copy-Item -LiteralPath "$PSScriptRoot\prefix.tsv","$PSScriptRoot\prefix.sha" -Destination $dir}
    & "$bin\javac.exe" -encoding UTF-8 -cp $agent -d $classes "$PSScriptRoot\H1Watch.java" "$PSScriptRoot\H1Replay.java" "$PSScriptRoot\H1Prefix.java" *> "$dir\compile.log"
    if ($LASTEXITCODE) { throw ' ERROR - H1 compile failed' }
    "Premain-Class: H1Watch`nCan-Retransform-Classes: true`n" | Set-Content -LiteralPath "$dir\manifest" -Encoding ascii
    & "$bin\jar.exe" cfm "$dir\watch.jar" "$dir\manifest" -C $classes . *> "$dir\jar.log"
    if ($LASTEXITCODE) { throw ' ERROR - H1 jar failed' }
    Write-Host 'H1 COMPILED'; return
}
if (!$foregroundMonitor) {throw 'Missing H1 foreground monitor'}
Add-Type -AssemblyName System.Windows.Forms
function PowerEdge([string]$Name) {
    $state=[System.Windows.Forms.SystemInformation]::PowerStatus.PowerLineStatus
    "$([datetime]::UtcNow.ToString('o'))`t$Name`t$state" | Add-Content -LiteralPath "$dir\power.tsv" -Encoding utf8
    if ($state -ne 'Online') {throw 'H1 requires AC'}
}
$stateMode=Test-Path -LiteralPath "$dir\prefix.tsv"
$orders=if ($stateMode) {'BDPT','BDTP','DPTB','PTBD','TBPD'}else{'ABCD','ABDC','BCAD','CDBA','DACB'}
$arms=if ($stateMode) {'B','D','P','T','Dp','Tp'}else{'A','B','C','D','Dp'}
$diagnostic = if ($Stage -eq 'qualify') {'Q0'} else {'D1'}
$tracedir = (New-Item -ItemType Directory -Path "$dir\$diagnostic").FullName
$wpr = (Get-Command wpr.exe -CommandType Application | Select-Object -First 1).Source
$profile = "$PSScriptRoot\petclinic_arm64_concurrency.wprp"
$instance = "HOBL-H1-$([guid]::NewGuid())"
function Recorder([string[]]$Options,[string]$Name) {
    & $wpr @Options *> "$tracedir\$Name.txt"
    if ($LASTEXITCODE) { throw " ERROR - WPR $Name failed" }
}
function CheckSession([string]$Name) {
    Recorder @('-pmcsessions') $Name
    $text=Get-Content -Raw -LiteralPath "$tracedir\$Name.txt"
    $names=[regex]::Matches($text,'(\w+)\(\d+\)') | ForEach-Object { $_.Groups[1].Value }
    if ([regex]::Matches($text,'Logger Id').Count -ne 1 -or (($names|Sort-Object) -join ',') -ne 'CycleCount,InstructionRetired') { throw 'Nonexclusive PMC session' }
}
function Cell([string]$Round,[string]$Arm,[bool]$Tracing) {
    $cellDir=(New-Item -ItemType Directory -Path "$dir\$Round\$Arm").FullName
    $opts=@()
    if ($Tracing) {
        if ($stateMode) { $opts += '--enable-native-access=ALL-UNNAMED' }
        $opts += "-XX:StartFlightRecording=settings=$PSScriptRoot\concurrency.jfc,filename=$cellDir\replay.jfr,dumponexit=true,paired=true"
        $opts += '-Xlog:jfr+startup=off'
        $opts += "-Xlog:gc+init,gc+task,safepoint:file=$cellDir\gc.log:utc,uptimenanos,pid,tid,level,tags:filecount=0"
    }
    $opts += @('-cp',$cp,'H1Replay','run',$dir,$cellDir,$Arm,$Tracing.ToString().ToLowerInvariant())
    PowerEdge "$Round/$Arm/start"
    Java $opts "$cellDir\java.log"
    PowerEdge "$Round/$Arm/end"
    $r=Import-Csv -Delimiter "`t" -LiteralPath "$cellDir\batch.tsv"
    if ($r.arm -cne $Arm -or [long]$r.wall_ns -le 0 -or $r.runtime -ne '25.0.5.1+2-LTS' -or $r.vendor -ne 'Microsoft' -or $r.arch -ne 'aarch64') {throw 'Invalid H1 receipt'}
    if ($Tracing -and (!(Get-Item -LiteralPath "$cellDir\replay.jfr").Length -or !(Get-Item -LiteralPath "$cellDir\gc.log").Length)) {throw 'Missing H1 trace'}
    Write-Host "H1 $Round $Arm ns=$($r.wall_ns)"
    return [long]$r.wall_ns
}
$foregroundMonitor.Start()
try {
    PowerEdge 'before'
    Java @('-cp',$cp,'H1Replay','prepare',$dir,$repo,($Stage -eq 'qualify').ToString().ToLowerInvariant()) "$dir\prepare.log"
    $foregroundMonitor.EnterPhase('build')
    $null=Cell 'check' 'smoke' $false
    $total=0L
    if ($Stage -eq 'score') {
        $round=0
        foreach ($sequence in $orders) {
            $round++
            foreach ($arm in $sequence.ToCharArray()) {
                $ns=Cell "S$round" ([string]$arm) $false
                if ($round -gt 1) { $total += $ns }
            }
            if ($round -gt 1) {
                $monitors=if (!$stateMode) {'Dp'} elseif ($round%2 -eq 0) {'Dp','Tp'} else {'Tp','Dp'}
                foreach ($monitor in $monitors) { $null=Cell "S$round" $monitor $false }
            }
        }
    }
    $foregroundMonitor.EnterPhase('test')
    Recorder @('-pmcsessions') 'pmc-before'
    if ((Get-Content -LiteralPath "$tracedir\pmc-before.txt" -Raw).Trim() -ne 'No PMC profile sources are being used.') {throw 'PMC already active; not stopping it'}
    Recorder @('-pmcsources') 'pmc-sources'
    Recorder @('-start',"${profile}!PairedPmu.Verbose",'-filemode','-instancename',$instance) 'wpr-start'
    try {
        CheckSession 'pmc-start'
        foreach ($arm in $arms) { $null=Cell $diagnostic $arm $true }
        CheckSession 'pmc-end'
    } finally {
        Recorder @('-stop',"$tracedir\replay.etl",'-compress','-instancename',$instance) 'wpr-stop'
    }
    if (!(Get-Item -LiteralPath "$tracedir\replay.etl").Length) {throw 'Missing ETL'}
    PowerEdge 'after';$foregroundMonitor.Finish()
    if ($Stage -eq 'score') {
        $seconds=($total/1e9).ToString('F9',[Globalization.CultureInfo]::InvariantCulture)
        "scenario_runtime,$seconds" |Set-Content "$data\spring_petclinic_results.csv" -Encoding ascii
    }
    Write-Host "H1 COMPLETE $Stage"
} finally {
    foreach ($name in 'state.bin','prefix.bin') {
        if (Test-Path -LiteralPath "$dir\$name") {Remove-Item -LiteralPath "$dir\$name"}
    }
}
