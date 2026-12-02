param(
    [Parameter(Mandatory)][string]$Project,
    [Parameter(Mandatory)][string]$Destination
)

$ErrorActionPreference = 'Stop'
$properties = Join-Path $Project '.mvn\wrapper\maven-wrapper.properties'
$configDir = Join-Path $Destination '.mvn\wrapper'
New-Item -ItemType Directory -Force -Path $configDir | Out-Null
Copy-Item -LiteralPath $properties -Destination $configDir

$uri = 'https://raw.githubusercontent.com/yeelam-gordon/spring-petclinic/635216b5755176c6aca091a053c254f58fd36979/mvnw.cmd'
$file = Join-Path $Destination 'mvnw.cmd'
Invoke-WebRequest -Uri $uri -OutFile $file
if ((Get-FileHash -LiteralPath $file).Hash -ne '0AB15B8E0D0DC3BFEF5CAF035709E043EB8B8AF2DCC81B00AB8BCD054902E8B6') {
    Remove-Item -LiteralPath $file
    throw ' ERROR - Unexpected experiment wrapper checksum.'
}
# Match a Windows Git checkout of the verified text file.
[IO.File]::WriteAllText($file, [IO.File]::ReadAllText($file).ReplaceLineEndings("`r`n"))
