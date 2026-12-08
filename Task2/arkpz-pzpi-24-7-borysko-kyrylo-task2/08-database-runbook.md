# Реалізований шар PostgreSQL: запуск і перевірка

Примітка редакції 0.4: опис статусу нижче історичний для етапу БД 0.3. Тепер додано перший етап FastAPI, Argon2id/JWT, окрему автентифікацію пристроїв та локальний B0. Поточний запуск/тести/межі наведено у [10-api-runbook.md](10-api-runbook.md). Схема та міграція залишилися без змін; інструкції PostgreSQL/ролей цього документа чинні.

Стан на 02.12.2026: реалізовані 15 ORM-моделей, початкова Alembic-міграція, підключення через оточення, мінімальні репозиторії та автоматизовані перевірки. Узгоджені 15 таблиць/156 полів збережені. HTTP API, повний сервер синхронізації, реальні фотофайли, CLI початкового заповнення B0, LLM та предметна аналітика ще не реалізовані. Метадані фотографій уже є в БД; це не означає готове файлове сховище.

## Створені файли

| Файл / каталог | Призначення |
|---|---|
| `pyproject.toml`, `requirements-tested.txt` | Залежності та перевірені версії; сторонні бібліотеки не копіюються у вихідний код |
| `.gitignore`, `.env.example` | Локальне оточення/секрети ігноруються, приклад не має реальних секретів |
| `src/pasture_db/base.py`, `models.py` | Декларативна основа, усі 15 моделей, 156 полів, явні read-only зв'язки |
| `src/pasture_db/config.py`, `database.py` | URL з оточення, psycopg 3, UTF-8/UTC, Session і пул |
| `src/pasture_db/extensions.py` | Установлення/перевірка btree_gist і зрозуміла діагностика |
| `src/pasture_db/repositories.py` | Господарства/користувачі для початкового налаштування; CRUD реєстру/оглядів/метаданих фото/проблем; розміщення та виміри |
| `src/pasture_db/telemetry.py` | Канонічні байти telemetry-v1 і перевірка Ed25519 |
| `src/pasture_db/cli.py`, `__init__.py` | Команди `schema` та `check`, пакет |
| `alembic.ini`, `alembic/env.py`, `alembic/script.py.mako` | Налаштування міграцій без секретів |
| `alembic/versions/0001_initial.py` | Фіксований знімок створення схеми, індекси, EXCLUDE, три початкові величини, downgrade |
| `tests/conftest.py`, `test_metadata.py`, `test_config_and_protocol.py`, `test_postgresql.py` | Перевірки без БД та на справжньому PostgreSQL |

Моделі: Farm, User, FarmMembership, Pasture, WaterPoint, Station, StationDeployment, MeasurementType, Measurement, Inspection, Photo, Issue, IssueEvent, SyncOperation, FarmChange. `public.alembic_version` — службовий облік міграцій, не шістнадцята предметна таблиця.

## Важливі межі реалізації

- Session створюється на транзакцію, commit лише після успіху, при помилці rollback, після завершення close; `Database.close()` звільняє пул. Репозиторії не виконують власний commit. Об'єкти зі зв'язками читаються всередині відкритої Session; viewonly-зв'язки не використовуються для прихованого запису FK.
- Кожна зміна даних господарства блокує його рядок. CRUD додає дозволені проєкції у farm_changes, виміри отримують спільну ingest_revision пакета без JSONB-копій. Репозиторій вимірів перевіряє підпис, історичний інтервал, допустимість recovery та незмінність повтору.
- `direct_station_id`/`user_id` — внутрішні довірені аргументи виклику. Перевірка HTTP Bearer token і права CRUD за ролями/власником ще мають бути реалізовані сервісом; репозиторії не є публічним API. Не передавати ці аргументи безпосередньо з клієнтського JSON.
- UserRepository приймає готовий Argon2id-хеш, а не пароль. Створення хешу та вхід користувача тут не реалізовані. Синтетичний хеш у тестах перевіряє зберігання, він не використовується для входу.
- Немає фізичного DELETE для предметних сутностей у CRUD. Виміри/події незмінні через репозиторії. FK не дають видалити пов'язані рядки прямим SQL, але від повноважного DBA сама схема не захищає.
- Порівняння Alembic нормалізує `public` як схему PostgreSQL за замовчуванням у копії metadata. Інакше reflection дає хибні remove/add FK. Оригінальні моделі й міграція залишаються у public; жодні FK не ігноруються. Nullable CHECK `isfinite(column)` еквівалентний `column IS NULL OR isfinite(column)` за правилами SQL CHECK.
- Міграція не імпортує поточні ORM-моделі: зміна models.py не переписує історичну схему. Нові зміни потребуватимуть наступної ревізії, тестів і документації.

## Що встановити

Python 3.11+ (перевірено на Python 3.13 Windows), pip і PostgreSQL з btree_gist. Для відтворення перевіреної БД зручно використати Docker Desktop у режимі Linux containers та образ PostgreSQL 16; це альтернатива локальному встановленню PostgreSQL, обидва одночасно не потрібні. Node.js, Java, FastAPI та сервер LLM для цих перевірок не потрібні. psycopg[binary] не потребує ручного збирання libpq.

## Python: команди PowerShell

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

## Новий локальний PostgreSQL через Docker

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

## Окремі ролі для міграцій та застосунку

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

## PostgreSQL, встановлений без Docker

Запустіть його Windows-службу, створіть БД `pasture` та окрему `pasture_test`, підготуйте ролі й установіть/дозвольте btree_gist. Наприклад, якщо PostgreSQL 16 установлено стандартно:

```powershell
$pgBin = Join-Path $env:ProgramFiles 'PostgreSQL\16\bin'
Get-Service 'postgresql*'
# Start-Service <фактичне-ім'я-служби> — у PowerShell з потрібними правами.
& "$pgBin\psql.exe" -U postgres -h 127.0.0.1 -d postgres -c 'CREATE DATABASE pasture;'
& "$pgBin\psql.exe" -U postgres -h 127.0.0.1 -d postgres -c 'CREATE DATABASE pasture_test;'
```

Пароль вводиться приватно через pgpass/PGPASSWORD або інтерактивний запит psql; для іншої версії скоригуйте pgBin. Далі використовуйте ті самі DATABASE_URL, Alembic і pytest, що для Docker.

## Повний набір тестів на справжньому PostgreSQL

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

## Діагностика

- EXTENSION_PERMISSION_DENIED: SQLSTATE 42501, попросіть DBA встановити btree_gist у public або надати потрібні права **ролі міграцій**. Не запускайте застосунок як superuser для обходу помилки.
- EXTENSION_UNAVAILABLE: немає серверних файлів розширення; установіть відповідний пакет PostgreSQL/contrib. Пакети pip цього не виправляють.
- EXTENSION_SCHEMA_MISMATCH / EXTENSION_INCOMPLETE: DBA перевіряє схему та GiST-клас UUID. Міграція не пропускає EXCLUDE.
- Немає Docker engine: запустіть Docker Desktop і перевірте docker info; сама наявність docker.exe не означає доступний PostgreSQL.
- Модулі не імпортуються: запускайте Python саме `.venv\Scripts\python.exe` та встановіть проєкт `-e .` з цього каталогу.

Результати фактичного контрольного запуску наведені у README. Схема не змінювалася щодо редакції 0.2; повний список майбутніх HTTP/офлайн-сценаріїв у `05-sync-and-validation.md` ширший за поточні тести шару БД.
