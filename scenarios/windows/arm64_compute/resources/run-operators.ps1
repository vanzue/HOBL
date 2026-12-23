param([Parameter(Mandatory)][string]$OutputRoot, [switch]$Pilot)
$ErrorActionPreference = 'Stop'
if ($env:PROCESSOR_ARCHITECTURE -ne 'ARM64') { throw ' ERROR - Native ARM64 shell required' }
$out = (New-Item -ItemType Directory -Path (Join-Path $OutputRoot 'arm64-operators')).FullName
if ($Pilot) {
    $manifest = 'pilot.json'; $asm = 'pilot.asm'; $meter = 'pilot.c'
    $blocks = 1..2; $suites = @('pilot'); $smokeRows = 11
} else {
    $manifest = 'operators.json'; $asm = 'operators.asm'; $meter = 'meter.c'
    $blocks = 1..12; $suites = @('lookup','loads'); $smokeRows = 96
}
$pin = Get-Content -LiteralPath "$PSScriptRoot\$manifest" -Raw | ConvertFrom-Json -AsHashtable
$vswhere = (Get-Command vswhere.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (!$vswhere) { $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe' }
if (!(Test-Path -LiteralPath $vswhere -PathType Leaf)) { throw ' ERROR - Cannot locate vswhere' }
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.ARM64 -property installationPath
if (!$vs) { throw ' ERROR - Missing MSVC ARM64 toolchain' }
$dev = Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
$wpr = (Get-Command wpr.exe -CommandType Application | Select-Object -First 1).Source
$profile = (Get-Item -LiteralPath "$PSScriptRoot\petclinic_arm64_pmc.wprp").FullName
$inputs = @($dev, "$PSScriptRoot\$asm", "$PSScriptRoot\$meter")
if (!$Pilot) { $inputs += @("$PSScriptRoot\fixture.h", "$PSScriptRoot\reference.inc") }
foreach ($file in $inputs) {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw " ERROR - Missing input: $file" }
}
Write-Host "ARM64 tools: $dev; recorder: $wpr; profile: $profile"

function Invoke-Wpr([string[]]$Arguments, [string]$Log) {
    & $wpr @Arguments *> $Log
    if ($LASTEXITCODE) { throw " ERROR - WPR $Arguments failed; see $Log" }
}

function Get-Topology {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class OperatorSystem {
    [DllImport("kernel32.dll")]
    public static extern bool GetSystemCpuSetInformation([Out] byte[] data, uint size, out uint length, IntPtr process, uint flags);
    [DllImport("powrprof.dll")]
    public static extern uint PowerGetEffectiveOverlayScheme(out Guid mode);
}
'@
    [uint32]$length = 0
    [void][OperatorSystem]::GetSystemCpuSetInformation($null, 0, [ref]$length, [IntPtr]::Zero, 0)
    $data = [byte[]]::new($length)
    if (!$length -or ![OperatorSystem]::GetSystemCpuSetInformation($data, $length, [ref]$length, [IntPtr]::Zero, 0)) {
        throw ' ERROR - Cannot read CPU sets'
    }
    for ($offset = 0; $offset -lt $length; $offset += $size) {
        $size = [BitConverter]::ToUInt32($data, $offset)
        if ($size -lt 21 -or $offset + $size -gt $length) { throw ' ERROR - Invalid CPU set record' }
        if ([BitConverter]::ToUInt32($data, $offset + 4) -ne 0) { continue }
        $group = [BitConverter]::ToUInt16($data, $offset + 12)
        [pscustomobject]@{
            cpu = 64 * $group + $data[$offset + 14]
            group = $group
            core = $data[$offset + 15]
            llc = $data[$offset + 16]
            efficiency = $data[$offset + 18]
            scheduling = $data[$offset + 20]
        }
    }
}

function Get-Overlay {
    $mode = [Guid]::Empty
    $rc = [OperatorSystem]::PowerGetEffectiveOverlayScheme([ref]$mode)
    if ($rc) { return "unknown ($rc)" }
    return $mode.ToString()
}

$work = (New-Item -ItemType Directory -Path (Join-Path $env:TEMP "arm64-operators-$([guid]::NewGuid())")).FullName
$oldPath = $env:Path
Push-Location -LiteralPath $work
try {
    $env:Path = "$(Split-Path -Parent $vswhere);$oldPath"
    if (!$Pilot) {
        $lookup = (Get-Content -LiteralPath "$PSScriptRoot\reference.inc") -replace ':$', ''
        $lookup + '        END' | Set-Content -LiteralPath 'lookup.inc' -Encoding ascii
    }
    & $env:ComSpec /d /c "call `"$dev`" -arch=arm64 >nul && where.exe armasm64 && where.exe cl && armasm64 -nologo `"$PSScriptRoot\$asm`" kernels.obj && cl /std:c11 /O2 /MT `"$PSScriptRoot\$meter`" kernels.obj bcrypt.lib /link /INCREMENTAL:NO /OUT:operators.exe" *> "$out\build.log"
    if ($LASTEXITCODE) { throw " ERROR - ARM64 operator build failed; see $out\build.log" }
    & .\operators.exe smoke 0 "$out\smoke.csv"
    if ($LASTEXITCODE) { throw ' ERROR - Operator self-check failed' }
    $smoke = @(Import-Csv -LiteralPath "$out\smoke.csv")
    if ($smoke.Count -ne $smokeRows -or @($smoke.kernel | Sort-Object -Unique).Count -ne $pin.kernels.Count) {
        throw ' ERROR - Incomplete operator self-check'
    }
    foreach ($row in $smoke) {
        $kernel = $pin.kernels[$row.kernel]
        if ($row.code_sha256 -cne $kernel.sha256 -or [int]$row.code_bytes -ne $kernel.bytes) {
            throw " ERROR - Loaded code differs from frozen $($row.kernel)"
        }
    }
    $topo = @(Get-Topology)
    $topo | Export-Csv -LiteralPath "$out\topology.csv" -NoTypeInformation
    if ($Pilot -and ($topo.Count -ne 20 -or @($topo | Where-Object { $_.cpu -eq 19 -and $_.efficiency -eq 1 }).Count -ne 1)) {
        throw ' ERROR - CPU19 is not the expected target'
    }
    $machine = @{
        os = 'Windows'; system = [Environment]::OSVersion.VersionString; host = $env:COMPUTERNAME
        cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name
        compiler = $dev; overlay_before = Get-Overlay
        binary_sha256 = (Get-FileHash -LiteralPath .\operators.exe).Hash.ToLowerInvariant()
    }
    $machine | ConvertTo-Json | Set-Content -LiteralPath "$out\machine.json" -Encoding utf8
    Invoke-Wpr @('-pmcsources') "$out\sources.txt"
    $runtime = 0.0
    foreach ($block in $blocks) {
        foreach ($suite in $suites) {
            $label = '{0}-{1:d2}' -f $suite, $block
            $dir = (New-Item -ItemType Directory -Path (Join-Path $out $label)).FullName
            $instance = "HOBL-Operators-$([guid]::NewGuid())"
            Invoke-Wpr @('-pmcsessions') "$dir\sessions-before.txt"
            if ((Get-Content -Raw -LiteralPath "$dir\sessions-before.txt").Trim() -ne 'No PMC profile sources are being used.') {
                throw ' ERROR - PMC session already active; not cancelling it'
            }
            Write-Host "Recording $label"
            Invoke-Wpr @('-start', "${profile}!Trace.Verbose", '-filemode', '-instancename', $instance) "$dir\start.txt"
            try {
                Invoke-Wpr @('-pmcsessions') "$dir\sessions-during.txt"
                & .\operators.exe $suite $block "$dir\windows.csv"
                if ($LASTEXITCODE) { throw " ERROR - Operator block $label failed" }
            } finally {
                Invoke-Wpr @('-stop', "$dir\operators.etl", '-compress', '-instancename', $instance) "$dir\stop.txt"
            }
            foreach ($row in (Import-Csv -LiteralPath "$dir\windows.csv")) {
                if ($Pilot -and $row.phase -ne 'empty') {
                    $runtime += ([long]$row.body_end - [long]$row.body_start) * [double]$row.ns_num / [double]$row.ns_den / 1e9
                } elseif ($row.phase -eq 'measure') {
                    $runtime += ([long]$row.end_tick - [long]$row.start_tick) * [double]$row.ns_num / [double]$row.ns_den / 1e9
                }
            }
        }
    }
    $machine.overlay_after = Get-Overlay
    $machine | ConvertTo-Json | Set-Content -LiteralPath "$out\machine.json" -Encoding utf8
    $seconds = $runtime.ToString('F9', [Globalization.CultureInfo]::InvariantCulture)
    Write-Host "=== ARM64 Operators Metrics Summary: scenario_runtime = $seconds s (measure windows) ==="
    "scenario_runtime,$seconds" | Set-Content -LiteralPath "$OutputRoot\arm64_compute_results.csv" -Encoding ascii
} finally {
    Pop-Location
    $env:Path = $oldPath
    foreach ($file in 'lookup.inc', 'kernels.obj', 'meter.obj', 'pilot.obj', 'operators.exe') {
        $path = Join-Path $work $file
        if (Test-Path -LiteralPath $path -PathType Leaf) { Remove-Item -LiteralPath $path }
    }
    if (!(Get-ChildItem -LiteralPath $work -Force)) { Remove-Item -LiteralPath $work }
}
