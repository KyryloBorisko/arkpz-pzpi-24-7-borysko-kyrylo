# Налаштування, запуск, демонстрація та обслуговування

Команди виконувати з каталогу Task3/arkpz-pzpi-24-7-borysko-kyrylo-task3. Постійний локальний стенд: pasture-lab3-dev, PostgreSQL 127.0.0.1:5434/pasture_lab3, FastAPI 127.0.0.1:8003. Не створювати повторно наявний контейнер/volume та не змінювати credentials. Тести — тільки нова тимчасова PostgreSQL; зовнішня LLM лише за явною дією користувача.

## Встановлення та початковий оператор

### Встановлення — Windows PowerShell

Потрібні Python 3.11+ (локальний стенд використовує 3.13), PostgreSQL 16 або Docker
Desktop, а для pg_dump/pg_restore — відповідні PostgreSQL client tools чи довірений
Docker-сервер. Команди виконувати з каталогу цього проєкту:

```powershell
$env:PYTHONUTF8 = '1'
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -c ../../Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/requirements-tested.txt -e ../../Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2 -e '.[test]'
.\.venv\Scripts\python.exe -m pasture_lab3.cli check-core
.\.venv\Scripts\python.exe -m pip check
```

### Первинний оператор і відклик

Локальна CLI довіряє обліковому запису ОС, який уже має налаштований доступ до БД. Вона не є публічною реєстрацією або HTTP-адмініструванням.

```powershell
.\.venv\Scripts\python.exe -m pasture_lab3.cli bootstrap-operator --email operator@example.invalid --display-name 'Навчальний оператор'
# Пароль двічі вводиться приватно; він не передається аргументом.

# Якщо користувач уже існує, пароль не змінюється:
.\.venv\Scripts\python.exe -m pasture_lab3.cli bootstrap-operator --email operator@example.invalid --existing-user

.\.venv\Scripts\python.exe -m pasture_lab3.cli revoke-tokens --operator-email operator@example.invalid --user-email worker@example.invalid
```

Перший bootstrap створює користувача за потреби, роль і подію аудиту однією транзакцією. Повтор для того самого оператора ідемпотентний. Створення другого оператора через bootstrap заборонене. Користувач operator не отримує автоматичного членства чи ролі admin у господарствах; управління членством описано в адміністративній специфікації. Немає вбудованих паролів або тестових облікових записів у робочій БД.

Task2 видає JWT із секундним `iat`. Task3 перевіряє підпис/користувача та порівнює `iat >= token_cutoff`. Відклик встановлює `token_cutoff = max(previous, поточна_секунда + 1)`, збільшує security_version і відкликає збережені вебсесії атомарно з аудитом. Токен із тієї самої секунди відкликано теж: новий вхід через незмінний A01 слід виконати після відсічки, зазвичай до однієї секунди. Пароль не потрібно змінювати. Уже розпочаті запити/транзакції не скасовуються; наступні запити перевіряють стан із БД. Зміна claims або дублювання A01 не застосовувалися.

## Приватна конфігурація, запуск і зупинка

### Локальна .env: порядок першого налаштування

Створено ігноровану `.env` на основі `.env.example`: `127.0.0.1:5434/pasture_lab3`, локальні ALLOW_INSECURE_HTTP=1, LLM_PROVIDER=disabled, LLM_ALLOW_EXTERNAL=0. Секрети **не вигадані й не згенеровані**. Початковий файл містить порожній API_SECRET_KEY; пароль PostgreSQL не записаний наперед.

1. Не повторювати docker run, bootstrap, reset або зміну пароля на сервері. Існує pasture-lab3-dev, оператор уже створений.
2. Перевірити у приватній `.env` роль БД та шляхи PHOTO_STORAGE_ROOT/OPS_ROOT: вказати фактичні шляхи попереднього стенду, якщо вони відрізняються від прикладу. Поточне непорожнє середовище термінала має пріоритет і може надати наявні значення.
3. Якщо старий FastAPI запущений вручну й займає8003, зупинити **тільки його** через Ctrl+C у власній консолі. Launcher не захоплює невідомі процеси.
4. Запустити start-dev. Якщо чинних PGPASSWORD/URL-пароля та API_SECRET_KEY немає, getpass одноразово запитає їх без echo. Ввести **існуючі** значення попереднього запуску; не новий пароль і не довільний інший ключ.
5. Значення зберігаються у приватній `.env` з обмеженим ACL. Доступні в терміналі реквізити використовуються, готові непорожні секрети не регенеруються. Для виправлення локально введеного значення можна явно запустити `start-dev.ps1 -Configure`; це не змінює пароль у PostgreSQL.

Секрети з `$`, лапками чи зворотними слешами зберігає python-dotenv, без виконання shell. Читання `.env` буквальне (interpolate=False), від конкретного каталогу Task3, незалежно від cwd. Непорожнє середовище має пріоритет; порожні змінні доповнюються з файла. Завдяки configured_url конфігурацію завантажують застосунок, online Alembic і CLI. Не редагуються файли Task2.

### Запуск і зупинка — PowerShell

```powershell
Set-Location 'C:\Users\Кирилл\Desktop\arkpz-pzpi-24-7-borysko-kyrylo\Task3\arkpz-pzpi-24-7-borysko-kyrylo-task3'
.\scripts\start-dev.ps1
# Вхід: http://127.0.0.1:8003/login
# Предметні сторінки: /map, /stations, /inspections (потрібне членство).
.\scripts\stop-dev.ps1
```

