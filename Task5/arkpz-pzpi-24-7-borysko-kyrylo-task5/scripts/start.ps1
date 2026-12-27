param(
    [ValidatePattern('^pasture-lab5(?:-[a-z0-9]+)*$')][string]$Project = 'pasture-lab5',
    [ValidateRange(1024,65535)][int]$HttpPort = 8085,
    [ValidateRange(1024,65535)][int]$HttpsPort = 8445,
    [switch]$Demo
)
$ErrorActionPreference = 'Stop'
if ($HttpPort -eq $HttpsPort) { throw 'Use different HTTP and HTTPS ports.' }
$deploy = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../deploy'))
$projectDirectory = Join-Path $deploy ".local/$Project"
$state = Join-Path $projectDirectory 'secrets'
if (!(Test-Path -LiteralPath $state)) {
    New-Item -ItemType Directory -Path $state -Force | Out-Null
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
& icacls.exe $state /inheritance:r /grant:r "${identity}:(OI)(CI)F" | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not protect the private secrets directory.' }
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
try {
    foreach ($name in 'db_admin','db_password','api_key','demo_operator','demo_admin','demo_worker') {
        $path = Join-Path $state $name
        if (!(Test-Path -LiteralPath $path)) {
            $bytes = New-Object byte[] 32
            $rng.GetBytes($bytes)
            $text = [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
            $stream = [IO.File]::Open($path, [IO.FileMode]::CreateNew)
            try {
                $encoded = [Text.Encoding]::ASCII.GetBytes($text)
                $stream.Write($encoded, 0, $encoded.Length)
            } finally { $stream.Dispose() }
        }
        & icacls.exe $path /inheritance:r /grant:r "${identity}:F" | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Could not protect a secrets file.' }
    }
} finally { $rng.Dispose() }

$old = @($env:PASTURE_SECRETS_DIR, $env:PASTURE_HTTP_PORT, $env:PASTURE_HTTPS_PORT)
try {
    $env:PASTURE_SECRETS_DIR = $state
    $env:PASTURE_HTTP_PORT = [string]$HttpPort
    $env:PASTURE_HTTPS_PORT = [string]$HttpsPort
    $argsList = @('compose','-f',(Join-Path $deploy 'compose.yaml'),'-p',$Project)
    & docker @argsList up -d --build --wait --wait-timeout 150
    if ($LASTEXITCODE -ne 0) { throw 'Task5 deployment failed. Check Docker Compose status.' }
    if ($Demo) {
        & docker @argsList run --rm --no-deps demo
        if ($LASTEXITCODE -ne 0) { throw 'Demo data preparation failed.' }
    }
    $ca = & docker @argsList exec -T gateway cat /srv/tls/ca.pem
    if ($LASTEXITCODE -ne 0) { throw 'Could not export the public local CA.' }
    [IO.File]::WriteAllLines((Join-Path $projectDirectory 'local-ca.pem'),[string[]]$ca,[Text.Encoding]::ASCII)
    Write-Output "Web: http://127.0.0.1:$HttpPort ; HTTPS: https://127.0.0.1:$HttpsPort"
    Write-Output "Android debug: http://10.0.2.2:$HttpPort"
} finally {
    $env:PASTURE_SECRETS_DIR, $env:PASTURE_HTTP_PORT, $env:PASTURE_HTTPS_PORT = $old
}
