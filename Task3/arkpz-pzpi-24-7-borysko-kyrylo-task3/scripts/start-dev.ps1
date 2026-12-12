param([switch]$Configure)
$ErrorActionPreference='Stop'
$task3Root = Split-Path $PSScriptRoot -Parent
Push-Location $task3Root
try {
    $task3Python = Join-Path $task3Root '.venv/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $task3Python)) { throw 'Створіть .venv за README Task3.' }
    $running = docker inspect --format '{{.State.Running}}' pasture-lab3-dev 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'Існуючий pasture-lab3-dev не знайдено. Скрипт не створює контейнерів.' }
    if ($running.Trim() -ne 'true') {
        docker start pasture-lab3-dev | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Не вдалося запустити існуючий контейнер.' }
    }
    $mapping = docker port pasture-lab3-dev 5432/tcp
    if ($LASTEXITCODE -ne 0 -or $mapping -notmatch ':5434\b') { throw 'Очікується існуючий PostgreSQL на порту 5434.' }
    if (Get-NetTCPConnection -LocalPort 8003 -State Listen -ErrorAction SilentlyContinue) {
        throw 'Порт 8003 уже зайнятий. Скрипт не зупиняє чужих або вручну запущених процесів; зупиніть попередній Task3 у його консолі.'
    }
    $setupArguments = @('-m','pasture_lab3.dev','setup')
    if ($Configure) { $setupArguments += '--configure' }
    & $task3Python @setupArguments
    if ($LASTEXITCODE -ne 0) { throw 'Локальну конфігурацію не завершено.' }
    $ready=$false
    for ($attempt=0; $attempt -lt 30; $attempt++) {
        docker exec pasture-lab3-dev pg_isready -h 127.0.0.1 -p 5432 -d pasture_lab3 *> $null
        if ($LASTEXITCODE -eq 0) { $ready=$true; break }
        Start-Sleep -Milliseconds 500
    }
    if (-not $ready) { throw 'PostgreSQL не готовий.' }
    & $task3Python -m pasture_lab3.dev check-db
    if ($LASTEXITCODE -ne 0) { throw 'Перевірка підключення не пройшла. Реквізити не змінювалися на сервері.' }
    $task3Checks=Join-Path $task3Root '.local-checks'
    New-Item -ItemType Directory -Force -Path $task3Checks | Out-Null
    $task3Instance=[Guid]::NewGuid().ToString('N')
    Start-Process -FilePath $task3Python -ArgumentList @('-m','pasture_lab3.dev','serve','--instance',$task3Instance) -WorkingDirectory $task3Root -WindowStyle Hidden -RedirectStandardOutput (Join-Path $task3Checks 'dev.stdout.log') -RedirectStandardError (Join-Path $task3Checks 'dev.stderr.log') | Out-Null
    $webReady=$false
    for ($attempt=0; $attempt -lt 40; $attempt++) {
        try { $response=Invoke-WebRequest 'http://127.0.0.1:8003/login' -UseBasicParsing -TimeoutSec 2; if ($response.StatusCode -eq 200) { $webReady=$true; break } } catch { }
        Start-Sleep -Milliseconds 250
    }
    if (-not $webReady) { throw 'Task3 не готовий; перевірте приватні .local-checks/dev.*.log.' }
    Write-Output 'Task3 готовий: http://127.0.0.1:8003/login. PostgreSQL та дані збережено.'
} finally { Pop-Location }
