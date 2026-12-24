# Copyright (c) Microsoft. Licensed under the MIT license.
# Called only by the opt-in Stall4 qualification. No persistent source or driver changes.

function Assert-StallProcessors([object[]]$Processors) {
    if ($Processors.Count -ne 20) { throw ' ERROR - Expected 20 N1X processors' }
    for ($i=0; $i -lt 20; $i++) {
        $part = if ($i % 10 -lt 5) { 'D87' } else { 'D85' }
        if ($Processors[$i].ProcessorNameString -notmatch '\bN1X\b' -or
            $Processors[$i].Identifier -notmatch "\bModel\s+$part\b") {
            throw " ERROR - Unexpected Stall4 processor model for CPU $i"
        }
    }
}

function Get-StallPlatform {
    # Use numbered keys, not the enumeration order of CentralProcessor records.
    $cpus = @(foreach ($i in 0..19) {
        Get-ItemProperty -LiteralPath "HKLM:\HARDWARE\DESCRIPTION\System\CentralProcessor\$i" -Name Identifier,ProcessorNameString -ErrorAction Stop
    })
    [pscustomobject]@{ Machine=[Environment]::MachineName; Arch=$env:PROCESSOR_ARCHITECTURE;
        Count=[Environment]::ProcessorCount; Inbox=Join-Path ([Environment]::SystemDirectory) 'wpr.exe'; Cpus=$cpus }
}

function Initialize-StallQualification([string]$ExpectedHost, [string]$Config) {
    $machine = Get-StallPlatform
    if ($machine.Machine -ne $ExpectedHost -or $machine.Arch -ne 'ARM64' -or
        $machine.Count -ne 20 -or $wpr -ne $machine.Inbox) {
        throw ' ERROR - Stall4 requires the selected native ARM64 N1X DUT and inbox WPR'
    }
    Assert-StallProcessors $machine.Cpus
    $content = [IO.File]::ReadAllText($Config).Replace("`r`n", "`n")
    $hash = [Security.Cryptography.SHA256]::Create()
    try { $digest = [BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($content))).Replace('-','') }
    finally { $hash.Dispose() }
    # Includes the ARM architecture spelling, exact event numbers, Persist=false and the CSwitch-only scope.
    if ($digest -ne '690f9228deb4dc2b00cd97f728f36c890848b1c550bf4234ea5478cac81735e2') {
        throw ' ERROR - Unexpected Stall4 profile bytes'
    }
    [ordered]@{ host=$machine.Machine; architecture=$machine.Arch; wpr=$wpr;
        version=(Get-Item -LiteralPath $wpr).VersionInfo.FileVersion; normalizedProfile=$digest;
        processors=@($machine.Cpus.Identifier) } | ConvertTo-Json | Set-Content -LiteralPath "$pairedDir\stall-device.json" -Encoding utf8
    Invoke-PairedWpr @('-profiles', $Config) 'stall-profiles'
    $output = Get-Content -LiteralPath "$pairedDir\stall-profiles.txt" -Raw
    if ([regex]::Matches($output, '(?m)^\s*CpiStall4\s+').Count -ne 1) {
        throw ' ERROR - Inbox WPR did not enumerate CpiStall4'
    }
}

function Read-StallSources([string]$File) {
    $sources = @{}
    $ids = @{}
    foreach ($line in Get-Content -LiteralPath $File) {
        if ($line -notmatch '^\s*\d') { continue }
        if ($line -cnotmatch '^\s*(\d+)\s+(\S+)\s+\d+\s+\d+\s+\d+(?:\s+(\d+))?\s*$') {
            throw " ERROR - Unrecognized PMC source in $File"
        }
        $id = [uint32]$Matches[1]
        $source = $Matches[2]
        if ($ids.ContainsKey($id) -or $sources.ContainsKey($source)) { throw ' ERROR - Duplicate PMC name or ID' }
        $ids[$id] = $source
        $sources[$source] = [pscustomobject]@{ Id=$id; Logger=[string]$Matches[3] }
    }
    if ($sources['InstructionRetired'].Id -ne 33 -or $sources['CycleCount'].Id -ne 42 -or
        $sources['ExceptionReturn'].Id -ne 35 -or $sources['WriteContextID'].Id -ne 36) {
        throw ' ERROR - Unexpected N1X PMC inventory'
    }
    return $sources
}

function Get-StallBaseline {
    $sources = Read-StallSources "$pairedDir\pmc-sources.txt"
    if ($sources.ContainsKey('HoblStallFe23') -or $sources.ContainsKey('HoblStallBe24')) {
        throw ' ERROR - Preexisting Stall4 profile source; not reusing or changing it'
    }
    return $sources
}

function Confirm-StallInventory([hashtable]$Current, [string]$Boundary) {
    foreach ($key in $stallBefore.Keys) {
        if ($Current[$key].Id -ne $stallBefore[$key].Id) { throw " ERROR - PMC catalog changed: $key at $Boundary" }
    }
    $extra = @($Current.Keys | Where-Object { !$stallBefore.ContainsKey($_) })
    $allowed = @()
    if ($counterArm -eq 'Stall4') { $allowed = @('HoblStallFe23','HoblStallBe24') }
    if (@($extra | Where-Object { $_ -cnotin $allowed }).Count -or
            ($Boundary -ne 'after' -and $extra.Count -ne $allowed.Count)) {
        throw " ERROR - Unexpected Stall4 profile source set at $Boundary"
    }
    if ($Boundary -eq 'after') {
        # A nonpersistent definition may still be listed until reboot. A live logger is never allowed.
        "definitions_after_stop=$($extra -join ',')" | Set-Content -LiteralPath "$pairedDir\stall-definitions.txt"
        return
    }
    foreach ($key in $allowed) { "$key($($Current[$key].Id))" }
}

function Get-StallBindings([string]$Session, [string]$Boundary) {
    if ($Boundary -eq 'start') { Invoke-PairedWpr @('-pmcsources') 'pmc-active-sources' }
    $current = Read-StallSources "$pairedDir\pmc-active-sources.txt"
    if ($Session -cnotmatch '^\s*Logger Id\s*:\s*(\d+)\s+Profile Sources\s*:\s*(?:\w+\(\d+\)\s+)+Hook Ids\s*:\s*1316\s*$') {
        throw " ERROR - Invalid Stall4 logger or hook at $Boundary"
    }
    $logger = $Matches[1]
    $active = @([regex]::Matches($Session,'(\w+)\((\d+)\)') | ForEach-Object { $_.Groups[1].Value })
    foreach ($key in $current.Keys) {
        $owner = $current[$key].Logger
        if ($owner -and ($key -cnotin $active -or $owner -ne $logger)) {
            throw " ERROR - Mismatched PMC source owner: $key"
        }
    }
    # Return active, OS-assigned profile IDs. 35/36 are already unrelated built-in IDs.
    Confirm-StallInventory $current $Boundary
}

function Save-StallExit {
    try { Invoke-PairedWpr @('-pmcsessions') 'pmc-after' }
    finally { Invoke-PairedWpr @('-pmcsources') 'pmc-after-sources' }
    Confirm-StallInventory (Read-StallSources "$pairedDir\pmc-after-sources.txt") 'after'
    if ((Get-Content -Raw -LiteralPath "$pairedDir\pmc-after.txt").Trim() -ne 'No PMC profile sources are being used.') {
        throw ' ERROR - PMC session after named stop; not stopping any other session'
    }
}