Start використовує **лише існуючий pasture-lab3-dev**, за потреби запускає його без пересоздання, перевіряє5434/pg_isready, виконує read-only SELECT1 і перевірку head0005. Не накочує міграції автоматично, не очищує БД. FastAPI запускається на127.0.0.1:8003 без access log і reload; явно задані LLM-параметри зберігаються; за відсутності конфігурації діють disabled/0.

У `.local-checks/dev-process.json` зберігаються реальний PID Python та випадковий instance ID. Stop перевіряє командний рядок/instance через CIM і завершує тільки власний dev-процес. Вручну запущений сервер або процес із повторно використаним PID не зупиняється. Контейнер, volume й дані не видаляються; PostgreSQL залишається працювати. Інші проєкти не зупиняються.

Технічні журнали — `.local-checks/dev.stdout.log`/`dev.stderr.log`, секрети не друкуються. Зміна credentials, відновлення БД та зовнішній LLM не є частиною автоматичного запуску.

### Виправлення OSM403 на /map

Перевірено офіційну політику: https://operations.osmfoundation.org/policies/tiles/ . Попередній HTTP Referrer-Policy:same-origin прибирав Referer із зовнішніх запитів тайлів, що суперечить вимозі для браузерів.

Тільки для /map HTTP-заголовок, HTML-meta та опція Leaflet referrerPolicy узгоджені як strict-origin-when-cross-origin. Передається лише справжній origin, без приватного шляху/query. Інші сторінки залишили same-origin; cookie/HTTPS/CSRF/CSP/no-store для приватного HTML не змінені.

Використано саме https://tile.openstreetmap.org/{z}/{x}/{y}.png та видиму атрибуцію © учасники OpenStreetMap із посиланням copyright. Запити виконує браузер напряму зі штатним User-Agent і звичайним HTTP-кешем провайдера. Немає проксі, підміни Referer/User-Agent, cache-busting, примусових no-cache заголовків, prefetch або платних API. no-store відповіді нашого HTML не переноситься у заголовки запитів зображень тайлів.

При tileerror зберігаються маркери, показується українське повідомлення й автоматично розкривається резервна таблиця map-objects. За штатної роботи таблиця згорнута, постійного повідомлення 403 немає; її можна розкрити вручну. Без JavaScript серверна таблиця відкрита.

Після зміни конфігурації перезапустіть тільки FastAPI Task3 та оновіть /map. Мережеві/IP-обмеження провайдера не обходяться; за недоступності карти використовуйте резервну таблицю.

## Демонстраційне господарство

Відтворювана **довірена локальна CLI**, не нова функція REST або вебреєстрації. Працює через наявні bootstrap/repository та сервіси. Схема незмінна:26 таблиць/283 поля, head0005; 91 REST-операція збережена. Постійний стенд автоматично не заповнювався.

### Запуск користувачем на наявному стенді

Потрібні готова приватна `.env`, існуючий `pasture-lab3-dev`, PostgreSQL127.0.0.1:5434/pasture_lab3 і чинний системний оператор. Немає docker run, reset, DROP, зміни існуючих паролів, токенів або створення нового оператора. FastAPI може працювати під час заповнення; HTTP-сервер для CLI не обов’язковий.

```powershell
Set-Location 'C:\Users\Кирилл\Desktop\arkpz-pzpi-24-7-borysko-kyrylo\Task3\arkpz-pzpi-24-7-borysko-kyrylo-task3'
# Замінити адресу на фактичну адресу вже створеного системного оператора.
.\scripts\seed-demo.ps1 -OperatorEmail 'operator@example.invalid'
```

Альтернативно, з того самого каталогу:

```powershell
.\.venv\Scripts\python.exe -m pasture_lab3.demo_seed --operator-email operator@example.invalid
```

Для **нових** admin@example.invalid і worker@example.invalid getpass приховано запитає пароль та підтвердження (12–1024 символи). Паролі не передаються аргументами, не генеруються й не виводяться, у БД зберігаються штатні Argon2id-хеші. Якщо активний обліковий запис уже існує, пароль не запитується і не змінюється; входити треба з його попереднім паролем. Облікові записи неактивних користувачів автоматично не активуються.

OperatorEmail — ідентичність чинного оператора для довіреної CLI з приватним доступом до БД. Це аналог існуючого локального B0/bootstrap, а не переданий браузером user_id. Тимчасовий JWT для наявного сервісного guard живе лише в пам’яті процесу й не друкується. Веб/API-авторизація не змінена. Сценарій **не надає оператору членство**. Якщо оператор сам має одну з двох демонстраційних адрес, застосовується штатна заборона самопідвищення: потрібна інша чинна операторська ідентичність; обхід не реалізовано. Інший наявний системний оператор також не використовується як демо-worker/admin: скрипт відмовить без зміни його системних прав.

CLI додатково дозволяє тільки локальну pasture_lab3 на5434. Тести викликають внутрішню функцію лише на окремій pasture_lab3_test. Заборонена pasture; БД/контейнер не створюються й не очищуються.

### Дані та походження результатів

