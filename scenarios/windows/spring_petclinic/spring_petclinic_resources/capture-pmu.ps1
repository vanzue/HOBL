# Copyright (c) Microsoft. Licensed under the MIT license.
param(
    [Parameter(Mandatory)][ValidateSet('canary','lookup-canary','petclinic')][string]$Stage,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z]$')][string]$workspaceDrive,
    [switch]$Attribution,
    [ValidateSet('default','cpi')][string]$PmcProfile = 'default',
    [ValidatePattern('^$|^\d+$')][string]$PinCore = '',
    [switch]$PinExclusive,
    [ValidateSet('package','test','all')][string]$PinScope = 'package',
    [ValidateSet('default','epsilon','serial')][string]$PackageGc = 'default'
)
$ErrorActionPreference = 'Stop'
if ($Stage -ne 'petclinic' -and $Attribution) {
    throw " ERROR - Attribution is a PetClinic fork option, not a canary profile."
}
if ($Stage -ne 'petclinic' -and ($PinCore -or $PinExclusive -or $PinScope -ne 'package' -or $PackageGc -ne 'default')) {
    throw " ERROR - PinCore, PinExclusive, PinScope, and PackageGc are PetClinic options, not canary options."
}
$out = Join-Path "$(Split-Path -Qualifier $PSScriptRoot)\hobl_data" "pmu-$Stage"
New-Item -ItemType Directory -Path $out | Out-Null
$wpr = (Get-Command wpr.exe -CommandType Application | Select-Object -First 1).Source
$wprpName = if ($PmcProfile -eq 'cpi') { 'petclinic_arm64_pmc_cpi.wprp' } else { 'petclinic_arm64_pmc.wprp' }
$profile = (Get-Item -LiteralPath (Join-Path $PSScriptRoot $wprpName)).FullName
$instance = "HOBL-PetClinic-$Stage-$([guid]::NewGuid())"
function Invoke-Wpr([string[]]$Arguments, [string]$Log) {
    Add-Content -LiteralPath "$out\commands.txt" -Value ("$wpr " + ($Arguments -join ' '))
    & $wpr @Arguments *> "$out\$Log"
    if ($LASTEXITCODE) { throw " ERROR - WPR $($Arguments -join ' ') failed: $(Get-Content -Raw -LiteralPath "$out\$Log")" }
}
if ($Stage -eq 'canary') { Add-Type -Path (Join-Path $PSScriptRoot 'PmuCanary.cs') }
if ($Stage -eq 'lookup-canary') {
    $fixedCanary = Join-Path (Split-Path -Parent $out) 'lookup\lookup-canary.exe'
    if (!(Test-Path -LiteralPath $fixedCanary -PathType Leaf)) { throw " ERROR - Missing native calibration: $fixedCanary" }
}
Invoke-Wpr @('-pmcsources') 'sources.txt'
Invoke-Wpr @('-pmcsessions') 'sessions-before.txt'
if ((Get-Content -Raw -LiteralPath "$out\sessions-before.txt").Trim() -notmatch '^No PMC profile sources are being used\.$') {
    throw " ERROR - Cannot establish exclusive PMC availability; see sessions-before.txt. No session was cancelled."
}
Invoke-Wpr @('-start', "${profile}!Trace.Verbose", '-filemode', '-instancename', $instance) 'start.txt'
$start = [Diagnostics.Stopwatch]::GetTimestamp()
try {
    Invoke-Wpr @('-pmcsessions') 'sessions-during.txt'
    if ($Stage -eq 'lookup-canary') {
        & $fixedCanary "$out\blocks.csv" 13 19 $start
        if ($LASTEXITCODE) { throw " ERROR - Native lookup calibration failed (exit $LASTEXITCODE)" }
    } elseif ($Stage -eq 'canary') {
        [PmuCanary]::Run("$out\blocks.csv", 13, 19, $start)
    } else {
        $extra = @()
        if ($Attribution) { $extra += '-Attribution' }
        if ($PinCore) { $extra += @('-PinCore', $PinCore) }
        if ($PinExclusive) { $extra += '-PinExclusive' }
        if ($PinScope -ne 'package') { $extra += @('-PinScope', $PinScope) }
        if ($PackageGc -ne 'default') { $extra += @('-PackageGc', $PackageGc) }
        & (Get-Process -Id $PID).Path -NoProfile -File "$PSScriptRoot\spring_petclinic_full.ps1" `
            -workspaceDrive $workspaceDrive -Mode Run -HibernateProbe -ValidatedPmu @extra
        if ($LASTEXITCODE) { throw " ERROR - Paired PetClinic failed (exit $LASTEXITCODE)" }
    }
} finally {
    # Stop only the instance whose start above succeeded, retaining even a failed run.
    Invoke-Wpr @('-stop', "$out\$Stage.etl", '-compress', '-instancename', $instance) 'stop.txt'
}
