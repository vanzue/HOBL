# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

param(
    [Parameter(Mandatory)][ValidateRange(1, 2147483647)][int]$loop,
    [Parameter(Mandatory)][string]$startTime,
    [string]$workspaceDrive,
    [string]$expectedVolumeId,
    [string]$expectedFileSystem,
    [ValidateSet(0, 1)][int]$pairedAC = 0,
    [ValidateSet(0, 1)][int]$concurrencyTrace = 0,
    [ValidateSet(0, 1)][int]$pairedPmu = 0,
    [ValidateSet(0, 1)][int]$j4Q0 = 0,
    [ValidateSet(0, 1)][int]$j4Order = 0,
    [ValidateSet(0, 1)][int]$mavenAbcQ0 = 0,
    [ValidateSet(0, 1)][int]$mavenAbcScore = 0,
    [ValidatePattern('^$|^0[xX][0-9a-fA-F]{1,16}$')][string]$affinityMask = "",
    [ValidatePattern('^$|^\d{1,2}:0[xX][0-9a-fA-F]{1,16}$')][string]$threadPin = "",
    [ValidateSet('anchor','qualify','score')][string]$h1,
    [ValidateSet('Base','BranchFetch','DataRefill','Stall4','BackendSplit')][string]$counterArm,
    [ValidateSet('A','B')][string]$orderArm,
    [ValidatePattern('^[a-zA-Z0-9][a-zA-Z0-9-]{0,14}$')][string]$orderHost,
    [ValidateSet('Stall4','BackendSplit')][string]$stallProfile = 'Stall4',
    [ValidatePattern('^[a-zA-Z0-9][a-zA-Z0-9-]{0,14}$')][string]$stallHost,
    [guid]$runId
)

$ErrorActionPreference = 'Stop'
if (($mavenAbcQ0 -or $mavenAbcScore) -and (!$pairedAC -or $loop -gt 19 -or ($mavenAbcQ0 -and ($loop -gt 3 -or $mavenAbcScore)) -or
        $j4Q0 -or $j4Order -or $concurrencyTrace -or $pairedPmu -or $h1 -or $threadPin -or $affinityMask -or
        $counterArm -or $orderArm -or $stallHost -or $workspaceDrive -ne 'D' -or $expectedFileSystem -ne 'ReFS')) {
    throw ' ERROR - Expected standalone Maven ABC sequence on prepared D: ReFS'
}
if (($j4Q0 -or $j4Order) -and (!$pairedAC -or ($j4Q0 -and ($j4Order -or $loop -gt 2)) -or
        $loop -gt 5 -or $concurrencyTrace -or $pairedPmu -or $h1 -or
        $threadPin -or $affinityMask -or $counterArm -or $orderArm -or $stallHost -or
        $workspaceDrive -ne 'D' -or $expectedFileSystem -ne 'ReFS')) {
    throw ' ERROR - Expected standalone J4 qualification on prepared ReFS with JFR only'
}
if ($counterArm -and ($h1 -or !$pairedAC -or !$concurrencyTrace -or !$pairedPmu -or $threadPin -or $affinityMask)) {
    throw ' ERROR - Counter qualification requires a standalone paired diagnostic'
}
if (($counterArm -in 'Stall4','BackendSplit' -and !$stallHost) -or
    ($stallHost -and $counterArm -notin 'Base',$stallProfile) -or
    ($PSBoundParameters.ContainsKey('stallProfile') -and !$stallHost)) {
    throw ' ERROR - Stall counter qualification requires a matching profile and designated DUT'
}
if (($orderArm -or $orderHost) -and (!$orderArm -or [Environment]::MachineName -ne $orderHost -or
        $counterArm -ne 'Base' -or $stallHost -or $loop -gt 4 -or $orderArm -cne 'ABBA'.Substring($loop - 1, 1))) {
    throw ' ERROR - Unexpected order crossover device or round'
}
$scriptDrive = Split-Path -Qualifier $PSScriptRoot
$data = "$scriptDrive\hobl_data"
if (!(Test-Path -LiteralPath $data -PathType Container)) { throw " ERROR - Missing $data" }
$receipt = Join-Path $data "foreground-$loop.json"
$output = Join-Path $data "foreground-$loop.log"

