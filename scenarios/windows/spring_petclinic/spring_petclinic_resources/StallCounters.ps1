# Copyright (c) Microsoft. Licensed under the MIT license.
# Opt-in native ARM64 stall profiles. Nonpersistent definitions can outlive the logger.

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

function Initialize-StallQualification([string]$ExpectedHost, [string]$Config,
        [ValidateSet('Stall4','BackendSplit')][string]$Kind = 'Stall4') {
    $machine = Get-StallPlatform
    if ($machine.Machine -ne $ExpectedHost -or $machine.Arch -ne 'ARM64' -or
        $machine.Count -ne 20 -or $wpr -ne $machine.Inbox) {
        throw " ERROR - $Kind requires the selected native ARM64 N1X DUT and inbox WPR"
    }
    Assert-StallProcessors $machine.Cpus
    $content = [IO.File]::ReadAllText($Config).Replace("`r`n", "`n")
    $hash = [Security.Cryptography.SHA256]::Create()
    try { $digest = [BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($content))).Replace('-','') }
    finally { $hash.Dispose() }
    # Includes the ARM architecture spelling, exact event numbers, Persist=false and the CSwitch-only scope.
    if ($Kind -eq 'BackendSplit') {
        $sha = 'b368ad5dd69659f4a823dcae1bf1e05305fca0fb4f2ca32e5da66d1b05e34c76'
        $names = @('HoblBeMem8164','HoblBeCpu816A')
    } else {
        $sha = '690f9228deb4dc2b00cd97f728f36c890848b1c550bf4234ea5478cac81735e2'
        $names = @('HoblStallFe23','HoblStallBe24')
    }
    if ($digest -ne $sha) { throw " ERROR - Unexpected $Kind profile bytes" }
    [ordered]@{ host=$machine.Machine; architecture=$machine.Arch; wpr=$wpr; profile=$Kind; names=$names;
        version=(Get-Item -LiteralPath $wpr).VersionInfo.FileVersion; normalizedProfile=$digest;
        processors=@($machine.Cpus.Identifier) } | ConvertTo-Json | Set-Content -LiteralPath "$pairedDir\stall-device.json" -Encoding utf8
    Invoke-PairedWpr @('-profiles', $Config) 'stall-profiles'
    $output = Get-Content -LiteralPath "$pairedDir\stall-profiles.txt" -Raw
    if ([regex]::Matches($output, "(?m)^\s*Cpi${Kind}\s+").Count -ne 1) {
        throw " ERROR - Inbox WPR did not enumerate Cpi$Kind"
    }
    return [pscustomobject]@{ Kind=$Kind; Names=$names }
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
    # Ignore unrelated *inactive* definitions, including a previous pair on this boot.
    if (!$stallSpec -or $stallSpec.Names.Count -ne 2 -or $counterArm -notin 'Base',$stallSpec.Kind) {
        throw ' ERROR - Unverified stall qualification profile'
    }
    foreach ($key in $stallSpec.Names) {
        if ($sources.ContainsKey($key)) {
            throw " ERROR - Preexisting $($stallSpec.Kind) profile source; not reusing or changing it"
        }
    }
    foreach ($value in $sources.Values) {
        if ($value.Logger) { throw ' ERROR - Occupied PMC source in baseline' }
    }
    return $sources
}

function Confirm-StallInventory([hashtable]$Current, [string]$Boundary) {
    foreach ($key in $stallBefore.Keys) {
        if ($Current[$key].Id -ne $stallBefore[$key].Id) { throw " ERROR - PMC catalog changed: $key at $Boundary" }
    }
    $extra = @($Current.Keys | Where-Object { !$stallBefore.ContainsKey($_) })
    $allowed = @()
    if ($counterArm -eq $stallSpec.Kind) { $allowed = $stallSpec.Names }
    if (@($extra | Where-Object { $_ -cnotin $allowed }).Count -or
            ($Boundary -ne 'after' -and $extra.Count -ne $allowed.Count)) {
        throw " ERROR - Unexpected $($stallSpec.Kind) profile source set at $Boundary"
    }
    if ($Boundary -eq 'after') {
        # A nonpersistent definition may still be listed until reboot. A live logger is never allowed.
        "definitions_after_stop=$($extra -join ',')" | Set-Content -LiteralPath "$pairedDir\stall-definitions.txt"
        foreach ($value in $Current.Values) {
            if ($value.Logger) { throw ' ERROR - Occupied PMC source after named stop' }
        }
        return
    }
    foreach ($key in $allowed) { "$key($($Current[$key].Id))" }
}

function Get-StallBindings([string]$Session, [string]$Boundary) {
    if ($Boundary -eq 'start') { Invoke-PairedWpr @('-pmcsources') 'pmc-active-sources' }
    $current = Read-StallSources "$pairedDir\pmc-active-sources.txt"
    if ($Session -cnotmatch '^\s*Logger Id\s*:\s*(\d+)\s+Profile Sources\s*:\s*(?:\w+\(\d+\)\s+)+Hook Ids\s*:\s*1316\s*$') {
        throw " ERROR - Invalid $($stallSpec.Kind) logger or hook at $Boundary"
    }
    $logger = $Matches[1]
    $active = @([regex]::Matches($Session,'(\w+)\((\d+)\)') | ForEach-Object { $_.Groups[1].Value })
    foreach ($key in $current.Keys) {
        $owner = $current[$key].Logger
        if (($owner -and ($key -cnotin $active -or $owner -ne $logger)) -or
            ($stallSpec.Kind -eq 'BackendSplit' -and $key -cin $active -and !$owner)) {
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
