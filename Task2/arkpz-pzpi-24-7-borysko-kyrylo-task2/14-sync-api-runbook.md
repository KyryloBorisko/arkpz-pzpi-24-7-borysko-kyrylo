# Серверний offline-протокол Android: запуск і перевірка

Редакція 0.6: реалізовані A45/A46; загалом **47 узгоджених REST-операцій**. Android UI/Room/BLE-клієнт не створювався. Збережено модульний моноліт, 15 таблиць/156 полів та міграцію 0001_initial. Рішення щодо статусу DELETE, канонізації, повторів після видалення та курсорів — [13-sync-contract-decisions.md](13-sync-contract-decisions.md).

## Реалізація

| Файл | Призначення |
|---|---|
| `src/pasture_db/sync_schemas.py` | П'ять типізованих команд, DTO results і сторінок changes |
| `src/pasture_db/sync_services.py` | Канонічний хеш, транзакції/права/квитанції, конфлікти та фіксована W |
| `src/pasture_db/sync_repositories.py` | Наявні sync_operations, farm_changes і farms.sync_revision |
| `src/pasture_db/api/sync_routes.py` | A45/A46 із UserBearer та OpenAPI |
| `src/pasture_db/sync_demo.py` | Реальний мережевий приклад із синтетичними даними |
| `tests/test_sync_api.py` | PostgreSQL/HTTP: повтори, ролі, конфлікти, видалення, курсори/два потоки |
| `tests/sync_http_checks.py` | Незалежні commit та паралельні HTTPS-batch/редагування/видалення |

Оновлено app.py, pyproject.toml, типи create-data у field_schemas.py та наявні OpenAPI/HTTPS-тести. Семантика старих маршрутів збережена; нових залежностей або міграцій немає.

## A45: POST `/api/v1/farms/{farm_id}/sync/operations`

Потрібні `Authorization: Bearer <user_access_token>` та `Content-Type: application/json`. Farm і автор визначаються шляхом/чинним членством, не довільними полями JSON. Максимум 100 команд та 1 MiB. Невідомі/незмінні поля, неправильна комбінація дії, порожній PATCH, невалідні типи/UTC/UUID дають HTTP 422 **до виконання всього batch**. If-Match не застосовується: кожна update/delete команда має base_version.

Приклад із синтетичними UUID (P замініть на справжній UUID пасовища):

```json
{
  "operations": [
    {
      "operation_id": "10000000-0000-4000-8000-000000000001",
      "resource_type": "inspection",
      "action": "create",
      "resource_id": "20000000-0000-4000-8000-000000000001",
      "data": {"pasture_id":"P","occurred_at":"2026-12-02T08:00:00Z","result":"attention","comment":"Офлайн-огляд"}
    },
    {
      "operation_id": "10000000-0000-4000-8000-000000000002",
      "resource_type": "inspection",
      "action": "update",
      "resource_id": "20000000-0000-4000-8000-000000000001",
      "base_version": 1,
      "data": {"result":"ok"}
    }
  ]
}
```

HTTP 200, results у початковому порядку: перша команда status=201/body.version=1, друга status=200/body.version=2; обидві replayed=false. Тотожний повтор повертає **початкові** status/body та replayed=true, навіть якщо поточна версія вже більша. Сталі UUID треба зберігати разом із командою після тайм-ауту; окремого batch_id немає. Зміна payload зі старим operation_id — 409 OPERATION_REUSED у results. Відсутнє поле не тотожне явному null; UTC/Decimal/UUID нормалізуються за контрактом №13.

Дозволено inspection create/update/delete та issue create/update. Поля data ті самі, що в онлайн DTO, але create не має id: його задає resource_id. Сервер встановлює автора/source та інші службові поля. base_version — додатне ціле JSON-число, для create поле відсутнє. delete inspection має data={}; успіх status=200/body={id,version,deleted_at}, оскільки CHECK квитанції допускає тільки 200/201. A31 онлайн зберігає 204.

Кожна команда виконується окремою транзакцією. Session початкової HTTP-автентифікації не тримає farm lock на весь batch; кожна команда заново перевіряє активність/членство/роль під farms lock, потім хеш/квитанцію й право автора, застосовує зміни та записує квитанцію **тим самим commit**. Конкурентні повтори можуть чергуватися між командами, але кожний operation_id застосовується лише один раз. Успіхи сусідів не відкочуються через конфлікт/помилку наступної команди. Неочікуваний HTTP-збій після часткового виконання також потребує повтору тих самих operation_id: квитанції вже зафіксованих команд зберігаються.

### Конфлікти і права

