# Copyright (c) Microsoft. Licensed under the MIT license.
param(
    [Parameter(Mandatory)][ValidateSet('canary','canary-control','canary-retry','petclinic')][string]$Stage,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z]$')][string]$workspaceDrive,
    [switch]$Attribution
)
$ErrorActionPreference = 'Stop'
if (($Stage -eq 'canary-control' -and $Attribution) -or ($Stage -eq 'canary-retry' -and !$Attribution)) {
    throw " ERROR - Canary control must use PMU only; canary retry must include stacks."
}
$out = Join-Path "$(Split-Path -Qualifier $PSScriptRoot)\hobl_data" "pmu-$Stage"
New-Item -ItemType Directory -Path $out | Out-Null
$wpr = (Get-Command wpr.exe -CommandType Application).Source
$profileName = if ($Attribution) { 'petclinic_arm64_stacks.wprp' } else { 'petclinic_arm64_pmc.wprp' }
$profile = (Get-Item -LiteralPath (Join-Path $PSScriptRoot $profileName)).FullName
$instance = "HOBL-PetClinic-$Stage-$([guid]::NewGuid())"
function Invoke-Wpr([string[]]$Arguments, [string]$Log) {
    Add-Content -LiteralPath "$out\commands.txt" -Value ("$wpr " + ($Arguments -join ' '))
    & $wpr @Arguments *> "$out\$Log"
    if ($LASTEXITCODE) { throw " ERROR - WPR $($Arguments -join ' ') failed: $(Get-Content -Raw -LiteralPath "$out\$Log")" }
}
if ($Stage -ne 'petclinic') { Add-Type -Path (Join-Path $PSScriptRoot 'PmuCanary.cs') }
Invoke-Wpr @('-pmcsources') 'sources.txt'
Invoke-Wpr @('-pmcsessions') 'sessions-before.txt'
if ((Get-Content -Raw -LiteralPath "$out\sessions-before.txt").Trim() -notmatch '^No PMC profile sources are being used\.$') {
    throw " ERROR - Cannot establish exclusive PMC availability; see sessions-before.txt. No session was cancelled."
}
Invoke-Wpr @('-start', "${profile}!Trace.Verbose", '-filemode', '-instancename', $instance) 'start.txt'
$start = [Diagnostics.Stopwatch]::GetTimestamp()
try {
    Invoke-Wpr @('-pmcsessions') 'sessions-during.txt'
    if ($Stage -ne 'petclinic') {
        [PmuCanary]::Run("$out\blocks.csv", 13, 19, $start)
    } else {
        $extra = @()
        if ($Attribution) { $extra += '-Attribution' }
        & (Get-Process -Id $PID).Path -NoProfile -File "$PSScriptRoot\spring_petclinic_full.ps1" `
            -workspaceDrive $workspaceDrive -Mode Run -HibernateProbe -ValidatedPmu @extra
        if ($LASTEXITCODE) { throw " ERROR - Paired PetClinic failed (exit $LASTEXITCODE)" }
    }
} finally {
    # Stop only the instance whose start above succeeded, retaining even a failed run.
    Invoke-Wpr @('-stop', "$out\$Stage.etl", '-compress', '-instancename', $instance) 'stop.txt'
}