- Господарство «Зелений луг»; пасовища «Північне», «Центральне», «Південне» (3); «Північна поїлка» й «Поїлка біля струмка» (2).
- Три активні станції «Північна», «Біля поїлки», «Південна» з різними Ed25519-ключами. Синтетичні координати поблизу49.98°N,36.12°E — лише навчальний приклад, не дані реального власника.
- «Північна» біля першої поїлки: свіжі рівень води62%, вологість42%, температура22°C у межах типових демонстраційних порогів.
- «Біля поїлки»: свіжі дані, вода плавно спадає протягом7 діб до низького значення; вологість30%, температура25°C. Тенденцію, WARNING і пріоритет обчислюють AnalyticsService/PlanningService, не seed-код.
- «Південна»: останні дані не молодші3 годин. Станція історично була біля першої поїлки, а за4 години до початкового UTC-вікна перенесена на південне пасовище. Вода записана **лише в історичному розміщенні біля поїлки**; нове розміщення має застарілі вологість/температуру. Це зберігає правило штатного приймання «вода потребує поїлки».
- Три ручні синтетичні проблеми: слабкий приплив, перевірка клапана та відсутність свіжих даних після перенесення. Три завершені польові огляди з автором-worker, UTC, координатами й результатом; вони явно підписані як синтетичні.

Вимірювання підписуються збереженими приватними ключами симулятора та проходять **TelemetryService.accept/RelayBatch** від імені чинного farm admin: перевіряються підписи, інтервали історичного розміщення й ідемпотентність. Прямого SQL-вставлення неперевірених measurement немає; received_at виставляє штатний PostgreSQL-шлях, він не підміняє measured_at. Приватні ключі/токени не потрапляють у farm_changes чи вивід CLI.

Для всіх п’яти об’єктів (3 пасовища,2 поїлки) створюються наявні аналізи трьох величин, потім штатний план зі знімком налаштувань. Балів або станів вручну немає. Поля поїлки не агрегуються довільно на батьківське пасовище: для непокритих об’єктів/величин закономірний NO_DATA, а не вигадана норма. У стандартних налаштуваннях поїлка з низькою водою отримує CRITICAL; бонус двох її проблем нараховується лише один раз штатними правилами.

Існуючі змінені пороги господарства зберігаються. Якщо користувач змінить налаштування, стани та пріоритети можуть закономірно відрізнятися — сценарій не підганяє результати під очікуваний бал. Зовнішня LLM не викликається.

### Повторний запуск і приватний стан

UUID стабільні через uuid5. Створення/зміни проходять FarmRepository (довірений B0), AdminService, CatalogService, FieldService. Одна транзакція з існуючим advisory guard: помилка відкочує зміни БД. Існуючі назви/поля, паролі, видані токени та ручні стани не переписуються; деактивовані/архівні конфлікти не відновлюються автоматично.

UTC-вікно округлене до10 хвилин; остання свіжа точка на хвилину раніше, тому при стандартному freshness60 хв вона залишається свіжою. Історія — сітка3 години за останні7 діб плюс свіжа точка; для «Південної» — тільки застарілі точки. ID, boot/sample_seq, час, значення та підпис однієї точки відтворювані. Повтор у тому самому вікні дає accepted=0 і duplicates без дублювання. Наступне вікно **додає нові** часові точки, не видаляє попередні. Спад води прив’язаний до початкового часу симулятора, тому старі підписані значення не перераховуються; при багатотижневому безперервному використанні тенденція може природно сповільнюватися біля нижньої межі.

Завершені огляди й ручні проблеми мають стабільні UUID/початкові дати. План повторно використовується за тим самим farm revision і версіями параметрів; нові точки/зміни параметрів створюють новий історичний план, а не дубль попереднього.

Ключі та початковий час симулятора зберігаються приватно в:

`<OPS_ROOT>/demo-simulator/green-meadow-v1.json`

Каталог обов’язково поза Git, файли мають приватні ACL; паролів користувачів там немає. Файл не перезаписується. Збережіть його разом із власними приватними матеріалами стенду: якщо він втрачений, але станції вже існують, скрипт зупиняється, **не замінює їх ключі** й не підробляє нові підписи. Відкат БД не видаляє створений приватний файл, щоб наступна спроба повторно використала ті самі ключі.

Інше господарство з назвою «Зелений луг» та іншим UUID не привласнюється: сценарій зупиниться без створення дубля. Так само не переписуються вручну змінені ролі, архівні записи, відкликані ключі та змінені розміщення. Безпечна діагностика не друкує credentials/SQL.

### Вхід і показ у браузері

1. Після успішного CLI відкрити `http://127.0.0.1:8003/login`; вийти з поточної сесії оператора, якщо потрібно.
2. Вхід `admin@example.invalid` із власним введеним (або попереднім існуючим) паролем. Обрати «Зелений луг». Доступні карта, станції, огляди та адміністративні вкладки свого господарства. Глобальне керування обліковими записами не надається.
3. Для перевірки worker вийти й увійти як `worker@example.invalid`: карта/станції/огляди й реєстрація власних оглядів/проблем; адміністративний розділ заборонений.
4. Старий оператор зберігає свої credentials/системні права, але не отримує автоматичного доступу до приватних сторінок «Зеленого лугу».

