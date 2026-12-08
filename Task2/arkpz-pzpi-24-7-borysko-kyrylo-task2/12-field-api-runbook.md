# Огляди, приватні фото та проблеми: реалізація і запуск

Поточна редакція 0.6 додає A45/A46 без зміни цих 18 операцій. Разом 47 маршрутів; нижче збережено опис польового етапу 0.5. Команди/приклади синхронізації — [14-sync-api-runbook.md](14-sync-api-runbook.md).

Редакція 0.5. Додано A27–A44 (18 операцій); разом працюють 45 із 47 операцій. A45/A46, LLM, автоматична аналітика й адміністрування №3 ще відсутні. 15 таблиць, усі 156 полів та початкова міграція збережені. Уточнення контрактів/атомарності — [11-field-stage-decisions.md](11-field-stage-decisions.md); початковий контракт — [04-api-draft.md](04-api-draft.md).

## Файли реалізації

| Файл | Призначення |
|---|---|
| `src/pasture_db/field_schemas.py` | Pydantic DTO, незмінність автора/цілі/часу, дозволені поля/переліки |
| `src/pasture_db/field_services.py` | Права автора/admin, версії, повтори, зв'язки оглядів і проблем, фото |
| `src/pasture_db/field_repositories.py` | Пагінація з межами господарства та атомарне додавання коментаря |
| `src/pasture_db/photo_storage.py` | Перевірка JPEG/PNG, приватні безпечні шляхи, атомарна публікація файла |
| `src/pasture_db/api/field_routes.py` | A27–A44 та їх OpenAPI |
| `src/pasture_db/field_demo.py` | Синтетичний наскрізний мережевий сценарій без друку секретів |
| `tests/test_field_api.py`, `tests/test_photo_storage.py` | PostgreSQL/HTTP, права, повтори, помилки, відкат, обмеження файлів |

Також доповнено app.py (маршрути/межа сирого тіла), web_config.py, repositories.py (note події та явний серверний час), .env.example, залежності, наявні OpenAPI/HTTPS-тести та документацію. ORM-моделі й міграції не змінені. До залежностей додано Pillow 12.3.0; код бібліотеки і бінарні зображення не копіюються в Git. Тестові фото генеруються лише у пам'яті/тимчасовому каталозі.

## Нові маршрути та права

Префікс кожного маршруту — `/api/v1/farms/{farm_id}`; UserBearer, чинний користувач і членство обов'язкові.

| ID | Метод/шлях | Дія |
|---|---|---|
| A27 | GET `/inspections` | Список, pasture_id/water_point_id, підписаний курсор |
| A28 | POST `/inspections` | Створення учасником; author_id встановлює сервер |
| A29 | GET `/inspections/{i}` | Читання учасником |
| A30 | PATCH `/inspections/{i}` | Автор/admin; If-Match, result/comment/GPS |
| A31 | DELETE `/inspections/{i}` | Автор/admin; If-Match, tombstone огляду й фото разом |
| A32 | GET `/inspections/{i}/photos` | Метадані доступних фото, курсор |
| A33 | POST `/inspections/{i}/photos` | Автор огляду/admin; створення pending-метаданих |
| A34 | GET `/photos/{ph}` | Метадані без storage_key |
| A35 | PUT `/photos/{ph}/content` | Автор огляду/фото або admin; незмінні сирі JPEG/PNG, без If-Match |
| A36 | GET `/photos/{ph}/content` | Учасник; тільки ready та невилучений огляд/фото |
| A37 | DELETE `/photos/{ph}` | Автор огляду/фото або admin; If-Match, логічне вилучення |
| A38 | GET `/issues` | status та одна з цілей pasture_id/water_point_id/station_id, курсор |
| A39 | POST `/issues` | Учасник; ручна проблема й created-подія атомарно |
| A40 | GET `/issues/{is}` | Читання учасником |
| A41 | PATCH `/issues/{is}` | If-Match; статус — учасник, текст — автор/admin; подія атомарна |
| A42 | DELETE `/issues/{is}` | Автор/admin; If-Match, архівування |
| A43 | GET `/issues/{is}/events` | Незмінна історія станів/коментарів, курсор |
| A44 | POST `/issues/{is}/events` | Учасник; If-Match, коментар із UUID, збільшення версії проблеми |

