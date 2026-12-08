# Файли для майбутньої публікації ЛБ №2

Дата: 07.12.2026. Це перелік для перевірки, не команда публікації. Commit/push не виконувалися.

## Поточний стан

Локальна гілка — main. Увесь наведений каталог Task2 ще untracked; після власного погодження додавати лише перевірені текстові файли. Список містить **70 файлів**, відносні шляхи від кореня репозиторію. Він включає матеріали попередніх етапів, а не лише зміни цього аудиту.

Коренева `.gitignore` має попередню користувацьку зміну; аудит її не редагував. Її слід переглянути окремо перед додаванням. Кореневі README/AGENTS, Task2/README та Task1 вже відстежуються; змінювати чи повторно створювати їх для цього аудиту не потрібно.

## Повний перелік кандидатів

```text
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/.env.example
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/.gitignore
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/01-requirements.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/02-architecture.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/03-database-specification.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/04-api-draft.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/05-sync-and-validation.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/06-decisions.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/07-implementation-stages.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/08-database-runbook.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/09-api-contract-decisions.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/10-api-runbook.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/11-field-stage-decisions.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/12-field-api-runbook.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/13-sync-contract-decisions.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/14-sync-api-runbook.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/15-final-audit.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/16-github-files.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/README.md
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/alembic.ini
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/alembic/env.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/alembic/script.py.mako
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/alembic/versions/0001_initial.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/diagrams/01-use-cases.puml
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/diagrams/02-logical-er.puml
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/diagrams/03-physical-database.puml
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/pyproject.toml
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/requirements-tested.txt
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/__init__.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/api/__init__.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/api/dependencies.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/api/field_routes.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/api/routes.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/api/sync_routes.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/api_errors.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/app.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/base.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/cli.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/config.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/database.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/demo.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/extensions.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/field_demo.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/field_repositories.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/field_schemas.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/field_services.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/http_repositories.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/models.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/photo_storage.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/repositories.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/schemas.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/security.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/services.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/sync_demo.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/sync_repositories.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/sync_schemas.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/sync_services.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/telemetry.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src/pasture_db/web_config.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/tests/conftest.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/tests/sync_http_checks.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/tests/test_api.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/tests/test_config_and_protocol.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/tests/test_field_api.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/tests/test_live_https.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/tests/test_metadata.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/tests/test_photo_storage.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/tests/test_postgresql.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/tests/test_sync_api.py
Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/tests/test_web_contract.py
```

## Не додавати

- `.audit-local/`: JAR PlantUML, PNG/SVG, витяги/рендери PDF, OpenAPI JSON, тимчасові скрипти та журнали аудиту.
- `.venv/`, `.env`, приватні фото/сховище, дампи БД, кеші Python/pytest, зібрані дистрибутиви, сторонні бібліотеки й реальні секрети.
- `docs/`, фінальний PDF, відео й інші заборонені методичкою бінарні файли; PDF подається на dl.nure.ua.

Майбутній повний текст звіту `Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2.txt` має бути UTF-8. Зараз він навмисно не створений, тому не входить у цей перелік. Markdown-документи не замінюють цей звіт.

## Контроль перед дозволеним комітом

```powershell
git status --short
git diff -- .gitignore
git ls-files --others --exclude-standard -- Task2
git check-ignore Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/.audit-local/diagrams/01-use-cases.png
```

Не виконувати загальне додавання без перегляду. Для вже відстежених файлів поточний `git diff` не показує весь untracked код: наведений перелік потрібно перевіряти окремо. Віддалена публікація, прив'язка акаунта до nure.ua і розмір віддаленого репозиторію цим локальним аудитом не доведені.
