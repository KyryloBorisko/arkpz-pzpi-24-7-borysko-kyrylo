# Демонстрація тільки на двох нових тимчасових БД власного --rm контейнера.
$ErrorActionPreference = 'Stop'
$opsContainer = 'codex-ops-demo-' + [Guid]::NewGuid().ToString('N').Substring(0,8)
$opsTempRoot = Join-Path ([IO.Path]::GetTempPath()) ('pasture-ops-demo-' + [Guid]::NewGuid().ToString('N'))
$opsVariables = @('POSTGRES_PASSWORD','PGPASSWORD','DATABASE_URL','MIGRATION_DATABASE_URL','API_SECRET_KEY','PHOTO_STORAGE_ROOT','OPS_ROOT','OPS_PG_CONTAINER','RESTORE_DATABASE_URL','RESTORE_PHOTO_ROOT','ALLOW_OPS_DEMO','LLM_PROVIDER','LLM_ALLOW_EXTERNAL','PYTHONUTF8')
$opsSaved = @{}
foreach ($key in $opsVariables) { $opsSaved[$key] = [Environment]::GetEnvironmentVariable($key,'Process') }
$opsCreated = $false
try {
    $env:POSTGRES_PASSWORD = [Guid]::NewGuid().ToString('N') + [Guid]::NewGuid().ToString('N')
    $env:PGPASSWORD = $env:POSTGRES_PASSWORD
    $env:API_SECRET_KEY = [Guid]::NewGuid().ToString('N') + [Guid]::NewGuid().ToString('N')
    $env:PYTHONUTF8 = '1'
    $containerId = docker run --rm --detach --name $opsContainer --publish '127.0.0.1::5432' --env POSTGRES_PASSWORD --env POSTGRES_DB=pasture_lab3_test postgres:16
    if ($LASTEXITCODE -ne 0) { throw 'Не вдалося створити окремий PostgreSQL.' }
    $opsCreated = $true
    $mapping = docker port $opsContainer 5432/tcp
    $opsPort = ($mapping.Trim() -split ':')[-1]
    $opsReady = $false
    for ($i=0; $i -lt 40; $i++) {
        docker exec $opsContainer pg_isready -h 127.0.0.1 -U postgres -d pasture_lab3_test *> $null
        if ($LASTEXITCODE -eq 0) { $opsReady=$true; break }
        Start-Sleep -Milliseconds 500
    }
    if (-not $opsReady) { throw 'Тестовий PostgreSQL не готовий.' }
    docker exec $opsContainer psql -U postgres -d pasture_lab3_test -v ON_ERROR_STOP=1 -c 'CREATE DATABASE pasture_lab3_restore_test;'
    if ($LASTEXITCODE -ne 0) { throw 'Не вдалося створити порожню restore БД.' }
    $env:DATABASE_URL = "postgresql+psycopg://postgres@127.0.0.1:${opsPort}/pasture_lab3_test"
    $env:MIGRATION_DATABASE_URL = $env:DATABASE_URL
    $env:RESTORE_DATABASE_URL = "postgresql+psycopg://postgres@127.0.0.1:${opsPort}/pasture_lab3_restore_test"
    $env:PHOTO_STORAGE_ROOT = Join-Path $opsTempRoot 'photos'
    $env:OPS_ROOT = Join-Path $opsTempRoot 'operations'
    $env:RESTORE_PHOTO_ROOT = Join-Path $opsTempRoot 'restored-photos'
    $env:OPS_PG_CONTAINER = $opsContainer
    $env:ALLOW_OPS_DEMO = '1'
    $env:LLM_PROVIDER = 'disabled'
    $env:LLM_ALLOW_EXTERNAL = '0'
    .venv/Scripts/python.exe -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw 'Не вдалося мігрувати тимчасову БД.' }
    .venv/Scripts/python.exe -m pasture_lab3.operations.demo
    if ($LASTEXITCODE -ne 0) { throw 'Експлуатаційна демонстрація не пройшла.' }
    Write-Output "Приватні тестові артефакти залишено для перевірки: $opsTempRoot"
} finally {
    if ($opsCreated) { docker stop $opsContainer | Out-Null }
    foreach ($key in $opsVariables) { [Environment]::SetEnvironmentVariable($key,$opsSaved[$key],'Process') }
}