Список читає лише активні записи. Порядок і прив'язка курсорів описані в №11. Перед записом farms блокується, активність/членство повторно перевіряються; завантаження й видалення не можуть відновити вилучене фото. У REST немає прямого user_id/author_id чи server storage path із JSON.

## Приклади контрактів

UUID `P`, `W`, `I`, `PH`, `IS`, `EV` нижче — позначення: у справжніх запитах замінюйте їх UUID. Усі JSON — UTF-8. Повні схеми/статуси доступні в Swagger `/docs` та `/openapi.json`.

POST `/inspections`:

```json
{"id":"I","pasture_id":"P","water_point_id":"W","occurred_at":"2026-12-02T08:00:00Z","result":"attention","comment":"Перевірити кріплення","latitude":"49.000000","longitude":"36.000000"}
```

201: об'єкт містить id/farm_id, author_id чинного користувача, result, UTC-час і координати, version=1, created_at/updated_at, deleted_at=null; ETag `"1"`. Тотожний повтор доступного автору UUID — 200, інший вміст — 409. PATCH із `If-Match: "1"` та `{"result":"ok","comment":"Перевірено"}` → 200, version=2, ETag `"2"`. Повтор старого PATCH → 412; без If-Match → 428. Об'єкт, автор і occurred_at незмінні. Однобічний GPS/null → 422. Окремий статус не вводиться: result є узгодженим результатом огляду, виконавець — author_id.

POST `/inspections/I/photos`:

```json
{"id":"PH","mime_type":"image/png","size_bytes":1024,"sha256":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef","captured_at":null}
```

Хеш/розмір у прикладі умовні: обчислюйте їх від реальних байтів після очищення GPS-EXIF. 201: метадані з upload_state=pending/version=1; без storage_key. PUT `/photos/PH/content` із `Content-Type: image/png` і сирими байтами (не JSON/multipart) → 200, upload_state=ready/version=2. Тотожний PUT → 200 без нової версії/ревізії. GET `/photos/PH/content` → ті самі перевірені байти, image/png, `Cache-Control: private, no-store`, nosniff; публічного static-шляху немає.

