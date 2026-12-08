# REST API першого етапу: запуск та перевірка

Поточний стан 0.6: усі 47 серверних операцій реалізовані. Цей документ зберігає базовий запуск і історію 0.4/0.5; синхронізація/нові тести — [14-sync-api-runbook.md](14-sync-api-runbook.md).

Оновлення 0.5: перший етап та його сценарій збережені. Додано A27–A44, разом 45 операцій. Цей документ описує базовий етап 0.4; поточне приватне сховище, нові функції, залежності/приклади й результати — [12-field-api-runbook.md](12-field-api-runbook.md) та README. Огляди/фото/проблеми, позначені нижче майбутніми на момент 0.4, тепер реалізовані.

Редакція 0.4, 02.12.2026. Реалізовано A01–A26 та A47: 27 операцій із 47. Початкові 15 таблиць, 156 полів та міграція `0001_initial` не змінювалися. Це навчальний прототип; завершення всієї ЛБ №2 потребує наступних етапів, звіту та відео.

## Структура реалізації

| Файл у `src/pasture_db/` | Відповідальність |
|---|---|
| `app.py` | Фабрика FastAPI, lifespan, HTTPS, межі тіла, єдині помилки |
| `api/routes.py`, `api/dependencies.py` | HTTP/OpenAPI, Session, поточний користувач, членство, роль, пристрій, If-Match |
| `schemas.py` | Pydantic DTO запитів/відповідей, UTC, UUID, Decimal та bigint як JSON-рядки |
| `services.py` | Сценарії входу, реєстру, розміщення, читання та приймання телеметрії |
| `http_repositories.py` | Читання/автентифікація з явними межами господарства |
| `repositories.py`, `database.py`, `models.py` | Наявні транзакційні записи, SQLAlchemy та PostgreSQL |
| `security.py`, `web_config.py`, `api_errors.py` | Argon2id/JWT, токени станцій, підписані курсори, налаштування та помилки |
| `demo.py` | Довірений локальний B0 та відтворюваний HTTP-сценарій |

Маршрути викликають сервіси; SQL лишається у репозиторіях. Один запит — одна Session/транзакція; commit відбувається до відповіді, помилка спричиняє rollback, Session закривається. Startup не створює користувачів і не запускає міграцій.

## Реалізовані маршрути

Усі предметні шляхи мають префікс `/api/v1`; `{farm_id}` задає господарство, а не повноваження користувача.

| ID | Метод і шлях | Доступ |
|---|---|---|
| A01 | POST `/auth/token` | Пароль; form-urlencoded `username`, `password` |
| A02 | GET `/users/me` | UserBearer |
| A03–A04 | GET `/farms`, GET `/farms/{farm_id}` | Чинний користувач; тільки власні членства |
| A05 | GET `/measurement-types` | Чинний користувач |
| A06–A10 | GET/POST `/farms/{farm_id}/pastures`; GET/PATCH/DELETE `.../pastures/{record_id}` | Читання: admin/worker; запис: admin |
| A11–A15 | GET/POST `/farms/{farm_id}/water-points`; GET/PATCH/DELETE `.../water-points/{record_id}` | Читання: admin/worker; запис: admin |
| A16–A20 | GET/POST `/farms/{farm_id}/stations`; GET/PATCH/DELETE `.../stations/{record_id}` | Читання: admin/worker; запис: admin |
| A21–A22 | GET/POST `/farms/{farm_id}/stations/{station_id}/deployments` | Читання: admin/worker; запис: admin |
| A23 | POST `/iot/measurements:batch` | StationBearer саме цієї станції та Ed25519 кожного виміру |
| A24 | POST `/farms/{farm_id}/measurements:batch` | admin/worker; recovery лише admin; підписи станції обов'язкові |
| A25 | GET `/farms/{farm_id}/measurements` | admin/worker; history або окремий telemetry sync |
| A26 | GET `/farms/{farm_id}/stations/{station_id}/latest-measurements` | admin/worker |
| A47 | PATCH `/farms/{farm_id}/station-deployments/{deployment_id}` | admin; закриття інтервалу |