if (!$PSBoundParameters.ContainsKey('runId')) {
    $created = $false
    $mutex = [Threading.Mutex]::new($true, 'Local\HoblForegroundRunner', [ref]$created)
    try {
        if (!$created) { throw ' ERROR - Another foreground runner is active in this session' }
        $console = Join-Path ([Environment]::SystemDirectory) 'conhost.exe'
        $shell = Join-Path $PSHOME 'pwsh.exe'
        foreach ($file in $console, $shell) {
            if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw " ERROR - Missing $file" }
        }
        $runId = [guid]::NewGuid()
        $launch = [Diagnostics.ProcessStartInfo]::new($console)
        # Do not inherit the RPC host's redirected console handles.
        $launch.UseShellExecute = $true
        $launch.WindowStyle = 'Normal'
        foreach ($arg in $shell, '-NoProfile', '-File', $PSCommandPath, '-runId', "$runId") {
            $launch.ArgumentList.Add($arg)
        }
        foreach ($entry in $PSBoundParameters.GetEnumerator()) {
            $launch.ArgumentList.Add("-$($entry.Key)")
            $launch.ArgumentList.Add("$($entry.Value)")
        }
        Write-Host "Foreground loop=$loop console=$console shell=$shell"
        $process = [Diagnostics.Process]::Start($launch)
        try { $process.WaitForExit() } finally { $process.Dispose() }

        # conhost's exit code is not a receipt from the workload.
        if (!(Test-Path -LiteralPath $receipt)) { throw " ERROR - Missing foreground receipt for loop $loop" }
        $result = Get-Content -LiteralPath $receipt -Raw | ConvertFrom-Json
        if ($result.run_id -ne "$runId") { throw " ERROR - Stale foreground receipt for loop $loop" }
        if (Test-Path -LiteralPath $output) { Get-Content -LiteralPath $output | ForEach-Object { Write-Host $_ } }
        Write-Host "Foreground evidence: $($result | ConvertTo-Json -Compress)"
        if ($result.valid -ne $true) { throw " ERROR - Invalid foreground loop ${loop}: $($result.error)" }
        Write-Host "FOREGROUND VALID loop=$loop"
    } finally {
        if ($created) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
    exit 0
}

$result = [ordered]@{ run_id = "$runId"; loop = $loop; valid = $false; error = $null }
$monitor = $null
try {
    Set-Content -LiteralPath $output -Value "Foreground loop=$loop run=$runId"
    Add-Type -Path "$PSScriptRoot\PetClinicForeground.cs" -ReferencedAssemblies @(
        'System.Windows.Forms', 'System.Windows.Forms.Primitives', 'System.ComponentModel.Primitives',
        'Microsoft.Win32.Primitives', 'System.Diagnostics.Process', 'System.Threading',
        'System.Threading.Thread', 'System.Collections'
    )
    $monitor = [PetClinicForeground]::new()
    $null = $PSBoundParameters.Remove('loop')
    $null = $PSBoundParameters.Remove('runId')
    $null = $PSBoundParameters.Remove('concurrencyTrace')
    $null = $PSBoundParameters.Remove('pairedAC')
    if ($pairedAC) {
        $PSBoundParameters['pairedRound'] = $loop
    }
    if ($concurrencyTrace) {
        $PSBoundParameters['traceRun'] = "$loop-$runId"
    }
    $null = $PSBoundParameters.Remove('h1')
    if ($h1 -in 'qualify','score') {
        foreach ($paramName in 'startTime','pairedRound','traceRun','pairedPmu','threadPin','affinityMask') {
            $null=$PSBoundParameters.Remove($paramName)
        }
        $PSBoundParameters['Stage']=$h1
        $workload=Get-Command -Name "$PSScriptRoot\H1.ps1" -CommandType ExternalScript
    } else {
        if ($h1 -eq 'anchor') { $PSBoundParameters['h1Anchor']=$true }
        $workload = Get-Command -Name "$PSScriptRoot\spring_petclinic_run.ps1" -CommandType ExternalScript
    }
    if (!$workload.Parameters.ContainsKey('foregroundMonitor')) { throw ' ERROR - Stale PetClinic run script' }
    & $workload @PSBoundParameters -foregroundMonitor $monitor *>> $output
    if ($LASTEXITCODE -ne 0) { throw " ERROR - PetClinic exited with code $LASTEXITCODE" }
    if (!$monitor.Completed -or ($monitor.HeldPhases -join ',') -ne 'clean,build,test') {
        throw ' ERROR - Missing foreground validation for clean, build or test'
    }
    $result.valid = $true
} catch {
    $result.error = $_.Exception.Message
} finally {
    if ($monitor) {
        $monitor.Stop()
        $result.monitor = $monitor
    }
    $result | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $receipt -Encoding utf8
}
if (!$result.valid) { exit 1 }