Назва застосунку в усіх шаблонах — **Pasture Monitor**, решта підписів українською. Бокові пункти й вихід використовують один SVG-стиль. На широких екранах у main-content прибрано вертикальне margin:auto: зміст починається згори з попередніми відступами. Центрування входу й окремої сторінки помилки збережено. Дизайн-система/кольори не змінені. Для застосування оформлення достатньо оновити сторінку; за потреби перезапустити тільки власний Task3 звичними start/stop-скриптами.

## Аналітика та плани: синтетичні HTTP-сценарії

### Відтворювана демонстрація — PowerShell

Виконувати з Task3. Використати **наявні приватні** DATABASE_URL/PGPASSWORD/API_SECRET_KEY/PHOTO_STORAGE_ROOT свого навчального pasture_lab3. Не створювати нові ключі чи паролі поверх існуючої конфігурації. Конкретний сервер/порт перевірити перед міграцією; pasture заборонена захистом конфігурації.

```powershell
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m pasture_lab3.cli check-core
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
$env:MIGRATION_DATABASE_URL = $env:DATABASE_URL
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
$env:ALLOW_INSECURE_HTTP = '1'
.\.venv\Scripts\python.exe -m uvicorn pasture_lab3.app:create_app --factory --host 127.0.0.1 --port 8003
```

Після оновлення коду перезапустити попередній Uvicorn. У другому PowerShell із тією самою приватною DB-конфігурацією:

```powershell
Set-Location 'C:\Users\Кирилл\Desktop\arkpz-pzpi-24-7-borysko-kyrylo\Task3\arkpz-pzpi-24-7-borysko-kyrylo-task3'
.\.venv\Scripts\python.exe -m pasture_lab3.analytics.demo --base-url http://127.0.0.1:8003 --as-of ([DateTime]::UtcNow.ToString('o'))
(Invoke-WebRequest http://127.0.0.1:8003/openapi.json).StatusCode
```

Сценарій довірений локальний: щоразу створює нове синтетичне господарство, користувача .invalid із випадковим паролем у пам'яті, три пасовища, дві станції/розміщення, 19 точок трьох величин. Не очищує існуючі дані. Історичні synthetic measured_at/received_at задаються щодо фіксованого as_of через репозиторії/ORM у транзакціях із farm lock/W; Ed25519-підписи генеруються. Це підготовка даних, а не повторний end-to-end тест IoT-приймання. Вхід, читання/запис параметрів, запуск і повторне читання п'яти результатів виконуються HTTP. Очікувані стани: NORMAL, WARNING, WARNING, STALE, NO_DATA; добові counts 3/3/3/4/0, тижневі 5/5/5/4/0. Паролі/токени/приватні ключі не друкуються. Дозволено лише loopback HTTP/HTTPS; TLS-перевірка не вимикається. Фіксований as_of не може бути в майбутньому.

### PowerShell і синтетичний сценарій

Виконувати з Task3. Зберегти наявні приватні DATABASE_URL/PGPASSWORD/API_SECRET_KEY/PHOTO_STORAGE_ROOT навчальної pasture_lab3; не використовувати pasture і не змінювати секрети наявного стенда.

```powershell
Set-Location 'C:\Users\Кирилл\Desktop\arkpz-pzpi-24-7-borysko-kyrylo\Task3\arkpz-pzpi-24-7-borysko-kyrylo-task3'
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
$env:MIGRATION_DATABASE_URL = $env:DATABASE_URL
.\.venv\Scripts\python.exe -m pasture_lab3.cli check-core
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
$env:ALLOW_INSECURE_HTTP = '1'
.\.venv\Scripts\python.exe -m uvicorn pasture_lab3.app:create_app --factory --host 127.0.0.1 --port 8003
```

Перезапустити попередній Uvicorn. У другому PowerShell з тією самою приватною DB-конфігурацією й поточною директорією:

```powershell
.\.venv\Scripts\python.exe -m pasture_lab3.planning.demo --base-url http://127.0.0.1:8003 --as-of ([DateTime]::UtcNow.ToString('o'))
(Invoke-WebRequest http://127.0.0.1:8003/openapi.json).StatusCode
```

Сценарій щоразу додає нове синтетичне господарство, користувача .invalid із випадковим паролем у пам’яті, шість пасовищ, п’ять станцій/розміщень та 45 підписаних synthetic вимірювань. Дані готуються довірено локально через репозиторії/ORM із farm lock/W, отримання задається на 5 секунд після вимірювання для фіксованого історичного as_of. Це не end-to-end тест IoT-каналу. Дві проблеми створюються чинним HTTP API до аналізів, потім HTTP виконує 18 B03, B06, B08, повтор B08 і B09. Очікуваний порядок балів: **95 CRITICAL, 60 HIGH, 45 MEDIUM, 40 MEDIUM, 20 LOW, 0 NONE**; повтор — 200 і незмінний snapshot. Секрети/ключі не друкуються, наявні дані не очищуються. Дозволено лише loopback HTTP/HTTPS, TLS-перевірка не вимикається.

Для оперативної демонстрації замість фіксованої дати можна передати актуальний UTC `--as-of`, сформований перед запуском; значення не може бути в майбутньому. Історична дата показує відтворюваність оцінки на заданий момент, не актуальний стан ферми сьогодні.

## LLM: локальний Mock та конфігурація

### Конфігурація та безпечний запуск

`.env.example` не містить реальних секретів. Типові значення:

```text
LLM_PROVIDER=disabled
LLM_MODEL=configured-model
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=
LLM_TIMEOUT_SECONDS=15
LLM_ALLOW_EXTERNAL=0
LLM_ALLOW_LOCAL_HTTP=0
```

