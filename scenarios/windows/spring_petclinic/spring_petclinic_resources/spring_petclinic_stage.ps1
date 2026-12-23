# Copyright (c) Microsoft. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

# Lab-only: stage #245's private layout from the existing, prepared #267 control.
# No new installation, system settings, firewall rules, or writes to the control.
param([Parameter(Mandatory)][ValidatePattern('^[A-Z]:$')][string]$WorkloadDrive)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$scriptDrive = Split-Path -Qualifier $PSScriptRoot
$logFile = "$scriptDrive\hobl_data\petclinic-stage.log"
function log {
    process { Write-Host $_; Add-Content -LiteralPath $logFile -Value $_ }
}
function Copy-Tree([string]$From, [string]$To) {
    if (!(Test-Path -LiteralPath $From -PathType Container)) { throw " ERROR - Missing $From" }
    robocopy.exe $From $To /E /XJ /R:1 /W:1 /NFL /NDL /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw " ERROR - Staging $To failed: $LASTEXITCODE" }
}
$commit = '1a87d2987d2cb7bd4247859db286b068cad1c40c'
$source = "$scriptDrive\spring-petclinic"
$jdk = Get-ItemPropertyValue -Path 'HKLM:\SOFTWARE\Microsoft\JDK\25.0.5.103\hotspot\MSI' -Name Path
$wrapperHome = if ($env:MAVEN_USER_HOME) { $env:MAVEN_USER_HOME } else { "$HOME\.m2" }
$dist = 'wrapper\dists\apache-maven-3.10.2'
if ((git -C $source rev-parse HEAD) -ne $commit) { throw ' ERROR - Missing pinned #267 control checkout' }
$workload = & "$PSScriptRoot\spring_petclinic_workload.ps1" -WorkloadDrive $WorkloadDrive
if (!$workload.Runtime -or $WorkloadDrive -eq $scriptDrive) { throw ' ERROR - Expected a separate Dev Drive' }
Copy-Tree $jdk $workload.Runtime
Copy-Tree "$scriptDrive\temp\m2-spring-petclinic" $workload.Repository
Copy-Tree "$wrapperHome\$dist" "$env:MAVEN_USER_HOME\$dist"
$env:JAVA_HOME = $workload.Runtime
$env:Path = "$env:JAVA_HOME\bin;$env:Path"
$version = (& "$env:JAVA_HOME\bin\java.exe" -version 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -or !$version.Contains('25.0.5.1+2-LTS')) { throw ' ERROR - Unexpected staged JDK' }
$version | log
$checkout = $workload.Checkout
if (!(Test-Path -LiteralPath $checkout)) {
    git clone --quiet --no-checkout --no-hardlinks $source $checkout
    if ($LASTEXITCODE) { throw ' ERROR - Cannot clone prepared PetClinic source' }
    git -C $checkout remote set-url origin https://github.com/spring-projects/spring-petclinic.git
    if ($LASTEXITCODE) { throw ' ERROR - Could not set PetClinic upstream' }
    git -C $checkout checkout --quiet --detach $commit
    if ($LASTEXITCODE) { throw ' ERROR - Checkout failed' }
}
if ((git -C $checkout rev-parse HEAD) -ne $commit) { throw ' ERROR - Staged revision mismatch' }
$changes = git -C $checkout status --porcelain --untracked-files=all
if ($LASTEXITCODE -or $changes) { throw ' ERROR - Refusing modified checkout' }
Set-Location -LiteralPath $checkout
"Prepared $commit at $checkout with $env:JAVA_HOME. Verifying the copied cache offline." | log
.\mvnw.cmd -o "-Dmaven.repo.local=$($workload.Repository)" clean verify *> "$scriptDrive\hobl_data\petclinic-stage-verify.log"
if ($LASTEXITCODE) { throw ' ERROR - Offline verification of the staged workload failed' }
"STAGED $WorkloadDrive" | log
exit 0
