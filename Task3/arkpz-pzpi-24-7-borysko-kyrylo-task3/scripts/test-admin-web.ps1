# Етап7.2 + наявні вебсесії, точна сумісність REST та вузька JWT-перевірка guard.
# Успадкований runner створює тільки власний тимчасовий контейнер PostgreSQL16.
$ErrorActionPreference = 'Stop'
$savedAdminWebOptions = $env:PYTEST_ADDOPTS
try {
    $env:PYTEST_ADDOPTS = 'tests/test_admin_web.py tests/test_web.py tests/test_foundation.py::test_openapi_exact_paths_and_no_global_override tests/test_admin.py::test_create_profile_reset_tokens_and_secret_free_responses'
    & "$PSScriptRoot/test-postgres.ps1"
} finally {
    $env:PYTEST_ADDOPTS = $savedAdminWebOptions
}