Для звичайної локальної демонстрації встановити LLM_PROVIDER=mock або лишити disabled. HTTP до провайдера дозволено лише на loopback із LLM_ALLOW_LOCAL_HTTP=1; інакше HTTPS. URL не може містити credentials/query/fragment; redirects не виконуються, TLS-перевірка не вимикається, HTTPX trust_env=false. URL обирає довірений оператор через середовище, не користувач API. API-ключ SecretStr у пам’яті. Валідація конфігурації приховує вхідні значення у повідомленнях помилок.

Оновлення **лише навчального pasture_lab3**, із наявними приватними DATABASE_URL/PGPASSWORD/API_SECRET_KEY/PHOTO_STORAGE_ROOT:

```powershell
Set-Location 'C:\Users\Кирилл\Desktop\arkpz-pzpi-24-7-borysko-kyrylo\Task3\arkpz-pzpi-24-7-borysko-kyrylo-task3'
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
$env:MIGRATION_DATABASE_URL = $env:DATABASE_URL
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
$env:LLM_PROVIDER = 'mock'
$env:LLM_ALLOW_EXTERNAL = '0'
$env:ALLOW_INSECURE_HTTP = '1'
.\.venv\Scripts\python.exe -m uvicorn pasture_lab3.app:create_app --factory --host 127.0.0.1 --port 8003
```

Перезапустити попередній Uvicorn. Swagger — http://127.0.0.1:8003/docs, OpenAPI — /openapi.json.

#### Детермінована демонстрація без зовнішньої мережі

У каталозі Task3 з тією самою приватною DB-конфігурацією:

```powershell
.\.venv\Scripts\python.exe -m pasture_lab3.llm.demo --as-of ([DateTime]::UtcNow.ToString('o'))
```

Це **локальний TestClient/ASGI**, окремий запущений Uvicorn не потрібен. Створює новий синтетичний стенд попереднього planning.demo, а потім п’ять генерацій: valid_mock uk, valid_mock en, fabricated → EVIDENCE_MISMATCH, error → PROVIDER_ERROR, disabled → LLM_DISABLED. Перевіряє B12/повтори, незмінність початкового плану й вимірювань, бали95/60/45/40/20/0. Виводить mode=MOCK_ONLY_ASGI_NO_EXTERNAL_LLM, статуси та приклад рекомендацій, не секрети. Існуючі дані не очищує. Дата — історичний момент оцінки телеметрії, не поточна свіжість сьогодні.

#### Реальний провайдер — лише окремий явний запуск користувачем

Цей сценарій **не виконувався агентом**. Потрібні дозволений користувачем провайдер/витрати, його URL/сумісна модель та приватний LLM_API_KEY. Налаштувати у власному PowerShell LLM_PROVIDER=openai-compatible, LLM_BASE_URL, LLM_MODEL, LLM_API_KEY, LLM_ALLOW_EXTERNAL=1, після чого перезапустити сервер. Не друкувати ключ і не додавати його в Git. Потім авторизований admin може явно викликати B11:

```powershell
# $farmId, $planId та $userToken — власні приватні значення для наявного плану.
$llmBody = @{ id = [Guid]::NewGuid().ToString(); language = 'uk'; allow_external = $true } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8003/api/v1/farms/$farmId/inspection-plans/$planId/llm-generations" -Headers @{ Authorization = "Bearer $userToken" } -ContentType 'application/json' -Body $llmBody
```

Без обох дозволів (середовище **та** allow_external=true конкретного B11) мережевого виклику немає. Уже збережений UUID повертає попередній fallback, тому для свідомої нової спроби потрібен новий UUID і вільний ліміт.

## OpenRouter: ручний безкоштовний запит і діагностика

Використовується наявний OpenAI-compatible адаптер, не окремий провайдер `openrouter`.
Наведені нижче параметри користувач самостійно змінює у приватній `.env` Task3:

```dotenv
LLM_PROVIDER=openai-compatible
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_MODEL=openrouter/free
LLM_TIMEOUT_SECONDS=60
LLM_ALLOW_EXTERNAL=1
```

`LLM_API_KEY` заповнити локально власним ключем, без чату, Git, скриншотів або журналів.
Інші credentials та параметри БД не змінювати. Значення процесного середовища мають
пріоритет над `.env`: прибрати застарілі LLM-перевизначення у власному терміналі, якщо вони є.
Не друкувати `LLM_API_KEY` чи весь вміст `.env`.

### Демонстрація

1. Перезапустити лише Task3 після редагування `.env`:

   ```powershell
   .\scripts\stop-dev.ps1
   .\scripts\start-dev.ps1
   ```

   Якщо сервер запускався вручну, завершити його у власній консолі; launcher не
   зупиняє невідомі процеси. Він більше не перезаписує явно задані LLM-параметри.
   Для відсутніх параметрів збережено `disabled` / `0`.

2. Увійти адміністратором господарства, відкрити «Огляди», вибрати або сформувати
   збережений план. Відкриття сторінки й формування плану не викликають LLM.
3. Позначити «Дозволяю цей ручний запит реальної LLM…» та натиснути
   «Отримати доповнення або резервний текст». Без checkbox зовнішнього запиту немає.
   Ключ не передається браузеру. Повторне завантаження GET також не викликає LLM.
