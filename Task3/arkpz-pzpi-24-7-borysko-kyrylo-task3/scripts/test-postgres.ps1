# Запускати з каталогу Task3. Власний --rm контейнер; жодного DROP на робочому сервері.
$ErrorActionPreference = 'Stop'
$lab3Container = 'codex-lab3-test-' + [Guid]::NewGuid().ToString('N').Substring(0, 8)
$savedEnvironment = @{}
$variables = @('POSTGRES_PASSWORD','PGPASSWORD','TEST_DATABASE_URL','DATABASE_URL','MIGRATION_DATABASE_URL','ALLOW_LAB3_TEST_DATABASE','PYTHONUTF8','OPS_PG_CONTAINER')
foreach ($key in $variables) { $savedEnvironment[$key] = [Environment]::GetEnvironmentVariable($key, 'Process') }
$created = $false
try {
    New-Item -ItemType Directory -Force .local-checks | Out-Null
    $env:POSTGRES_PASSWORD = [Guid]::NewGuid().ToString('N') + [Guid]::NewGuid().ToString('N')
    $env:PGPASSWORD = $env:POSTGRES_PASSWORD
    $env:PYTHONUTF8 = '1'
    $containerId = docker run --rm --detach --name $lab3Container --publish '127.0.0.1::5432' --env POSTGRES_PASSWORD --env POSTGRES_DB=pasture_lab3_test postgres:16
    if ($LASTEXITCODE -ne 0) { throw 'Не вдалося створити окремий тестовий PostgreSQL.' }
    $created = $true
    $env:OPS_PG_CONTAINER = $lab3Container
    $mapping = docker port $lab3Container 5432/tcp
    $lab3Port = ($mapping.Trim() -split ':')[-1]
    $env:TEST_DATABASE_URL = "postgresql+psycopg://postgres@127.0.0.1:${lab3Port}/pasture_lab3_test"
    $env:DATABASE_URL = 'postgresql+psycopg://postgres@127.0.0.1:1/pasture_lab3'
    $env:MIGRATION_DATABASE_URL = $env:DATABASE_URL
    $env:ALLOW_LAB3_TEST_DATABASE = '1'
    $ready = $false
    for ($attempt=0; $attempt -lt 40; $attempt++) {
        docker exec $lab3Container pg_isready -h 127.0.0.1 -U postgres -d pasture_lab3_test *> $null
        if ($LASTEXITCODE -eq 0) { $ready=$true; break }
        Start-Sleep -Milliseconds 500
    }
    if (-not $ready) { throw 'Тестовий PostgreSQL не готовий.' }
    docker exec $lab3Container psql -U postgres -d pasture_lab3_test -At -c 'SELECT version();'
    docker exec $lab3Container psql -U postgres -d pasture_lab3_test -v ON_ERROR_STOP=1 -c 'CREATE DATABASE pasture_lab3_restore_test;'
    if ($LASTEXITCODE -ne 0) { throw 'Не вдалося створити окрему порожню restore-test БД.' }
    .venv/Scripts/python.exe -m pytest -q --tb=short 2>&1 | Tee-Object .local-checks/pytest.log
    if ($LASTEXITCODE -ne 0) { throw 'Цільові тести Task3 не пройшли.' }
    $env:MIGRATION_DATABASE_URL = $env:TEST_DATABASE_URL
    .venv/Scripts/python.exe -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw 'CLI upgrade head не пройшов.' }
    .venv/Scripts/python.exe -m alembic current
    if ($LASTEXITCODE -ne 0) { throw 'CLI current не пройшов.' }
} finally {
    if ($created) { docker stop $lab3Container | Out-Null }
    foreach ($key in $variables) { [Environment]::SetEnvironmentVariable($key, $savedEnvironment[$key], 'Process') }
}
