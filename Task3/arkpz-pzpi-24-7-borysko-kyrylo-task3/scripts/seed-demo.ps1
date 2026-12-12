param([Parameter(Mandatory=$true)][string]$OperatorEmail)
$ErrorActionPreference='Stop'
$demoRoot=Split-Path $PSScriptRoot -Parent
$savedDemoUtf8=$env:PYTHONUTF8
$savedDemoConsoleEncoding=[Console]::OutputEncoding
Push-Location $demoRoot
try {
    $env:PYTHONUTF8='1'
    [Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
    & '.\.venv\Scripts\python.exe' -m pasture_lab3.demo_seed --operator-email $OperatorEmail
    if ($LASTEXITCODE -ne 0) { throw 'Демонстраційне заповнення не завершено; секрети не виводяться.' }
} finally {
    Pop-Location
    $env:PYTHONUTF8=$savedDemoUtf8
    [Console]::OutputEncoding=$savedDemoConsoleEncoding
}
