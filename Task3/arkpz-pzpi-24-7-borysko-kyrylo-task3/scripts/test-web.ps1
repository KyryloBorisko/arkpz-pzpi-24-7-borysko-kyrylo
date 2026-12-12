# Лише етап 7.1 та незмінність OpenAPI, власний тимчасовий PostgreSQL 16.
$ErrorActionPreference = 'Stop'
$savedWebPytestOptions = $env:PYTEST_ADDOPTS
try {
    $env:PYTEST_ADDOPTS = 'tests/test_web.py tests/test_foundation.py::test_openapi_exact_paths_and_no_global_override'
    & "$PSScriptRoot/test-postgres.ps1"
} finally {
    $env:PYTEST_ADDOPTS = $savedWebPytestOptions
}
