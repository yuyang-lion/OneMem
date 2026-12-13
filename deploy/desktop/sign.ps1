param([Parameter(Mandatory=$true)][string]$Installer)
$ErrorActionPreference = 'Stop'
if (!$env:WINDOWS_PFX_BASE64 -or !$env:WINDOWS_PFX_PASSWORD) {
    throw 'Windows signing credentials required'
}
$pfx = Join-Path $env:RUNNER_TEMP ([guid]::NewGuid().ToString() + '.pfx')
try {
    [IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String($env:WINDOWS_PFX_BASE64))
    $secret = ConvertTo-SecureString $env:WINDOWS_PFX_PASSWORD -AsPlainText -Force
    $cert = Get-PfxCertificate -FilePath $pfx -Password $secret
    if (!$cert.HasPrivateKey) { throw 'No private key in signing certificate' }
    $signed = Set-AuthenticodeSignature -FilePath $Installer -Certificate $cert -HashAlgorithm SHA256 -TimestampServer 'http://timestamp.digicert.com'
    $verified = Get-AuthenticodeSignature -FilePath $Installer
    if ($signed.Status -ne 'Valid' -or $verified.Status -ne 'Valid' -or !$verified.TimeStamperCertificate -or $verified.SignerCertificate.Thumbprint -ne $cert.Thumbprint) {
        throw 'Authenticode verification or trusted timestamp missing'
    }
} finally {
    if (Test-Path $pfx) { Remove-Item -LiteralPath $pfx -Force }
}
