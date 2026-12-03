# Copyright (c) Microsoft. Licensed under the MIT license.
param(
    [string]$logFile = '',
    [ValidatePattern('^[A-Za-z]?$')][string]$workspaceDrive = '',
    [ValidateSet('ReFS','NTFS')][string]$expectedFilesystem = 'ReFS',
    [ValidateSet('powershell','pwsh')][string]$wrapperShell = 'pwsh',
    [string]$workspaceRoot = ''
)

. "$PSScriptRoot\PetClinic-Environment.ps1"
$scriptDrive = Split-Path -Qualifier $PSScriptRoot
$data = if ($logFile) { Split-Path -Parent ([IO.Path]::GetFullPath($logFile)) } else { "$scriptDrive\hobl_data" }
if (!(Test-Path -LiteralPath $data)) { throw " ERROR - Required directory not found: $data" }
if (!$logFile) { $logFile = "$data\spring_petclinic_prep.log" }
$logFile = [IO.Path]::GetFullPath($logFile)

Start-Transcript -Path $logFile -Force
try {
    $context = Set-PetClinicEnvironment -WorkspaceDrive $workspaceDrive -ExpectedFilesystem $expectedFilesystem -WrapperShell $wrapperShell -Root $workspaceRoot -Prepare
    & $context.Wrapper "-Dmaven.repo.local=$($context.Repo)" -DskipTests dependency:go-offline *> "$data\spring_petclinic_maven_warm.log"
    Assert-PetClinicExit 'Warming Maven dependencies'
    & $context.Wrapper "-Dmaven.repo.local=$($context.Repo)" clean verify *> "$data\spring_petclinic_maven_verify.log"
    Assert-PetClinicExit 'Verifying prep'
    Write-Host '-- spring_petclinic prep completed'
} finally {
    Stop-Transcript
}
