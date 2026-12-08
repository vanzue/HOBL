# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("Apply", "Restore")]
    [string]$Action,

    [ValidatePattern('^[A-Za-z]$')]
    [string]$WorkspaceDrive = "E",

    [ValidateSet("path", "all")]
    [string]$Mode = "path"
)

$ErrorActionPreference = "Stop"

$scriptDrive = Split-Path -Qualifier $PSScriptRoot
$stateDir = "$scriptDrive\hobl_data"
if (-not (Test-Path $stateDir)) {
    New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
}
$stateFile = Join-Path $stateDir "petclinic_defender_exclude_state.json"

function Get-NormalizedList {
    param([object[]]$Items)
    if (-not $Items) { return @() }
    return @($Items | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | ForEach-Object { $_.Trim() })
}

function Contains-IgnoreCase {
    param([string[]]$List, [string]$Item)
    foreach ($entry in $List) {
        if ($entry.TrimEnd('\') -ieq $Item.TrimEnd('\')) { return $true }
    }
    return $false
}

$volumeRoot = "${WorkspaceDrive}:\hobl-petclinic-volume"
$javaExe = Join-Path $volumeRoot "jdk\bin\java.exe"

if ($Action -eq "Apply") {
    $pref = Get-MpPreference
    $existingPaths = Get-NormalizedList $pref.ExclusionPath
    $existingProcs = Get-NormalizedList $pref.ExclusionProcess

    $addedPaths = @()
    $addedProcs = @()

    if (-not (Contains-IgnoreCase -List $existingPaths -Item $volumeRoot)) {
        Write-Host "defender_exclude: adding ExclusionPath '$volumeRoot'"
        Add-MpPreference -ExclusionPath $volumeRoot
        $addedPaths += $volumeRoot
    } else {
        Write-Host "defender_exclude: ExclusionPath '$volumeRoot' already present; will not remove on restore"
    }

    if ($Mode -eq "all") {
        if (-not (Contains-IgnoreCase -List $existingProcs -Item $javaExe)) {
            Write-Host "defender_exclude: adding ExclusionProcess '$javaExe'"
            Add-MpPreference -ExclusionProcess $javaExe
            $addedProcs += $javaExe
        } else {
            Write-Host "defender_exclude: ExclusionProcess '$javaExe' already present; will not remove on restore"
        }
    }

    $state = [ordered]@{
        workspace_drive = $WorkspaceDrive
        mode            = $Mode
        added_paths     = $addedPaths
        added_processes = $addedProcs
        applied_at      = (Get-Date).ToString("o")
    }
    $state | ConvertTo-Json -Depth 4 | Set-Content -Path $stateFile -Encoding UTF8

    # Verify exclusions actually took effect (e.g., not blocked by Tamper Protection / GPO)
    $after = Get-MpPreference
    $afterPaths = Get-NormalizedList $after.ExclusionPath
    $afterProcs = Get-NormalizedList $after.ExclusionProcess

    if (-not (Contains-IgnoreCase -List $afterPaths -Item $volumeRoot)) {
        Write-Host " ERROR - defender_exclude: ExclusionPath '$volumeRoot' did not take effect (check admin rights or GPO/Tamper Protection)." -ForegroundColor Red
        Exit 1
    }
    if ($Mode -eq "all" -and -not (Contains-IgnoreCase -List $afterProcs -Item $javaExe)) {
        Write-Host " ERROR - defender_exclude: ExclusionProcess '$javaExe' did not take effect (check admin rights or GPO/Tamper Protection)." -ForegroundColor Red
        Exit 1
    }

    Write-Host "defender_exclude: verified active (mode=$Mode, path=$volumeRoot)"
    Exit 0
}

if ($Action -eq "Restore") {
    if (-not (Test-Path $stateFile)) {
        Write-Host "defender_exclude: no state file at $stateFile; nothing to restore"
        Exit 0
    }

    $state = Get-Content -Path $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $addedPaths = Get-NormalizedList $state.added_paths
    $addedProcs = Get-NormalizedList $state.added_processes

    $failed = $false
    foreach ($p in $addedPaths) {
        try {
            Write-Host "defender_exclude: removing ExclusionPath '$p'"
            Remove-MpPreference -ExclusionPath $p
        } catch {
            Write-Host " ERROR - defender_exclude: failed to remove ExclusionPath '$p': $_" -ForegroundColor Red
            $failed = $true
        }
    }
    foreach ($proc in $addedProcs) {
        try {
            Write-Host "defender_exclude: removing ExclusionProcess '$proc'"
            Remove-MpPreference -ExclusionProcess $proc
        } catch {
            Write-Host " ERROR - defender_exclude: failed to remove ExclusionProcess '$proc': $_" -ForegroundColor Red
            $failed = $true
        }
    }

    if (-not $failed) {
        Remove-Item -Path $stateFile -Force -ErrorAction SilentlyContinue
        Write-Host "defender_exclude: restore completed"
        Exit 0
    }
    Exit 1
}
