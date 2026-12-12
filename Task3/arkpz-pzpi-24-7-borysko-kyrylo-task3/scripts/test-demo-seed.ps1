# Тільки новий тимчасовий PostgreSQL16; постійна БД не використовується.
$ErrorActionPreference='Stop'
$savedDemoTests=$env:PYTEST_ADDOPTS
try {
    $env:PYTEST_ADDOPTS='tests/test_demo_seed.py tests/test_foundation.py::test_openapi_exact_paths_and_no_global_override'
    & "$PSScriptRoot/test-postgres.ps1"
} finally { $env:PYTEST_ADDOPTS=$savedDemoTests }