Початкові приклади JSON та помилок — у [04-api-draft.md](04-api-draft.md), уточнення неоднозначностей — у [09-api-contract-decisions.md](09-api-contract-decisions.md). Точні виконувані схеми, типи полів і статуси — `/openapi.json`, інтерактивні приклади — `/docs`. Невідомі поля DTO відхиляються. PATCH/DELETE реєстру і A47 вимагають `If-Match: "<version>"`; відповіді реєстру мають ETag. DELETE логічний. Повторний POST того самого UUID/вмісту повертає 200, новий — 201, інший вміст — 409.

Станція створюється неактивною. Індивідуальний токен видається довіреним локальним B0; HTTP активації/ротації в цьому етапі немає. Користувачі/господарства створюються локальним оператором або фікстурами; `POST /farms` і анонімної реєстрації немає.

## Захист і протокол

- Пароль зберігається як Argon2id. UserBearer — HS256 JWT на 900 секунд із перевіркою exp/iat/iss/aud/sub/purpose. Роль із клієнтського JSON/JWT не приймається: активність користувача та членство/роль читаються з БД; для запису повторно під блокуванням господарства. Відсутнє або чуже членство дає 404; worker при записі реєстру — 403.
- StationBearer — окремий випадковий непрозорий `iot_`-токен для кожного пристрою, у БД лише SHA-256 digest. JWT користувача не є токеном станції. UUID станції у пакеті повинен відповідати автентифікованому пристрою. Перед записом digest перевіряється повторно під блокуванням.
- Ed25519 підписує канонічні байти `telemetry-v1` з `telemetry.py`; приватний ключ не надсилається серверу. Ключ станції, історичний deployment, UTC/майбутній допуск, величина/діапазон/точність і незмінність повтору перевіряються наявним репозиторієм. Старий буфер переміщеної станції зберігає старий deployment. Деактивована станція допускає лише admin recovery до cutoff; відкликаний ключ блокує новий імпорт. Повтор тотожних даних — 200 із duplicate; підміна — 409; пакет атомарний.
- Три величини: `water_level_pct` (%), `soil_moisture_pct` (%), `air_temperature_c` (°C). Калібрування реального датчика лишається етапом IoT. Decimal і bigint у JSON — рядки; час RFC 3339 із поясом, у відповіді UTC. Не більше 6 дробових знаків секунди та 3 знаків значення без округлення. Підписи/відкриті ключі — канонічний Base64.
- A25 history потребує `from`/`to` та має порядок `(measured_at,id)`. Telemetry sync починається з `after_ingest_revision`, фіксує W і дочитує `(ingest_revision,id)`, тому пізній старий вимір не губиться. `farm_changes` не містить копії кожної телеметричної точки. Повний Android sync A45/A46 ще відсутній.
- Курсор підписаний, прив'язаний до користувача, господарства, операції та фільтрів, діє 24 години. Наступний запит передає лише `cursor` та необов'язковий `limit`. Підміна/змішування — 400, строк минув — 410. Фільтр станцій `pasture_id` означає поточне відкрите розміщення.
- Максимальне тіло — 1 MiB. Помилки мають `error.code/message/details` та `request_id`, не містять паролів, токенів чи SQL. Статуси: 400/401/403/404/409/410/412/413/415/422/428/500/503. Дані/секрети не журналюються застосунком.
- HTTPS обов'язковий за замовчуванням; HTTP для `/api/` повертає 400 HTTPS_REQUIRED. Заголовок X-Forwarded-Proto не є доказом TLS. Команди нижче вимикають довіру Uvicorn до proxy headers. Локальний HTTP вмикається явно тільки для loopback-демонстрації.

## Підготовка Python і PostgreSQL у PowerShell

Потрібні Python 3.11+ (перевірено 3.13) і PostgreSQL з btree_gist (перевірено 16.14 через Docker Desktop). Команди встановлення PostgreSQL, окремих ролей `pasture_migrator`/`pasture_app`, надання прав і діагностика розширення наведені у [08-database-runbook.md](08-database-runbook.md). Для чистої БД виберіть там гілку окремих ролей. Runtime `pasture_app` не потребує superuser/DDL. Якщо наявну схему створено від postgres, власність/права міграційної ролі налаштовує адміністратор БД.