4. Перевірити результат: «Доповнення реальної LLM» означає успішну локальну перевірку
   відповіді, а не лише HTTP 200 провайдера. Показано статус, модель та час генерації.
   Для відповіді з полем `model` збережено фактичну модель у наявному полі БД;
   запитаний `openrouter/free` залишається в технічних метаданих перевірки.
   Якщо модель відповіді не повідомлена, інтерфейс показує налаштування запиту.
5. Помилка, обмеження OpenRouter, timeout, відсутній ключ або недопустимі докази
   дають явно позначений fallback. Mock має окрему позначку. Вони не підтверджують
   успіх реальної LLM. Код перевірки доступний у технічних деталях доповнення.
   Початкові вимірювання, порядок, бали й пріоритети плану не змінюються.
6. Після демонстрації встановити `LLM_ALLOW_EXTERNAL=0` і перезапустити Task3.

Ліміти не змінено: 3 генерації на план/годину, 20 на господарство/годину,
мінімальний інтервал 10 секунд. Повтор тієї самої форми з UUID запиту ідемпотентний;
нове відкриття форми дає новий UUID. При 429 зачекати, не вимикати обмеження.
Під час очікування провайдера транзакція PostgreSQL закрита.

### Сумісність та обмеження

Офіційний [Chat Completions контракт](https://openrouter.ai/docs/api/reference/overview)
підтримує Bearer-авторизацію, `/chat/completions`, structured output та `max_tokens`.
Для OpenRouter передається `response_format.type=json_schema`, сувора Pydantic-схема
та `provider.require_parameters=true`: непідтримувані параметри не мають мовчки ігноруватися.
Адаптер використовує `max_tokens` для OpenRouter; інші сумісні сервери зберігають
попередній параметр. Додаткові HTTP-Referer/title заголовки необов'язкові.

[openrouter/free](https://openrouter.ai/openrouter/free) обирає безкоштовну модель;
конкретна модель та доступність можуть змінюватися. Для `openrouter.ai` конфігурація
навчального прототипу дозволяє лише `openrouter/free`, без переходу на платні моделі
або автоматичних повторів. JSON mode не замінює сувору перевірку Pydantic, доказів,
обов'язкових попереджень та дозволених дій. Вільне перефразування поза чинним
контрактом відхиляється; fallback у такому випадку є коректною поведінкою.

Автоматичні тести використовують лише `httpx.MockTransport` та тимчасову PostgreSQL.
Вони не є перевіркою реального OpenRouter. Реальна генерація виконується виключно
користувачем за наведеним сценарієм. Структура БД та REST-контракти не змінені.

### Діагностика PROVIDER_INVALID_RESPONSE

PROVIDER_INVALID_RESPONSE означає відхилення структури, завершення або вмісту відповіді. Точну причину надає безпечне поле provider_diagnostics у технічних деталях доповнення.

Тепер у «Технічних даних доповнення» показано `provider_diagnostics`, збережений
у наявному JSONB `validation` без міграції. Це тільки фіксовані коди, числові
лічильники, нормалізований `finish_reason` та категорія `content_type`.
Не зберігаються content/reasoning, HTTP-заголовки, повідомлення помилки провайдера,
ключ або повний приватний контекст. Модель відповіді зберігається і при відмові,
якщо доступна та відповідає безпечному формату ідентифікатора.

| Причина (`reason`) | Значення / дія |
| --- | --- |
| OUTPUT_TOKEN_LIMIT | `finish_reason=length`; відповідь обрізана, не приймається навіть якщо її JSON розбирається. Перевірити completion_tokens та reasoning_tokens. |
| CONTENT_EMPTY | Відсутній або порожній message.content; reasoning не використовується як відповідь. |
| CONTENT_FILTER / MODEL_REFUSAL | Фільтрація або відмова моделі; fallback залишається. |
| TOOL_CALLS | Модель запросила інструмент; нічого не виконується. |
| CONTENT_JSON_INVALID | Некоректний JSON, дубль ключа або Markdown-обгортка; немає вгадування, обрізання тексту чи ремонту JSON. |
| CONTENT_NOT_TEXT / CONTENT_NOT_OBJECT | Непідтримуваний тип content або кореневого JSON. |
| CHOICES_NOT_ARRAY / CHOICES_COUNT_INVALID / MESSAGE_NOT_OBJECT | Некоректна структура Chat Completions. |
| FINISH_REASON_UNSUPPORTED / PROVIDER_FINISH_ERROR | Невідоме завершення або помилка генерації. |
| HTTP_ERROR | HTTP-помилка; показано тільки http_status (наприклад, 429), без тіла. |
| RESPONSE_BYTE_LIMIT / TRANSPORT_TIMEOUT / RESPONSE_DEADLINE | Обмеження розміру чи часу збережені. |

Для OpenRouter вихідний бюджет збільшено до 8192 токенів; відповідь і далі обмежена
65536 байтами. Частина бюджету може витрачатися на reasoning; збільшення не гарантує
успіх. Промпт явно задає два кореневі поля language/items, п'ять полів елемента,
джерело reference.item_id, точне копіювання дозволених фраз/UUID/попереджень,
заборону score/priority/метаданих та Markdown. Чинна локальна перевірка не послаблена.
JSON Schema підтримують не всі безкоштовні endpoints; free-router фільтрує їх
за можливостями. Якщо сумісного endpoint немає, зберігається fallback без платної
заміни й без автоматичних повторів.

Повторна ручна перевірка: перезапустити тільки Task3, не змінюючи `.env`; знову
відкрити «Огляди» для нової форми/UUID, позначити згоду та виконати один запит.
Повтор старої форми поверне старий результат без нової діагностики через
ідемпотентність. Дотримуватися чинного ліміту; при 429 зачекати. При fallback
переглянути reason, finish_reason, лічильники й модель у технічних деталях.
Для обговорення достатньо цих метаданих, без ключа чи повного контексту.

Джерела: [structured outputs](https://openrouter.ai/docs/guides/features/structured-outputs),
[free-router](https://openrouter.ai/docs/guides/routing/routers/free-router),
[формат завершення](https://openrouter.ai/docs/api/reference/overview).

## Адміністративна HTTP-демонстрація

### БД, запуск і демонстрація

Нові таблиці/колонки/міграції **не потрібні**: залишаються26 таблиць/283 поля, head **0005_lab3_llm**, попередні міграції незмінні. Reserved version-рядки — звичайні дані system_settings. Одночасні операції та CAS перевірені на PostgreSQL, а не SQLite.

Виконувати з Task3 з наявними приватними DATABASE_URL/PGPASSWORD/API_SECRET_KEY/PHOTO_STORAGE_ROOT навчального pasture_lab3:

```powershell
Set-Location 'C:\Users\Кирилл\Desktop\arkpz-pzpi-24-7-borysko-kyrylo\Task3\arkpz-pzpi-24-7-borysko-kyrylo-task3'
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
$env:MIGRATION_DATABASE_URL = $env:DATABASE_URL
.\.venv\Scripts\python.exe -m alembic current
# Якщо навчальний стенд ще не на head0005:
.\.venv\Scripts\python.exe -m alembic upgrade head
$env:LLM_PROVIDER = 'disabled'
$env:LLM_ALLOW_EXTERNAL = '0'
$env:ALLOW_INSECURE_HTTP = '1'
.\.venv\Scripts\python.exe -m uvicorn pasture_lab3.app:create_app --factory --host 127.0.0.1 --port 8003
```

Перезапустити старий Uvicorn. Swagger /docs, OpenAPI /openapi.json; мінімальна готовність http://127.0.0.1:8003/api/v1/health/ready. За межами loopback потрібен налаштований HTTPS, ALLOW_INSECURE_HTTP=0. Реальне мережеве TLS-розгортання цим модулем не налаштовувалося.

Якщо першого operator ще немає, використати локальний CLI bootstrap-operator, не створювати його анонімним API. Демонстрація використовує **чинного** operator, запитує пароль приватно через getpass:

```powershell
.\.venv\Scripts\python.exe -m pasture_lab3.admin.demo --operator-email operator@example.invalid
```

Це локальний TestClient/ASGI зі справжньою PostgreSQL; окремий Uvicorn не потрібен. Створює нове синтетичне господарство/адміністратора довіреним helper, далі HTTP створює користувача, додає worker через B24, змінює на admin через B23, демонструє CAS глобального параметра **зі збереженням його значення** (version/audit змінюються), створює станцію, видає/ротуює токен, відкликає ключ, скидає пароль, читає журнал і моніторинг. Секрети не виводяться, існуючі дані не очищуються; нові синтетичні записи залишаються. Зовнішня LLM примусово вимкнена.

Перевірки:

```powershell
.\scripts\test-postgres.ps1
.\.venv\Scripts\python.exe -m compileall -q src alembic tests
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pasture_lab3.cli check-core
```

Адміністративні сценарії тестуються лише на новому тимчасовому PostgreSQL; непорожня тестова БД не очищується.

Межі: глобальний guard підходить для невеликого прототипу й серіалізує адміністративні записи; немає адміністративного UI, MFA/зовнішньої доставки reset, тимчасової паузи/реактивації завершеної станції, key replacement зі стиранням історії, job workers, резервування/відновлення/імпорту/експорту/сертифікатів. Глобальні метрики не надають operator автоматичного доступу до farm API. Дані/права, змінені довіреним прямим SQL в обхід guard, виходять за підтримуваний протокол.

## Експлуатаційні CLI та ізольована демонстрація

### Конфігурація й PowerShell

Нові змінні у .env.example, без секретів:

```text
OPS_ROOT=C:/pasture-lab3-private/operations
OPS_PG_BIN=
OPS_PG_CONTAINER=
```

OPS_ROOT обов’язково поза Git; без нього старі API працюють, нові файлові операції дають503. Native pg_dump/pg_restore16 беруться з OPS_PG_BIN або PATH. Для довіреного Docker PostgreSQL можна задати OPS_PG_CONTAINER; адаптер перевіряє cluster system_identifier і database OID через pg_control_system/psql, щоб не працювати з однойменною чужою БД. Це потребує відповідних локальних PostgreSQL-прав; system operator HTTP не є автоматично PostgreSQL superuser. Повний backup потребує читання всіх таблиць.

На наявному навчальному pasture_lab3, зі збереженими приватними DB/API/photo змінними:

```powershell
Set-Location 'C:\Users\Кирилл\Desktop\arkpz-pzpi-24-7-borysko-kyrylo\Task3\arkpz-pzpi-24-7-borysko-kyrylo-task3'
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
$env:OPS_ROOT = 'C:/pasture-lab3-private/operations'
# Якщо клієнтські інструменти встановлені локально:
$env:OPS_PG_BIN = 'C:/Program Files/PostgreSQL/16/bin'
# Альтернатива для відповідного довіреного Docker-сервера:
# $env:OPS_PG_CONTAINER = 'pasture-lab3-dev'
$env:LLM_PROVIDER = 'disabled'
$env:LLM_ALLOW_EXTERNAL = '0'
```

Для експлуатаційних операцій потрібна голова міграцій 0005_lab3_llm. Приклад постановки backup із приватним UserBearer operator:

```powershell
$opsBody = @{ request_id = [Guid]::NewGuid().ToString() } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8003/api/v1/admin/operations/backups' -Headers @{Authorization="Bearer $userToken"} -ContentType 'application/json' -Body $opsBody
.\.venv\Scripts\python.exe -m pasture_lab3.operations.cli worker --max-jobs 1
```

Для локального відновлення спочатку вручну створити **нову порожню** pasture_lab3_restore на окремому навчальному сервері. RESTORE_DATABASE_URL — приватна змінна, target password або в приватному URL, або той самий PGPASSWORD; не писати секрет у Git. CLI запитає точне підтвердження:

```powershell
$env:RESTORE_DATABASE_URL = 'postgresql+psycopg://postgres@127.0.0.1:5433/pasture_lab3_restore'
.\.venv\Scripts\python.exe -m pasture_lab3.operations.cli restore --backup-id <UUID_готового_backup_job> --photo-target 'C:/pasture-lab3-private/restored-photos-new' --operator-email operator@example.invalid
```

Локальний CLI довіряє акаунту ОС із доступом до БД/OPS_ROOT; operator-email — чинний автор аудиту, не публічна HTTP-автентифікація. Для перевірки та встановлення наданої PEM-пари:

```powershell
.\.venv\Scripts\python.exe -m pasture_lab3.operations.cli tls-check --cert 'C:/private/server-cert.pem' --key 'C:/private/server-key.pem'
.\.venv\Scripts\python.exe -m pasture_lab3.operations.cli tls-install --cert 'C:/private/server-cert.pem' --key 'C:/private/server-key.pem' --operator-email operator@example.invalid
```

Після підтвердження INSTALL:fingerprint утиліта поверне certificate_id/restart_required. Встановлені cert.pem/key.pem лежать у OPS_ROOT/tls/<certificate_id>; їхній вміст не друкується. Налаштувати Uvicorn --ssl-certfile/--ssl-keyfile або довірений проксі окремо. Етап не перевіряв production TLS/довіру браузера.

### Ізольована демонстрація

```powershell
.\scripts\demo-operations.ps1
```

Скрипт створює власний --rm PostgreSQL16 з випадковими портом/паролем, дві БД pasture_lab3_test і pasture_lab3_restore_test, випадковий API_SECRET_KEY та приватні каталоги поза Git. Мігрує тільки тимчасове джерело, виконує реальний pg_dump/pg_restore, переносить предметний JSON в інше синтетичне господарство, перевіряє відновлене фото, TLS-пару й журнал. Старі bearer credentials у restored DB відкликано. Постійні pasture/pasture_lab3 не використовуються. LLM примусово disabled. Контейнер зупиняється у finally, змінні середовища відновлюються; приватний temporary каталог із тестовими артефактами лишається для перевірки, шлях друкується локально. Не додавайте його в Git.

```powershell
.\scripts\test-postgres.ps1
.\.venv\Scripts\python.exe -m compileall -q src alembic tests
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pasture_lab3.cli check-core
```

Обмеження свідомі: portable JSON — підграф, не повна копія сервера; backup приватний без власного шифрування/підпису/retention; restore лише offline в нову БД без автоматичного переключення/очищення цілі; TLS без CA/ACME/hostname/chain trust/reload; один локальний worker, без автоматичного retry/демона.

## Тестування та межі MVP

### Тестування

Повний набір — тільки новий тимчасовий PostgreSQL, не `pasture` чи постійна `pasture_lab3`:

```powershell
.\scripts\test-postgres.ps1
.\.venv\Scripts\python.exe -m compileall -q src alembic tests
.\.venv\Scripts\python.exe -m pip check
```

Скрипт створює новий --rm контейнер із випадковим loopback-портом, окремими
`pasture_lab3_test` / `pasture_lab3_restore_test` та паролем процесу; прибирає
лише власний контейнер. Непорожня тестова БД відхиляється. Без TEST_DATABASE_URL
PostgreSQL-перевірки пропускаються, що не є підтвердженням їх успіху.
Цільові runners і сценарії описані в модульних документах. Реальні LLM автоматично не викликаються.

### Межі MVP та приватні файли

Немає production-сертифікації чи повноцінної PKI/ACME; OSM/CDN/OpenRouter залежать
від мережі й квот. JSON-перенесення — підграф предметних даних, не заміна повної
резервної копії. Один локальний worker; production HTTPS і права PostgreSQL
налаштовуються окремо. Android та ESP32 розробляються в інших частинах проєкту.

`.env`, `.venv`, `.local-checks`, ключі, фото, dump/backup й інші приватні артефакти
не додаються до Git. Університетські звіти та вихідні діаграми не змінюються.
