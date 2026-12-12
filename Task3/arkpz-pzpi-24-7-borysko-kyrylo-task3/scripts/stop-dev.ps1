$ErrorActionPreference='Stop'
$task3Root=Split-Path $PSScriptRoot -Parent
$task3Manifest=Join-Path $task3Root '.local-checks/dev-process.json'
if (-not (Test-Path -LiteralPath $task3Manifest)) { Write-Output 'Немає процесу, запущеного start-dev. Інші процеси не зупинено.'; return }
$task3State=Get-Content -LiteralPath $task3Manifest -Raw | ConvertFrom-Json
if ($task3State.instance -notmatch '^[0-9a-f]{32}$') { throw 'Некоректний локальний PID-файл.' }
$task3Process=Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$task3State.pid)"
if ($task3Process) {
    if ($task3Process.CommandLine -notmatch 'pasture_lab3\.dev' -or $task3Process.CommandLine -notmatch [regex]::Escape($task3State.instance)) {
        throw 'PID належить іншому процесу. Його не зупинено.'
    }
    Stop-Process -Id ([int]$task3State.pid)
}
Remove-Item -LiteralPath $task3Manifest -ErrorAction SilentlyContinue
Write-Output 'Власний FastAPI Task3 зупинено. Контейнер, volume та дані не видалялися; PostgreSQL залишено працювати.'
