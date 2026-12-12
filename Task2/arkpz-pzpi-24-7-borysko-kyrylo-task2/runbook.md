# Запуск, демонстрація й тестування Task2

Команди виконувати з каталогу Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2. Секрети вводяться локально; .env не публікується. Автоматичні тести — лише окрема порожня PostgreSQL, ніколи користувацька pasture.

## Залежності, PostgreSQL, міграції та тестова БД

### Що встановити

Python 3.11+ (перевірено на Python 3.13 Windows), pip і PostgreSQL з btree_gist. Для відтворення перевіреної БД зручно використати Docker Desktop у режимі Linux containers та образ PostgreSQL 16; це альтернатива локальному встановленню PostgreSQL, обидва одночасно не потрібні. Node.js, Java, FastAPI та сервер LLM для цих перевірок не потрібні. psycopg[binary] не потребує ручного збирання libpq.

### Python: команди PowerShell

Не потрібно змінювати ExecutionPolicy або активувати Activate.ps1: використовуються прямі шляхи до Python оточення.

```powershell
Set-Location 'C:\Users\Кирилл\Desktop\arkpz-pzpi-24-7-borysko-kyrylo\Task2\arkpz-pzpi-24-7-borysko-kyrylo-task2'
$env:PYTHONUTF8 = '1'
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-tested.txt -e '.[test]'
.\.venv\Scripts\python.exe -m compileall -q src alembic tests
.\.venv\Scripts\python.exe -m pytest -q -m 'not postgres'
```

Якщо встановлено Python 3.11/3.12, замініть `-3.13` на відповідну встановлену версію. Залежності pyproject підтримують Python >=3.11; інші інтерпретатори не перевірялися цим запуском. `.venv` і `*.egg-info` локальні та не входять у Git.

### Новий локальний PostgreSQL через Docker

Нижче створюється окремий новий навчальний екземпляр. Якщо контейнер `pasture-postgres` уже існує, не видаляйте його: перевірте стан і використайте `docker start pasture-postgres`. Вказаний пароль стосується лише першої ініціалізації нового volume; повторний запуск не змінює пароль наявної БД.

```powershell
docker info
$pgSecret = Read-Host 'Новий локальний пароль PostgreSQL' -AsSecureString
$env:POSTGRES_PASSWORD = [System.Net.NetworkCredential]::new('', $pgSecret).Password
$env:PGPASSWORD = $env:POSTGRES_PASSWORD
docker run --detach --name pasture-postgres --publish 127.0.0.1:5432:5432 --mount type=volume,source=pasture-pgdata,target=/var/lib/postgresql/data --env POSTGRES_PASSWORD --env POSTGRES_DB=pasture postgres:16
docker exec pasture-postgres pg_isready -U postgres -d pasture
```

Повторюйте pg_isready, доки сервер не готовий. Пароль передається через оточення за назвою змінної, не записується в команду/репозиторій. Збережіть власний пароль у приватному менеджері паролів; оточення поточного PowerShell не є довготривалим сховищем.

Для локальної перевірки **лише БД** можна застосувати міграцію від адміністратора нового навчального екземпляра:

```powershell
$env:DATABASE_URL = 'postgresql+psycopg://postgres@127.0.0.1:5432/pasture'
$env:MIGRATION_DATABASE_URL = $env:DATABASE_URL
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
.\.venv\Scripts\python.exe -m pasture_db.cli check
```

Це роль початкового налаштування, а не майбутній runtime-користувач FastAPI. Створення розширення вже включене до міграції. Результат `check` повинен показати 15/15 таблиць, UTC, btree_gist=True та ревізію 0001_initial. Команди `alembic ... --sql` лише генерують SQL і не доводять, що БД працює.

### Окремі ролі для міграцій та застосунку

Це альтернативна гілка для чистої БД **замість** застосування першої міграції від postgres, а не обов'язкове продовження попереднього швидкого прикладу. Виконайте через адміністратора БД до майбутнього запуску сервера. Якщо ролі вже існують, не створюйте їх повторно.

```powershell
docker exec pasture-postgres psql -U postgres -d pasture -v ON_ERROR_STOP=1 -c 'CREATE ROLE pasture_migrator LOGIN NOSUPERUSER; CREATE ROLE pasture_app LOGIN NOSUPERUSER;'
docker exec -it pasture-postgres psql -U postgres -c '\password pasture_migrator'
docker exec -it pasture-postgres psql -U postgres -c '\password pasture_app'
docker exec pasture-postgres psql -U postgres -d pasture -v ON_ERROR_STOP=1 -c 'GRANT CONNECT, CREATE ON DATABASE pasture TO pasture_migrator; GRANT USAGE, CREATE ON SCHEMA public TO pasture_migrator; GRANT CONNECT ON DATABASE pasture TO pasture_app; GRANT USAGE ON SCHEMA public TO pasture_app;'
```

