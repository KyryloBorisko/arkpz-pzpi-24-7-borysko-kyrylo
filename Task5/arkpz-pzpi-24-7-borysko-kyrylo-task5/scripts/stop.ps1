param([ValidatePattern('^pasture-lab5(?:-[a-z0-9]+)*$')][string]$Project = 'pasture-lab5')
$ErrorActionPreference = 'Stop'
$deploy = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../deploy'))
$previous = $env:PASTURE_SECRETS_DIR
try {
    $env:PASTURE_SECRETS_DIR = Join-Path $deploy ".local/$Project/secrets"
    & docker compose -f (Join-Path $deploy 'compose.yaml') -p $Project stop
    if ($LASTEXITCODE -ne 0) { throw 'Could not stop the Task5 project.' }
} finally { $env:PASTURE_SECRETS_DIR = $previous }
