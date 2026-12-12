# Лише завершальні вебсторінки, сесії та сумісність REST; тимчасовий PostgreSQL16.
$ErrorActionPreference='Stop'
$savedFarmTestOptions=$env:PYTEST_ADDOPTS
try {
    $env:PYTEST_ADDOPTS='tests/test_farm_web.py tests/test_web.py tests/test_foundation.py::test_openapi_exact_paths_and_no_global_override tests/test_llm.py::test_no_network_gates'
    & "$PSScriptRoot/test-postgres.ps1"
} finally { $env:PYTEST_ADDOPTS=$savedFarmTestOptions }