Для чистої БД встановлюйте схему одразу міграційною роллю, не намагайтеся керувати чужими вже створеними таблицями. Якщо схема вже створена попереднім прикладом від postgres, переходом власності наявних таблиць має керувати DBA; міграція не перепризначає власників автоматично. Інший спосіб: DBA попередньо створює btree_gist у public та залишає міграційній ролі тільки потрібні права на власні об'єкти.

```powershell
$env:MIGRATION_DATABASE_URL = 'postgresql+psycopg://pasture_migrator@127.0.0.1:5432/pasture'
$roleSecret = Read-Host 'Пароль ролі міграції' -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $roleSecret).Password
.\.venv\Scripts\python.exe -m alembic upgrade head
```

Після створення схеми адміністратор надає runtime-ролі права без DDL/CREATE EXTENSION:

```powershell
docker exec pasture-postgres psql -U postgres -d pasture -v ON_ERROR_STOP=1 -c 'GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO pasture_app; REVOKE ALL ON TABLE public.alembic_version FROM pasture_app; GRANT SELECT ON TABLE public.alembic_version TO pasture_app;'
$env:DATABASE_URL = 'postgresql+psycopg://pasture_app@127.0.0.1:5432/pasture'
$appSecret = Read-Host 'Пароль ролі застосунку' -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $appSecret).Password
.\.venv\Scripts\python.exe -m pasture_db.cli check
```

PGPASSWORD застосовується до всіх з'єднань поточного процесу. Для різних ролей перемикайте пароль перед командою або використовуйте приватний pgpass із правилами за користувачем/БД. `.env.example` містить тільки URL без пароля; `.env` необов'язковий та ігнорується Git. Не встановлюйте SQL echo з секретами. У прикладах немає реальних облікових даних.

### PostgreSQL, встановлений без Docker

Запустіть його Windows-службу, створіть БД `pasture` та окрему `pasture_test`, підготуйте ролі й установіть/дозвольте btree_gist. Наприклад, якщо PostgreSQL 16 установлено стандартно:

```powershell
$pgBin = Join-Path $env:ProgramFiles 'PostgreSQL\16\bin'
Get-Service 'postgresql*'
# Start-Service <фактичне-ім'я-служби> — у PowerShell з потрібними правами.
& "$pgBin\psql.exe" -U postgres -h 127.0.0.1 -d postgres -c 'CREATE DATABASE pasture;'
& "$pgBin\psql.exe" -U postgres -h 127.0.0.1 -d postgres -c 'CREATE DATABASE pasture_test;'
```

Пароль вводиться приватно через pgpass/PGPASSWORD або інтерактивний запит psql; для іншої версії скоригуйте pgBin. Далі використовуйте ті самі DATABASE_URL, Alembic і pytest, що для Docker.

### Повний набір тестів на справжньому PostgreSQL

Тести не використовують SQLite. Тестова БД має закінчуватися на `_test`, відрізнятися від основної/міграційної за host/port/database й не містити сторонніх таблиць public. Явний дозвіл потрібен, бо тест міграцій виконує downgrade/upgrade **лише тестової БД**. Основну pasture вони не скидають. Передані connection-об'єкти не замінюються DATABASE_URL.

```powershell
docker exec pasture-postgres psql -U postgres -d postgres -v ON_ERROR_STOP=1 -c 'CREATE DATABASE pasture_test;'
# Виконуйте CREATE DATABASE лише якщо pasture_test ще немає.
$env:TEST_DATABASE_URL = 'postgresql+psycopg://postgres@127.0.0.1:5432/pasture_test'
$testSecret = Read-Host 'Пароль адміністратора локального тестового екземпляра' -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $testSecret).Password
$env:ALLOW_TEST_DATABASE_RESET = '1'
.\.venv\Scripts\python.exe -m pytest -q
```

Без TEST_DATABASE_URL PostgreSQL-тести мають статус skipped, а не passed. Якщо URL задано, але сервер недоступний/права недостатні, це помилка тестів, не прихований skip. Не запускайте міграційні тести паралельно проти однієї БД. Тестові дані відкочуються, окремий тест перевіряє справжній commit/rollback/закриття підключень; розширення після downgrade зберігається.

### Діагностика

- EXTENSION_PERMISSION_DENIED: SQLSTATE 42501, попросіть DBA встановити btree_gist у public або надати потрібні права **ролі міграцій**. Не запускайте застосунок як superuser для обходу помилки.
- EXTENSION_UNAVAILABLE: немає серверних файлів розширення; установіть відповідний пакет PostgreSQL/contrib. Пакети pip цього не виправляють.
- EXTENSION_SCHEMA_MISMATCH / EXTENSION_INCOMPLETE: DBA перевіряє схему та GiST-клас UUID. Міграція не пропускає EXCLUDE.
- Немає Docker engine: запустіть Docker Desktop і перевірте docker info; сама наявність docker.exe не означає доступний PostgreSQL.
- Модулі не імпортуються: запускайте Python саме `.venv\Scripts\python.exe` та встановіть проєкт `-e .` з цього каталогу.