```powershell
Set-Location 'C:\Users\Кирилл\Desktop\arkpz-pzpi-24-7-borysko-kyrylo\Task2\arkpz-pzpi-24-7-borysko-kyrylo-task2'
$env:PYTHONUTF8 = '1'
# Виконуйте створення venv лише якщо його ще немає.
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-tested.txt -e '.[test]'

$env:MIGRATION_DATABASE_URL = 'postgresql+psycopg://pasture_migrator@127.0.0.1:5432/pasture'
$migrationSecret = Read-Host 'Пароль pasture_migrator' -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $migrationSecret).Password
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
```

Після першої міграції адміністратор надає `pasture_app` права SELECT/INSERT/UPDATE за командами § «Окремі ролі» документа 08. Міграція сама створює btree_gist; при нестачі прав зупиняється із EXTENSION_PERMISSION_DENIED, а не пропускає EXCLUDE. Секрети вводяться приватно/генеруються в пам'яті; `.env` необов'язковий, ігнорується Git, змінні процесу мають пріоритет. `.env.example` навмисно не містить робочого API_SECRET_KEY. Генеруйте його один раз для локального запуску; перезапуск із новим ключем анулює токени/курсори.

## Запуск сервера: термінал 1

З того самого каталогу після підготовки БД:

```powershell
$env:DATABASE_URL = 'postgresql+psycopg://pasture_app@127.0.0.1:5432/pasture'
$appSecret = Read-Host 'Пароль pasture_app' -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $appSecret).Password
$env:API_SECRET_KEY = & .\.venv\Scripts\python.exe -c 'import secrets; print(secrets.token_urlsafe(48))'
.\.venv\Scripts\python.exe -m pasture_db.cli check

# Лише loopback навчального комп'ютера; не для мережевого ESP32.
$env:ALLOW_INSECURE_HTTP = '1'
.\.venv\Scripts\python.exe -m uvicorn pasture_db.app:create_app --factory --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Swagger: `http://127.0.0.1:8000/docs`; OpenAPI: `http://127.0.0.1:8000/openapi.json`. Зупинка власного сервера — Ctrl+C.

Для HTTPS замість останніх двох рядків використайте власний сертифікат/ключ поза Git (шляхи замініть на фактичні):

```powershell
$env:ALLOW_INSECURE_HTTP = '0'
.\.venv\Scripts\python.exe -m uvicorn pasture_db.app:create_app --factory --host 127.0.0.1 --port 8443 --no-proxy-headers --ssl-certfile 'C:\private\pasture-cert.pem' --ssl-keyfile 'C:\private\pasture-key.pem'
```

Клієнт повинен перевіряти сертифікат. Для локального CA передайте сценарію `--ca-file 'C:\private\local-ca.pem'`; вимкнення перевірки TLS не потрібне. Сертифікати/приватні ключі не додаються до репозиторію. Довірений reverse proxy, мережеве розгортання, rate limiting та адміністрування реальних користувачів потребують окремого налаштування перед зовнішньою експлуатацією.

## Повний приклад: термінал 2

Сценарій створює нові синтетичні записи у вибраній навчальній `pasture`; це не скидання існуючих даних. Потрібні встановлені test extras через використання HTTPX у симуляторі. API_SECRET_KEY клієнту не потрібен.

```powershell
Set-Location 'C:\Users\Кирилл\Desktop\arkpz-pzpi-24-7-borysko-kyrylo\Task2\arkpz-pzpi-24-7-borysko-kyrylo-task2'
$env:PYTHONUTF8 = '1'
$env:DATABASE_URL = 'postgresql+psycopg://pasture_app@127.0.0.1:5432/pasture'
$demoDbSecret = Read-Host 'Пароль pasture_app' -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $demoDbSecret).Password
$env:ENABLE_DEMO_BOOTSTRAP = '1'
.\.venv\Scripts\python.exe -m pasture_db.demo scenario --base-url http://127.0.0.1:8000
# Для HTTPS з власним CA:
# .\.venv\Scripts\python.exe -m pasture_db.demo scenario --base-url https://127.0.0.1:8443 --ca-file 'C:\private\local-ca.pem'
```

