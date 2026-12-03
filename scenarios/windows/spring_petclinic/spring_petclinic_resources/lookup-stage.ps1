# Copyright (c) Microsoft. Licensed under the MIT license.
param([Parameter(Mandatory)][ValidateSet('Prepare','Record')][string]$Mode,
      [Parameter(Mandatory)][ValidatePattern('^[A-Za-z]$')][string]$workspaceDrive)
$ErrorActionPreference='Stop'
$volume=[IO.DriveInfo]::new("${workspaceDrive}:\")
if (!$volume.IsReady -or $volume.DriveType -ne 'Fixed' -or $volume.DriveFormat -ne 'ReFS') { throw ' ERROR - Expected the paired ReFS workspace' }
$root=Join-Path $volume.RootDirectory 'hobl-petclinic-paired'
$marker=Join-Path $root '.hobl-paired-v1'
$rev='6feeae0f13e0e258eedc99832416b42bb13779b1'
if (!(Test-Path -LiteralPath $marker -PathType Leaf) -or (Get-Content -Raw -LiteralPath $marker).Trim() -ne $rev -or
    (Get-Item -LiteralPath $root).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw " ERROR - Missing paired PetClinic workspace: $root"
}
foreach ($key in '_JAVA_OPTIONS','JDK_JAVA_OPTIONS','JAVA_TOOL_OPTIONS') {
    if ([Environment]::GetEnvironmentVariable($key)) { throw " ERROR - Unexpected $key" }
}
. (Join-Path $PSScriptRoot 'paired-jdk.ps1')
$pin=Get-Content -Raw -LiteralPath "$PSScriptRoot\paired-jdk.json" | ConvertFrom-Json
$jdk=Get-PairedJdk $root $pin ($Mode -eq 'Prepare')
$out=Join-Path "$(Split-Path -Qualifier $PSScriptRoot)\hobl_data" 'lookup'
if ($Mode -eq 'Prepare') {
    $git=Join-Path $root 'git\cmd\git.exe'
    if (!(Test-Path -LiteralPath $git -PathType Leaf) -or (& $git -C "$root\spring-petclinic" rev-parse HEAD) -ne $rev) {
        throw ' ERROR - Unexpected paired PetClinic checkout'
    }
    & "$PSScriptRoot\build-lookup.ps1" -Jdk $jdk -Repo "$root\m2\repository" -Source "$PSScriptRoot\petclinic_lookup_inputs" -OutputDirectory $out
    @("revision=$rev", "cache=$root\m2\repository", "filesystem=$($volume.DriveFormat)") | Set-Content -LiteralPath "$out\workspace.txt"
    return
}
$wpr=(Get-Command wpr.exe -CommandType Application | Select-Object -First 1).Source
$profile=(Get-Item -LiteralPath "$PSScriptRoot\petclinic_arm64_pmc.wprp").FullName
$stacks=(Get-Item -LiteralPath "$PSScriptRoot\lookup-stacks.wprp").FullName
function Wpr([string[]]$Arguments,[string]$Log) {
    & $wpr @Arguments *> $Log
    if ($LASTEXITCODE) { throw " ERROR - WPR operation failed: $Arguments; see $Log" }
}
Wpr @('-pmcsources') "$out\sources.txt"
for ($i=0;$i -le 8;$i++) {
    $dir=Join-Path $out "fork-$i"
    $opts=(Get-Item -LiteralPath "$dir\java.args").FullName
    Wpr @('-pmcsessions') "$dir\sessions-before.txt"
    if ((Get-Content -Raw -LiteralPath "$dir\sessions-before.txt").Trim() -ne 'No PMC profile sources are being used.') {
        throw ' ERROR - Another PMC session is active; not cancelling it'
    }
    $instance="HOBL-Lookup-$([guid]::NewGuid())"
    $spec=if ($i -eq 8) { "${stacks}!Trace.Verbose" } else { "${profile}!Trace.Verbose" }
    Wpr @('-start',$spec,'-filemode','-instancename',$instance) "$dir\wpr-start.txt"
    try {
        Wpr @('-pmcsessions') "$dir\sessions-during.txt"
        & "$jdk\bin\java.exe" "@$opts" *> "$dir\java.log"
        if ($LASTEXITCODE) { throw " ERROR - Lookup fork $i failed; see java.log" }
    } finally {
        Wpr @('-stop',"$dir\lookup.etl",'-compress','-instancename',$instance) "$dir\wpr-stop.txt"
    }
}