Результати фактичного контрольного запуску наведені у README. Схема не змінювалася щодо редакції 0.2; повний список майбутніх HTTP/офлайн-сценаріїв у `api-specification.md` ширший за поточні тести шару БД.

## FastAPI та базова HTTP-демонстрація

API_SECRET_KEY задається один раз для нового локального стенда та зберігається приватно. Для наявного стенда використовуйте чинний ключ з .env/оточення: його заміна анулює токени й курсори. Runtime-роль не потребує superuser/DDL; пароль PGPASSWORD перемикайте відповідно до ролі.

### Запуск сервера: термінал 1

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

### Повний приклад: термінал 2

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

### Автоматизовані перевірки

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

## Демонстрація оглядів, фотографій і проблем

### PowerShell: наскрізний приклад у терміналі 2

З того самого каталогу, сервер працює. Команда створює нове синтетичне господарство/об'єкти; існуючі дані не видаляє. Фотографія — програмно згенерований PNG без GPS/персональних даних, секрети не друкуються.

```powershell
$env:PYTHONUTF8 = '1'
$env:DATABASE_URL = 'postgresql+psycopg://pasture_app@127.0.0.1:5432/pasture'
$demoSecret = Read-Host 'Пароль pasture_app' -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $demoSecret).Password
$env:ENABLE_DEMO_BOOTSTRAP = '1'
.\.venv\Scripts\python.exe -m pasture_db.field_demo --base-url http://127.0.0.1:8000
# HTTPS із локальним CA:
# .\.venv\Scripts\python.exe -m pasture_db.field_demo --base-url https://127.0.0.1:8443 --ca-file 'C:\private\local-ca.pem'
```

Результат: UUID господарства/огляду/фото/проблеми, photo_state=ready, download_matches=true, photo_replay_version=2, issue_status=resolved, event_kinds=[created,status_changed,commented]. Попередня команда `python -m pasture_db.demo scenario` також збережена.

### PowerShell: перевірки

Тільки окрема PostgreSQL `pasture_test`, яка відрізняється від основної та дозволена до скидання міграційними тестами. Її створення/права — за `runbook.md`. Тестові фото використовують tmp_path поза Git, не runtime-сховище.

```powershell
$env:TEST_DATABASE_URL = 'postgresql+psycopg://postgres@127.0.0.1:5432/pasture_test'
$testSecret = Read-Host 'Пароль локальної тестової БД' -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $testSecret).Password
$env:ALLOW_TEST_DATABASE_RESET = '1'
.\.venv\Scripts\python.exe -m compileall -q src alembic tests
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
```

Без TEST_DATABASE_URL PostgreSQL-тести skipped — це не підтвердження працездатності API/БД. SQLite не застосовується. Для перевірок файлового hardlink потрібні звичайні права поточного користувача на його тимчасовий каталог; обмежений sandbox може забороняти створення hardlink.

HTTPS-сценарій використовує перевірений CA, включає конкурентні PUT/DELETE фото та перевірку недоступності вилученого файла. Апаратне переривання живлення й промислова політика очищення не входять до автоматичних перевірок.

## Демонстрація Android offline-протоколу

### PowerShell: демонстрація у другому терміналі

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

### PowerShell: тести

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

## Експорт діаграм

### Експорт діаграм

Усі три джерела — UTF-8, формат PlantUML. Потрібні окремо встановлені Java та PlantUML; залежно від версії засобу може знадобитися Graphviz. Дистрибутиви не додаються до репозиторію. Відкрити `.puml` у локальному переглядачі PlantUML або виконати з цього каталогу:

```powershell
New-Item -ItemType Directory -Force .audit-local/diagrams | Out-Null
$diagramsOut = (Resolve-Path .audit-local/diagrams).Path
$plantumlJar = '<шлях-до-plantuml.jar>'
java -DPLANTUML_LIMIT_SIZE=16000 -Xmx1024m -jar $plantumlJar -charset UTF-8 -checkonly 'diagrams/*.puml'
java -DPLANTUML_LIMIT_SIZE=16000 -Xmx1024m -jar $plantumlJar -charset UTF-8 -Sdpi=180 -tpng -o $diagramsOut 'diagrams/*.puml'
java -DPLANTUML_LIMIT_SIZE=16000 -Xmx1024m -jar $plantumlJar -charset UTF-8 -tsvg -o $diagramsOut 'diagrams/*.puml'
```