Виконувана послідовність:

1. Локальний B0 створює користувача з випадковим паролем, господарство та членство admin; тільки хеш потрапляє до БД.
2. POST `/auth/token` → UserBearer; GET `/farms` → своє господарство.
3. POST `/farms/{id}/pastures` → пасовище; POST `.../water-points` → поїлка цього пасовища.
4. Локально генерується Ed25519-пара; POST `.../stations` → неактивна станція з відкритим ключем. Довірений B0 provision видає токен саме їй і активує під блокуванням.
5. POST `.../stations/{id}/deployments` → розміщення на пасовищі біля поїлки.
6. POST `/iot/measurements:batch` зі StationBearer → три підписані виміри; повтор того самого пакета → три duplicate.
7. GET `.../measurements?station_id=...&from=...&to=...` → історія; GET `/openapi.json` → документ.

Очікуваний результат: `accepted: 3`, `replay_duplicates: 3`, три величини в `history` зі значеннями `52.300`, `30.000`, `18.125` та одиницями `%`, `%`, `Cel`, `openapi: 200`. `Cel` — код одиниці температури в API/БД; клієнт відображає його як °C. Також друкуються нові UUID; пароль, токени й приватний ключ не друкуються та не зберігаються у файлах. Для ручного входу Swagger окремо виконайте `.\.venv\Scripts\python.exe -m pasture_db.demo seed --email admin@example.invalid` і приватно введіть пароль (12+ символів); повтор існуючої адреси завершується конфліктом, не переписує її.

## Автоматизовані перевірки

Використовується справжній PostgreSQL; SQLite не використовується. Створіть окрему навчальну `pasture_test`, яка не містить сторонніх таблиць. Тест міграцій виконує downgrade/upgrade лише цієї БД. Тестова роль потребує DDL/розширення, runtime-роль її не замінює. Для Docker із документа 08:

```powershell
# Тільки якщо pasture_test ще не існує:
docker exec pasture-postgres psql -U postgres -d postgres -v ON_ERROR_STOP=1 -c 'CREATE DATABASE pasture_test;'
$env:TEST_DATABASE_URL = 'postgresql+psycopg://postgres@127.0.0.1:5432/pasture_test'
$testDbSecret = Read-Host 'Пароль адміністратора локальної тестової БД' -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $testDbSecret).Password
$env:ALLOW_TEST_DATABASE_RESET = '1'
.\.venv\Scripts\python.exe -m compileall -q src alembic tests
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
```

Без PostgreSQL виконайте `pytest -q -m 'not postgres'` через Python venv; це тільки частина перевірок. Без TEST_DATABASE_URL інтеграційні тести skipped; це не доказ роботи БД/API. Не запускайте набір паралельно проти однієї БД.

Збережено всі 47 попередніх тестів. Додано `test_web_contract.py` (OpenAPI, DTO, HTTPS, JWT), `test_api.py` (HTTP CRUD, права/ізоляція, помилки, ETag, історія, recovery, підписи/повтори/курсори, транзакційний rollback), `test_live_https.py` (окремий Uvicorn із реальним TCP/TLS та PostgreSQL). Останній генерує тимчасовий CA/сертифікат поза Git, клієнт перевіряє CA, після тесту сервер зупиняється, власні синтетичні дані прибираються з тестової БД. Тести не емулюють реальні датчики або Android-застосунок.

## Наступні етапи

A27–A31 — огляди, A32–A37 — приватні фото, A38–A44 — ручні проблеми, A45–A46 — повний офлайн-sync Android. Усі узгоджені таблиці та заплановані операції збережені. LLM, аналітика, повне адміністрування та керування життєвим циклом реальних облікових даних — поза поточним етапом.