| status у results | error.code | Дія клієнта |
|---|---|---|
| 409 | VERSION_CONFLICT, current_version | Отримати актуальний стан, погодити зміни, створити новий operation_id/base_version |
| 409 | RESOURCE_DELETED, current_version | Застосувати tombstone/архівний стан; не відновлювати об'єкт |
| 409 | OPERATION_REUSED | Не міняти вже використану команду; новому payload — новий operation_id |
| 409 | RESOURCE_CONFLICT | UUID/поточний стан несумісний із командою |
| 404 | NOT_FOUND | Невідомий/чужий ресурс або недоступне господарство |
| 403 | FORBIDDEN | Потрібне чинне право автора/admin; текст issue обмежений, статус спільний для учасників |
| 401 | INVALID_CREDENTIALS | Обліковий запис вимкнено між командами |
| 422 | VALIDATION_ERROR | Семантика часу/зв'язку/переходу несумісна з поточним станом |
| 503 | STORAGE_UNAVAILABLE | Повторити ту саму команду; успішної квитанції помилки не утворюють |

Помилка версії має форму `{operation_id,status:409,replayed:false,error:{code:"VERSION_CONFLICT",message:"...",current_version:3}}`; body відсутній. Загальна відсутня/прострочена автентифікація дає HTTP 401, недоступне початкове членство — HTTP 404; результати ще не виконуються. Роль/членство повторно перевіряються і перед replay. Після логічного видалення квитанція попереднього успіху може повернути старий знімок тільки за чинного права; це не відновлює БД. Android застосовує новішу version/tombstone і після upload читає A46.

## A46: GET `/api/v1/farms/{farm_id}/sync/changes`

Перший запит: `?after_revision=0&limit=100`. Ревізія — десятковий рядок без початкових нулів, невід'ємний bigint; limit — число 1..500. Повертає `{items:[{revision,resource_type,resource_id,operation,payload}],watermark,next_cursor,last_revision}`. UUID/дати в payload — публічні проєкції, revision/watermark/last_revision — JSON-рядки.

W=farms.sync_revision фіксується на першій сторінці. Читаються тільки after_revision < revision <= W, за зростанням revision. Пропуски номерів нормальні: телеметрія споживає ревізії без об'єктних записів. Усі видимі рядки <=W уже зафіксовані, бо writers призначають ревізії під одним farms lock у транзакції. Читаються незмінні історичні payload, а не поточний JOIN зі зміненим об'єктом; секрети/storage_key/файли/виміри не видаються.

Наступний запит: `?cursor=<next_cursor>&limit=100`, без after_revision чи інших фільтрів. Підпис прив'язаний до user/farm/типу/версії контракту v1/W/позиції; максимум 8192 символи, строк 24 години. Підміна/перенесення/змішані параметри — 400 INVALID_CURSOR, прострочений — 410 CURSOR_EXPIRED. Невалідні межі/типи/limit або невідомі параметри — 422. Членство перевіряється на кожній сторінці.

На проміжній сторінці last_revision — останній виданий запис. Тільки next_cursor=null дозволяє зберегти **objects_completed_revision=W**; last_revision фінальної сторінки дорівнює W навіть при items=[]. Нові зміни після W читаються наступним циклом. Якщо курсор прострочився чи відповідь загублена, почніть із останнього завершеного значення, застосовуючи повторні revision/UUID ідемпотентно. Tombstone містить id/version/deleted_at, не видаляє локальну чергу невідправлених команд мовчки.

## Окремий потік телеметрії A25

Після застосування об'єктів до W надішліть GET `/api/v1/farms/{farm_id}/measurements?after_ingest_revision=<telemetry_completed_revision>&until_revision=W&limit=500`. Дочитайте всі сторінки cursor/limit; порядок `(ingest_revision,id)` зберігає весь пакет, навіть коли одна ревізія займає кілька сторінок. Лише completed_ingest_revision=W/next_cursor=null завершує телеметричний потік.

objects_completed_revision і telemetry_completed_revision незалежні. Порожній A46 не означає відсутності телеметрії. Старий measured_at, що надійшов після W, отримає нову ingest_revision і не загубиться в наступному циклі. farm_changes не містить рядків measurement. Фото надсилаються A33/A35 після огляду; LLM і аналітика не викликаються.

## PowerShell: оновлення і сервер

БД/ролі — за №08, базовий API/HTTPS — №10, приватне сховище — №12. Зупиніть попередній власний Uvicorn Ctrl+C; при запуску збережіть той самий PHOTO_STORAGE_ROOT. Нових залежностей чи міграцій немає.