Ліміт файла/size_bytes — 10 MiB; JSON лишається до 1 MiB. Формат перевіряється whitelist, `verify()` і повним `load()` за [документацією Pillow](https://pillow.readthedocs.io/en/stable/reference/Image.html). Лише статичний JPEG/PNG до 20 млн пікселів; GPS-EXIF, зіпсовані/обрізані файли й анімація відхиляються. Байти після хешування не перекодовуються.

POST `/issues`:

```json
{"id":"IS","water_point_id":"W","inspection_id":"I","title":"Пошкоджене кріплення","description":"Потрібен ремонт","opened_at":"2026-12-02T08:00:00Z"}
```

201: source=manual/status=open/reported_by=чинний користувач/version=1/resolved_at=null та created-подія. Рівно одна ціль; для water_point_id не передавайте додатково pasture_id. Огляд має відповідати цілі; оглядів станцій у цій моделі немає.

PATCH `/issues/IS` із `If-Match: "1"`:

```json
{"status":"resolved","note":"Кріплення відремонтовано"}
```

200: status=resolved, version=2, серверний resolved_at; у history додається status_changed з old_status=open/new_status=resolved і note. open → in_progress/resolved, in_progress → open/resolved, resolved → open. Повторне відкриття очищує resolved_at. Неприпустимий перехід — 422 без нової події/версії.

POST `/issues/IS/events` із `If-Match: "2"`:

```json
{"id":"EV","note":"Результат перевірено"}
```

201: event_kind=commented, actor_id поточного користувача, old_status=new_status, issue_version=3. Тотожний повтор — 200 без збільшення версії; інший note/actor цього UUID — 409. GET `/issues/IS/events` повертає `{items:[...],next_cursor:null}` з created/status_changed/commented. PATCH note без зміни status відхиляється; для окремої примітки використовуйте A44.

## Помилки й атомарність

| HTTP | Приклад error.code | Значення |
|---|---|---|
| 400 | INVALID_CURSOR | Курсор підмінено/перенесено до іншого батька або змішано з фільтрами |
| 401 | AUTH_REQUIRED / INVALID_CREDENTIALS | Немає чинного UserBearer |
| 403 | FORBIDDEN | Недостатнє право автора/admin |
| 404 | NOT_FOUND | Чуже господарство, чужий UUID, невідомий чи вилучений запис |
| 409 | RESOURCE_CONFLICT / PHOTO_CONTENT_CONFLICT / PHOTO_NOT_READY | Інший вміст UUID/хеш, вилучене фото під час PUT, або файл pending |
| 412 / 428 | VERSION_CONFLICT / VERSION_REQUIRED | Застарілий або відсутній If-Match |
| 413 | PAYLOAD_TOO_LARGE | Понад 10 MiB фото або понад 1 MiB JSON |
| 415 | UNSUPPORTED_MEDIA_TYPE / PHOTO_MIME_MISMATCH | Непідтримуваний або підмінений MIME |
| 422 | VALIDATION_ERROR / PHOTO_INVALID_IMAGE / PHOTO_GPS_METADATA / PHOTO_IMAGE_LIMIT | Поля, зв'язок, час, перехід, формат, EXIF або декодування |
| 503 | PHOTO_STORAGE_UNAVAILABLE / STORAGE_UNAVAILABLE | Недоступний/пошкоджений файл або помилка БД |

Кожна помилка містить request_id; секретів/SQL/приватних шляхів у відповіді немає. Збої перевірки/запису/commit лишають метадані pending, не ready. Тимчасовий файл спочатку записується цілком, fsync, потім os.replace в тому самому каталозі; після цього — commit ready. Немає розподіленої транзакції БД/ФС: після аварії чи rollback може лишитися приватний завершений файл, який не видається для pending; повтор завершує його без дубля. Логічні DELETE зберігають файли до окремої політики ретенції. Гарантія аварії живлення залежить також від ОС/ФС, її тести не імітують.

## PowerShell: встановлення і запуск

Зупиніть попередній власний Uvicorn через Ctrl+C, щоб він підхопив нові модулі/залежності. PostgreSQL/ролі та btree_gist залишаються за [08-database-runbook.md](08-database-runbook.md), HTTPS — за [10-api-runbook.md](10-api-runbook.md). Нової міграції немає.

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
$env:API_SECRET_KEY = & .\.venv\Scripts\python.exe -c 'import secrets; print(secrets.token_urlsafe(48))'
$env:PHOTO_STORAGE_ROOT = Join-Path $env:LOCALAPPDATA 'PastureLab\photos'
New-Item -ItemType Directory -Force -Path $env:PHOTO_STORAGE_ROOT | Out-Null
# Для власного нового каталогу: доступ лише поточному користувачу сервера.
$serverIdentity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
icacls $env:PHOTO_STORAGE_ROOT /inheritance:r /grant:r "${serverIdentity}:(OI)(CI)F"
$env:ALLOW_INSECURE_HTTP = '1' # Тільки локальний loopback-приклад.
.\.venv\Scripts\python.exe -m uvicorn pasture_db.app:create_app --factory --host 127.0.0.1 --port 8000 --no-proxy-headers
```

API_SECRET_KEY можна лишити чинним із приватного оточення/.env; генерація нового анулює попередні JWT/курсори. PHOTO_STORAGE_ROOT має бути абсолютним. Значення за замовчуванням — локальний photos/ у цьому Task2, ігнорований Git; інші каталоги всередині репозиторію відхиляються конфігурацією. У новому терміналі сервера вказуйте той самий корінь, щоб існуючі ready-фото були доступні. Не переносіть/не видаляйте сховище при перезапуску.

Для HTTPS замість останніх двох рядків використовуйте ALLOW_INSECURE_HTTP=0 і Uvicorn із власними `--ssl-certfile`/`--ssl-keyfile` за №10. Перевірка сертифіката клієнтом обов'язкова.

## PowerShell: наскрізний приклад у терміналі 2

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

## PowerShell: перевірки

Тільки окрема PostgreSQL `pasture_test`, яка відрізняється від основної та дозволена до скидання міграційними тестами. Її створення/права — за №08. Тестові фото використовують tmp_path поза Git, не runtime-сховище.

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

Фактичний результат запуску наведено у README. Перевірки включають усі попередні тести; OpenAPI очікує збережені 27 та нові 18 операцій. HTTPS-тест виконує новий сценарій із перевіреним CA, потім паралельно надсилає PUT/DELETE фото двома HTTP-запитами та перевіряє недоступність вилученого файла. Реальне переривання живлення, повний Android-клієнт і промислова політика очищення не перевірялись.