```powershell
Set-Location 'C:\Users\Кирилл\Desktop\arkpz-pzpi-24-7-borysko-kyrylo\Task2\arkpz-pzpi-24-7-borysko-kyrylo-task2'
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m pip install -r requirements-tested.txt -e '.[test]'
$env:MIGRATION_DATABASE_URL = 'postgresql+psycopg://pasture_migrator@127.0.0.1:5432/pasture'
$migrationSecret = Read-Host 'Пароль pasture_migrator' -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $migrationSecret).Password
.\.venv\Scripts\python.exe -m alembic upgrade head

$env:DATABASE_URL = 'postgresql+psycopg://pasture_app@127.0.0.1:5432/pasture'
$appSecret = Read-Host 'Пароль pasture_app' -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $appSecret).Password
# Якщо ключ уже є у приватному оточенні/.env, збережіть його замість генерації нового.
$env:API_SECRET_KEY = & .\.venv\Scripts\python.exe -c 'import secrets; print(secrets.token_urlsafe(48))'
$env:PHOTO_STORAGE_ROOT = Join-Path $env:LOCALAPPDATA 'PastureLab\photos'
$env:ALLOW_INSECURE_HTTP = '1' # Тільки loopback навчального комп'ютера.
.\.venv\Scripts\python.exe -m uvicorn pasture_db.app:create_app --factory --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Swagger `/docs`, OpenAPI `/openapi.json`: 47 унікальних operationId A01–A47. Для мережевого підключення потрібен HTTPS: ALLOW_INSECURE_HTTP=0 та сертифікати за №10; клієнт перевіряє CA, verify=False не потрібне.

## PowerShell: демонстрація у другому терміналі

З того самого каталогу; команда створює нове синтетичне господарство, користувача, реєстр і підписану телеметрію. Існуючих даних не видаляє, секретів не друкує. PostgreSQL runtime-роль потребує вже узгоджених прав на всі 15 таблиць, зокрема sync_operations/farm_changes.

```powershell
$env:PYTHONUTF8 = '1'
$env:DATABASE_URL = 'postgresql+psycopg://pasture_app@127.0.0.1:5432/pasture'
$demoSecret = Read-Host 'Пароль pasture_app' -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $demoSecret).Password
$env:ENABLE_DEMO_BOOTSTRAP = '1'
.\.venv\Scripts\python.exe -m pasture_db.sync_demo --base-url http://127.0.0.1:8000
# Для HTTPS із локальним CA:
# .\.venv\Scripts\python.exe -m pasture_db.sync_demo --base-url https://127.0.0.1:8443 --ca-file 'C:\private\local-ca.pem'
```

Очікується accepted_operations=4, replayed_operations=4, conflict=VERSION_CONFLICT, tombstone=true, telemetry_rows=3. Кількість object_changes залежить від проєкцій, два completed_revision мають бути однаковими. Команди попередніх demo/field_demo збережені.

## PowerShell: тести

Тільки окрема PostgreSQL pasture_test без сторонніх таблиць; дозволяється її downgrade/upgrade тестом міграцій, не основної pasture. Не запускайте паралельні pytest-набори на одній БД.

```powershell
$env:TEST_DATABASE_URL = 'postgresql+psycopg://postgres@127.0.0.1:5432/pasture_test'
$testSecret = Read-Host 'Пароль адміністратора локальної тестової БД' -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $testSecret).Password
$env:ALLOW_TEST_DATABASE_RESET = '1'
.\.venv\Scripts\python.exe -m compileall -q src alembic tests
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
```

Без TEST_DATABASE_URL PostgreSQL-тести skipped, а не підтверджені; SQLite не використовується. Наявний HTTPS-тест доповнений sync_demo, паралельними однаковими batch, конфліктними update, operation_id з різними payload та гонкою offline-update/онлайн DELETE. Окреме справжнє з'єднання перевіряє збереження першої/третьої команди після штучної помилки commit другої. Це перевірки серверного протоколу, не реалізованого Android-клієнта. Фактичні підсумки — README.

## Межі готовності ЛБ №2

Усі 47 серверних операцій реалізовані; завершення оформлення потребує фінальної перевірки викладачем, рендерингу/візуальної перевірки трьох діаграм, повного TXT/PDF і відео 7–9 хвилин за методичкою. Android/Web/ESP32-клієнти — наступні лабораторні. Квитанції/журнал поки не очищуються, фізична ретенція фото не автоматизована, апаратні збої живлення/втрати диска й промислове навантаження не перевірені. Секрети, сертифікати та приватне файлове сховище налаштовуються локально поза Git.
