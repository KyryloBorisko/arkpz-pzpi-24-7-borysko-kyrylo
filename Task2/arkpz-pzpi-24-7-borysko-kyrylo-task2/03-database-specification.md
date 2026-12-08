# Фізична специфікація PostgreSQL

Оновлення 0.6: sync_operations і farm_changes використані для A45/A46 без зміни DDL. Offline DELETE inspection повертає 200 з tombstone відповідно до CHECK квитанції 200/201; онлайн DELETE лишається 204. Рішення/канонізація — [13-sync-contract-decisions.md](13-sync-contract-decisions.md), запуск — [14-sync-api-runbook.md](14-sync-api-runbook.md).

Оновлення 0.5: HTTP оглядів/фото/проблем реалізовано за наявними таблицями, без нових полів або ревізій міграції. Виконавець огляду — author_id, статус/результат — result. Файлові та API-уточнення — [11-field-stage-decisions.md](11-field-stage-decisions.md), запуск — [12-field-api-runbook.md](12-field-api-runbook.md).

Статус: узгоджена специфікація 0.2, реалізована у `src/pasture_db/models.py` та `alembic/versions/0001_initial.py`. Усі 15 таблиць і 156 полів збережені. Цей файл описує контракт; запуск і межі реалізації — у `08-database-runbook.md`. Ідентифікатори англійською є технічними назвами.

## Загальні правила

1. Схема `public`, кодування UTF-8. UUID створює застосунок; UUID огляду, фото та офлайн-операції може створювати клієнт до підключення. UUID не є доказом права доступу.
2. `NN` — NOT NULL; `NULL` — поле необов'язкове. Якщо default не вказаний, значення передається явно. Усі PK — NN. Службовий `created_at` має default `CURRENT_TIMESTAMP`, `updated_at` встановлюється сервером при кожній зміні. На UPDATE автоматичного default немає.
3. Усі часові поля — `timestamptz`; з'єднання БД працює з `TimeZone=UTC`. Для кожного такого поля передбачити CHECK `isfinite(поле)` (для nullable — `поле IS NULL OR isfinite(поле)`). Це не зберігає початковий часовий пояс; `farms.timezone` потрібен для відображення.
4. `version bigint NN DEFAULT 1 CHECK(version >= 1)`, збільшення контролює сервіс. `archived_at`/`deleted_at` — логічне вилучення. Сервіс забороняє нові посилання на неактивний об'єкт, але історичні запізнілі виміри за чинним у минулому розміщенням приймаються.
5. Усі FK: `ON UPDATE RESTRICT ON DELETE RESTRICT`, без каскадного знищення історії. Фізичне видалення предметних сутностей не надається API №2. Знеособлення користувачів і строки зберігання мають бути окремо погоджені.
6. Для таблиць з `id` та `farm_id` створити `UNIQUE(farm_id,id)` як ціль складених FK. Це стосується `pastures`, `water_points`, `stations`, `station_deployments`, `measurements`, `inspections`, `photos`, `issues`, `issue_events`. `id` одночасно є глобальним PK.
7. Складений FK із nullable компонентом використовує MATCH SIMPLE. Окремі CHECK визначають, які набори NULL допустимі. PostgreSQL не створює індекси на стороні FK автоматично; потрібні індекси перелічені нижче. PK/UNIQUE вже створюють відповідні унікальні B-tree індекси.
8. Координати — WGS84: `latitude numeric(9,6)` і `longitude numeric(9,6)`. Для пари: обидва NULL або обидва NN; діапазони [-90,90], [-180,180]. На поїлці координати обов'язкові, на пасовищі це необов'язкова опорна точка, не геометрія меж. Відстані та точне потрапляння у полігон зараз не обчислюються.
9. Для `name`, `title`, `code` і непорожніх текстових полів — CHECK `length(btrim(поле)) > 0`. Для координат і кількісних чисел діапазонні CHECK також виключають NaN. Не використовувати MONEY чи floating point для збереження канонічних показників.

## 1. farms — господарства

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| id | uuid | NN, PK | Господарство |
| name | varchar(160) | NN | Назва |
| timezone | varchar(64) | NN, `Europe/Kyiv` | IANA-зона для інтерфейсів |
| sync_revision | bigint | NN, 0 | Спільна верхня ревізія змін об'єктів і приймання телеметрії |
| created_at | timestamptz | NN, CURRENT_TIMESTAMP | Створення |

CHECK: `sync_revision >= 0`; непорожні name/timezone. Дійсність IANA-зони перевіряє сервіс. Назва не є глобально унікальною. Кореневий рядок створюється початковим налаштуванням; управління господарствами — ЛБ №3.

## 2. users — користувачі

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| id | uuid | NN, PK | Обліковий запис |
| email | varchar(254) | NN | Нормалізований логін |
| display_name | varchar(120) | NN | Ім'я для відображення |
| password_hash | text | NN | Argon2id, ніколи не пароль |
| is_active | boolean | NN, true | Дозвіл входу |
| locale | varchar(5) | NN, `uk` | Локаль |
| created_at | timestamptz | NN, CURRENT_TIMESTAMP | Створення |

UNIQUE(email). CHECK: `email = lower(btrim(email))`, непорожні email/display_name/password_hash, `locale IN ('uk','en')`. Формат email валідовує Pydantic; повна міжнародна нормалізація адрес потребує рішення. Авторизація не покладається на домен email. Хеші не потрапляють у DTO/журнал змін.

## 3. farm_memberships — участь користувачів

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| farm_id | uuid | NN, PK/FK | Господарство |
| user_id | uuid | NN, PK/FK | Користувач |
| role | varchar(16) | NN | `admin` / `worker` |
| is_active | boolean | NN, true | Чинність участі |
| joined_at | timestamptz | NN, CURRENT_TIMESTAMP | Приєднання |

PK(farm_id,user_id); FK farm_id → farms.id, user_id → users.id. CHECK role. Індекс `(user_id,farm_id)` для переліку господарств користувача. Зміна ролей/участі — №3; для №2 записи готуються фікстурами. Не видаляти членство, якщо воно потрібне історії авторства.

## 4. pastures — пасовища

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| id | uuid | NN, PK | Пасовище |
| farm_id | uuid | NN, FK | Господарство |
| code | varchar(40) | NN | Код у господарстві |
| name | varchar(160) | NN | Назва |
| area_m2 | numeric(14,2) | NULL | Площа у м² |
| latitude | numeric(9,6) | NULL | Опорна широта |
| longitude | numeric(9,6) | NULL | Опорна довгота |
| version | bigint | NN, 1 | Версія |
| created_at | timestamptz | NN, CURRENT_TIMESTAMP | Створення |
| updated_at | timestamptz | NN, CURRENT_TIMESTAMP | Оновлення |
| archived_at | timestamptz | NULL | Архівування |

FK farm_id → farms.id; UNIQUE(farm_id,code), UNIQUE(farm_id,id). CHECK `area_m2 > 0 AND area_m2 < 1000000000000` при NN, координатна пара. Код резервується і після архівування. Індекс `(farm_id,id) WHERE archived_at IS NULL` для активного реєстру (покриває інший набір рядків, ніж UNIQUE).

## 5. water_points — поїлки

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| id | uuid | NN, PK | Поїлка |
| farm_id | uuid | NN, FK | Господарство |
| pasture_id | uuid | NN, FK | Пасовище |
| code | varchar(40) | NN | Код |
| name | varchar(160) | NN | Назва |
| capacity_l | numeric(12,3) | NULL | Паспортна місткість, літри |
| latitude | numeric(9,6) | NN | Широта |
| longitude | numeric(9,6) | NN | Довгота |
| version | bigint | NN, 1 | Версія |
| created_at | timestamptz | NN, CURRENT_TIMESTAMP | Створення |
| updated_at | timestamptz | NN, CURRENT_TIMESTAMP | Оновлення |
| archived_at | timestamptz | NULL | Архівування |

FK farm_id → farms.id; FK(farm_id,pasture_id) → pastures(farm_id,id). UNIQUE(farm_id,code), UNIQUE(farm_id,id), UNIQUE(farm_id,pasture_id,id). Останній ключ забезпечує відповідність поїлки пасовищу в оглядах і розміщеннях. CHECK `capacity_l > 0 AND capacity_l < 1000000000` при NN; діапазони координат. Індекс `(farm_id,pasture_id,id)` вже забезпечений UNIQUE.

Після появи історичних посилань pasture_id не змінюється. Фізичне переміщення поїлки моделюється новим об'єктом і архівуванням старого, щоб не переписати історію.

## 6. stations — польові станції

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| id | uuid | NN, PK | Станція |
| farm_id | uuid | NN, FK | Господарство |
| hardware_uid | varchar(80) | NN | Нормалізований апаратний ідентифікатор |
| code | varchar(40) | NN | Код у господарстві |
| name | varchar(160) | NN | Назва |
| token_digest | char(64) | NULL | SHA-256-відбиток токена |
| public_key | bytea | NN | Незмінний відкритий ключ Ed25519, 32 байти |
| is_active | boolean | NN, false | Допуск приймання телеметрії |
| deactivated_at | timestamptz | NULL | Відсічення часу накопичення при штатній деактивації |
| key_revoked_at | timestamptz | NULL | Безумовна заборона нових даних при компрометації ключа |
| version | bigint | NN, 1 | Версія |
| created_at | timestamptz | NN, CURRENT_TIMESTAMP | Створення |
| updated_at | timestamptz | NN, CURRENT_TIMESTAMP | Оновлення |
| archived_at | timestamptz | NULL | Архівування |

FK farm_id → farms.id. UNIQUE(hardware_uid), UNIQUE(public_key), UNIQUE(farm_id,code), UNIQUE(farm_id,id). CHECK `octet_length(public_key)=32`; при NN `token_digest ~ '^[0-9a-f]{64}$'`; CHECK `NOT is_active OR (token_digest IS NOT NULL AND archived_at IS NULL AND deactivated_at IS NULL AND key_revoked_at IS NULL)`; CHECK `archived_at IS NULL OR (NOT is_active AND deactivated_at IS NOT NULL)`; CHECK `key_revoked_at IS NULL OR (NOT is_active AND deactivated_at IS NOT NULL)`. Індекс UNIQUE(token_digest) WHERE token_digest IS NOT NULL для пошуку токена. Довільна зміна farm_id/public_key заборонена сервісом; перенесення між господарствами і ротація ключа з повторною активацією не входять у початковий контракт.

Новий неактивований запис: is_active=false, deactivated_at=NULL — відновлення телеметрії заборонене. Після штатної деактивації deactivated_at встановлюється сервером, is_active=false; відкриті розміщення закриваються тим самим часом без переписування попередніх інтервалів. Повторна активація цього запису у прототипі заборонена, тому відсічення не можна стерти. При компрометації key_revoked_at встановлює сервер; жодні раніше не прийняті виміри не імпортуються, навіть якщо заявляють час до відкликання. Керування цими станами — засоби №3 або контрольоване локальне тестове налаштування №2, не PATCH довільного користувача. Правила recovery наведені у `05-sync-and-validation.md`.

Поточне місце не дублюється у stations: його задає station_deployments. `is_active=false` відрізняється від відсутності свіжих вимірів: аналітичний стан не зберігається тут.

## 7. station_deployments — історія розміщень

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| id | uuid | NN, PK | Розміщення |
| farm_id | uuid | NN, FK | Господарство |
| station_id | uuid | NN, FK | Станція |
| pasture_id | uuid | NN, FK | Пасовище |
| water_point_id | uuid | NULL, FK | Поїлка, якщо станція вимірює її рівень |
| starts_at | timestamptz | NN | Початок включно |
| ends_at | timestamptz | NULL | Кінець невключно; NULL — безстроково |
| version | bigint | NN, 1 | Версія |
| created_at | timestamptz | NN, CURRENT_TIMESTAMP | Створення |
| updated_at | timestamptz | NN, CURRENT_TIMESTAMP | Закриття |

FK farm_id → farms.id; FK(farm_id,station_id) → stations(farm_id,id); FK(farm_id,pasture_id) → pastures(farm_id,id); FK(farm_id,pasture_id,water_point_id) → water_points(farm_id,pasture_id,id). UNIQUE(farm_id,id), UNIQUE(farm_id,station_id,id). CHECK `ends_at IS NULL OR ends_at > starts_at`.

Заборонити перетин часових інтервалів однієї станції: EXCLUDE USING gist `(station_id WITH =, tstzrange(starts_at,ends_at,'[)') WITH &&)`. Розширення `btree_gist` зафіксовано як обов'язкове для UUID-порівняння GiST; порядок створення та помилки наведені наприкінці документа. При відсутності розширення обмеження не пропускається. Це сильніше за UNIQUE «одне відкрите розміщення». Додатковий частковий UNIQUE(station_id) WHERE ends_at IS NULL спрощує поточний пошук. Індекси `(farm_id,pasture_id,starts_at)`, `(farm_id,water_point_id)` при NN.

Місце й початок розміщення після створення незмінні. Закрити/створити нове розміщення можна однією операцією. Сервіс перевіряє, що закриття не виключає вже записані виміри. Майбутні виміри прив'язуються до інтервалу, а не до поточного стану станції.

## 8. measurement_types — довідник величин

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| code | varchar(32) | NN, PK | Машинний код |
| unit | varchar(12) | NN | Канонічна одиниця |
| name_uk | varchar(80) | NN | Українська назва |
| name_en | varchar(80) | NN | Англійська назва |

Початково рівно три записи, довідник незмінний через API №2:

| code | unit | Значення |
|---|---|---|
| water_level_pct | % | Відносний рівень води після калібрування, 0–100 |
| soil_moisture_pct | % | Калібрована відносна вологість ґрунту, 0–100 |
| air_temperature_c | Cel | Температура повітря, градуси Цельсія |

CHECK для code: IN цих трьох значень; CHECK відповідності code/unit: перші два — `%`, останній — `Cel`; непорожні назви. Для навчального прототипу ці величини зафіксовані користувачем 02.12.2026. `Cel` — машинне позначення одиниці, інтерфейс показує °C. Конкретні моделі датчиків і методи калібрування будуть погоджені при реалізації IoT; вони не блокують створення БД. Рівень у % не є об'ємом води, а відносна вологість ґрунту не означає лабораторно визначений об'ємний вміст води.

## 9. measurements — часові ряди

Один рядок — одна величина одного зразка. Це дозволяє відсутнім датчикам не породжувати NULL-стовпці або вигадані нулі.

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| id | uuid | NN, PK | UUID виміру |
| farm_id | uuid | NN, FK | Господарство |
| station_id | uuid | NN, FK | Походження |
| deployment_id | uuid | NN, FK | Історичне розміщення |
| metric_code | varchar(32) | NN, FK | Величина |
| boot_id | uuid | NN | Ідентифікатор запуску ESP32 |
| sample_seq | bigint | NN | Лічильник зразків у запуску |
| value | numeric(9,3) | NN | Значення у канонічній одиниці |
| measured_at | timestamptz | NN | Час на станції |
| received_at | timestamptz | NN, CURRENT_TIMESTAMP | Перше приймання сервером |
| ingest_revision | bigint | NN | Спільна ревізія першого приймання нових рядків пакета |
| signature | bytea | NN | Підпис Ed25519 незмінного виміру, 64 байти |
| quality | varchar(12) | NN | `valid` / `suspect` |
| time_quality | varchar(12) | NN | `synced` / `estimated` |
| transport | varchar(12) | NN | Перший шлях: `direct` / `ble_relay` |
| submitted_by | uuid | NULL, FK | Користувач-посередник |

FK farm_id → farms.id; FK(farm_id,station_id) → stations(farm_id,id); FK(farm_id,station_id,deployment_id) → station_deployments(farm_id,station_id,id); metric_code → measurement_types.code; FK(farm_id,submitted_by) → farm_memberships(farm_id,user_id).

UNIQUE(farm_id,id); UNIQUE(station_id,boot_id,sample_seq,metric_code). CHECK `sample_seq >= 0`, `ingest_revision >= 1`, `octet_length(signature)=64`; переліки quality/time_quality/transport. CHECK: `(transport='direct' AND submitted_by IS NULL) OR (transport='ble_relay' AND submitted_by IS NOT NULL)`. Справжність підпису перевіряє сервіс, а не CHECK довжини. ingest_revision не є FK на farm_changes: телеметричних рядків там немає; ревізію призначає транзакція під блокуванням farms.

CHECK для value: `(metric_code IN ('water_level_pct','soil_moisture_pct') AND value BETWEEN 0 AND 100) OR (metric_code='air_temperature_c' AND value BETWEEN -80 AND 100)`. Це межі технічного приймання, а не пороги безпеки тварин; вони виключають NaN. Широкий температурний діапазон потребує звірення з обраним датчиком. Значення поза ним відхиляються, а не обрізаються.

Індекси B-tree: `(farm_id,station_id,metric_code,measured_at DESC,id DESC)` для графіка/останнього показника; `(farm_id,deployment_id,measured_at)` для історії об'єкта; `(farm_id,received_at,id)` для аудиту запізнілого приймання; `(farm_id,ingest_revision,id)` для синхронізації без JSONB-копій; `(metric_code)`; `(farm_id,submitted_by) WHERE submitted_by IS NOT NULL`. Унікальний ключ розміщення покриває інші запити до станції.

Сервісні перевірки, які не можна виразити звичайним CHECK: measured_at всередині [starts_at,ends_at); `water_level_pct` тільки для розміщення біля поїлки; авторизація каналу та Ed25519 за ключем, прив'язаним до станції; не більше 5 хвилин у майбутньому; історичне відсічення measured_at < deactivated_at для recovery; безумовна відмова новому прийманню при key_revoked_at; збіг незмінного вмісту та UUID при повторі. Старі дані не відкидаються лише через вік. Записи незмінні; виправлення/перекалібрування — окреме майбутнє рішення.

Для початкового пілоту — звичайна таблиця без партиціювання/TimescaleDB. BRIN(measured_at) не додається автоматично: запізнілі записи погіршують фізичну впорядкованість. Партиціювання потребує повторного проєктування глобальної дедуплікації, бо ключі унікальності партицій залежать від ключа партиціювання.

## 10. inspections — польові огляди

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| id | uuid | NN, PK | UUID клієнта або сервера |
| farm_id | uuid | NN, FK | Господарство |
| pasture_id | uuid | NN, FK | Об'єкт огляду/контекст поїлки |
| water_point_id | uuid | NULL, FK | Поїлка; без неї — огляд пасовища |
| author_id | uuid | NN, FK | Автор, встановлений сервером |
| occurred_at | timestamptz | NN | Час виконання в полі |
| result | varchar(20) | NN | `ok`, `attention`, `unavailable` |
| comment | text | NULL | Коментар, до 4000 символів |
| latitude | numeric(9,6) | NULL | Координати за згодою |
| longitude | numeric(9,6) | NULL | Координати за згодою |
| version | bigint | NN, 1 | Версія |
| created_at | timestamptz | NN, CURRENT_TIMESTAMP | Перше отримання |
| updated_at | timestamptz | NN, CURRENT_TIMESTAMP | Остання зміна |
| deleted_at | timestamptz | NULL | Логічне вилучення |

FK farm_id → farms.id; FK(farm_id,pasture_id) → pastures(farm_id,id); FK(farm_id,pasture_id,water_point_id) → water_points(farm_id,pasture_id,id); FK(farm_id,author_id) → farm_memberships(farm_id,user_id). UNIQUE(farm_id,id). CHECK result, довжини comment та координатної пари. Індекси `(farm_id,pasture_id,occurred_at DESC,id DESC)`, `(farm_id,water_point_id,occurred_at DESC,id DESC)`, `(farm_id,author_id)`.

Автор, об'єкт і occurred_at після створення незмінні; можна виправляти result/comment/координати за версією. У журналі змін залишається попередня редакція. Видалення огляду логічно видаляє його фото в тій самій транзакції та створює окремі tombstone-події для фото; фізичні файли поки зберігаються приватно. Відновлення через API №2 не передбачено.

## 11. photos — метадані фотографій

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| id | uuid | NN, PK | UUID фото, створений клієнтом |
| farm_id | uuid | NN, FK | Господарство |
| inspection_id | uuid | NN, FK | Огляд |
| uploaded_by | uuid | NN, FK | Власник завантаження |
| storage_key | varchar(240) | NN | Непрозорий ключ приватного об'єкта |
| mime_type | varchar(24) | NN | `image/jpeg` / `image/png` |
| size_bytes | bigint | NN | Очікуваний і перевірений розмір |
| sha256 | char(64) | NN | Очікуваний і перевірений SHA-256 |
| captured_at | timestamptz | NULL | Час знімка, якщо відомий |
| upload_state | varchar(12) | NN, `pending` | `pending`, `ready`, `failed` |
| version | bigint | NN, 1 | Версія |
| created_at | timestamptz | NN, CURRENT_TIMESTAMP | Метазапис |
| updated_at | timestamptz | NN, CURRENT_TIMESTAMP | Стан файла |
| deleted_at | timestamptz | NULL | Логічне вилучення |

FK farm_id → farms.id; FK(farm_id,inspection_id) → inspections(farm_id,id); FK(farm_id,uploaded_by) → farm_memberships(farm_id,user_id). UNIQUE(farm_id,id), UNIQUE(storage_key). CHECK `size_bytes BETWEEN 1 AND 10485760`; sha256 за шаблоном 64 малих hex-символи; mime_type/upload_state за переліками; непорожній storage_key. Індекси `(farm_id,inspection_id,id)`, `(farm_id,uploaded_by)`, `(upload_state,created_at) WHERE upload_state <> 'ready' AND deleted_at IS NULL`.

storage_key генерує сервер, клієнт не задає шлях. EXIF не є надійним джерелом геопозиції. Клієнт очищує GPS-EXIF перед обчисленням SHA-256; сервер відхиляє файл із GPS-EXIF. Після перевірки хешу сервер не змінює байти: sha256 та size_bytes відповідають збереженому і виданому файлу. Геопозиція огляду передається окремо за дозволом. Не встановлювати UNIQUE на sha256: однакове фото може законно входити до різних оглядів. Перевіряти фактичний формат декодуванням, а не лише Content-Type. Ліміт 10 MiB — проєктна пропозиція.

## 12. issues — журнал проблем

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| id | uuid | NN, PK | Проблема |
| farm_id | uuid | NN, FK | Господарство |
| pasture_id | uuid | NULL, FK | Ціль-пасовище |
| water_point_id | uuid | NULL, FK | Ціль-поїлка |
| station_id | uuid | NULL, FK | Ціль-станція |
| inspection_id | uuid | NULL, FK | Огляд-першоджерело |
| reported_by | uuid | NULL, FK | Автор ручної проблеми |
| source | varchar(12) | NN, `manual` | `manual` / `rule` (майбутнє №3) |
| status | varchar(16) | NN, `open` | `open`, `in_progress`, `resolved` |
| title | varchar(200) | NN | Заголовок |
| description | text | NULL | До 8000 символів |
| opened_at | timestamptz | NN | Час виявлення, може бути офлайн |
| resolved_at | timestamptz | NULL | Час закриття сервером |
| version | bigint | NN, 1 | Версія |
| created_at | timestamptz | NN, CURRENT_TIMESTAMP | Отримання |
| updated_at | timestamptz | NN, CURRENT_TIMESTAMP | Зміна |
| archived_at | timestamptz | NULL | Архівування |

FK farm_id → farms.id; кожен FK(farm_id,pasture_id/water_point_id/station_id/inspection_id) → відповідна таблиця (farm_id,id); FK(farm_id,reported_by) → farm_memberships(farm_id,user_id). UNIQUE(farm_id,id).

CHECK `num_nonnulls(pasture_id,water_point_id,station_id)=1`: рівно одна ціль; для поїлки її пасовище визначається через water_points, не дублюється в issues. CHECK `source IN ('manual','rule') AND (source <> 'manual' OR reported_by IS NOT NULL)`; API №2 дозволяє лише manual. CHECK status; CHECK `(status='resolved' AND resolved_at IS NOT NULL AND resolved_at >= opened_at) OR (status<>'resolved' AND resolved_at IS NULL)`; довжина description. Індекси `(farm_id,status,opened_at DESC,id DESC) WHERE archived_at IS NULL`, `(farm_id,pasture_id)`, `(farm_id,water_point_id)`, `(farm_id,station_id)`, `(farm_id,inspection_id)`, `(farm_id,reported_by)`.

Ціль і першоджерело після створення незмінні. Допустимі переходи №2: open → in_progress/resolved, in_progress → open/resolved, resolved → open. Повторне відкриття очищує resolved_at. Кожне створення/перехід породжує issue_events у тій самій транзакції. Зв'язок з оглядом не доводить автоматично відповідність його цілі: сервіс перевіряє, що огляд стосується цієї поїлки/пасовища; огляд станції окремою сутністю не вводиться.

## 13. issue_events — історія проблем

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| id | uuid | NN, PK | Подія |
| farm_id | uuid | NN, FK | Господарство |
| issue_id | uuid | NN, FK | Проблема |
| actor_id | uuid | NULL, FK | Автор; NULL лише для системи №3 |
| event_kind | varchar(20) | NN | `created`, `status_changed`, `commented` |
| old_status | varchar(16) | NULL | Попередній стан |
| new_status | varchar(16) | NN | Стан після події |
| note | text | NULL | Коментар до 4000 символів |
| created_at | timestamptz | NN, CURRENT_TIMESTAMP | Серверний час |

FK farm_id → farms.id; FK(farm_id,issue_id) → issues(farm_id,id); FK(farm_id,actor_id) → farm_memberships(farm_id,user_id). UNIQUE(farm_id,id). CHECK допустимих статусів (old_status може бути NULL); CHECK:

- created: old_status IS NULL AND new_status='open';
- status_changed: old_status IS NOT NULL AND old_status<>new_status;
- commented: old_status IS NOT NULL AND old_status=new_status AND note IS NOT NULL AND length(btrim(note))>0.

CHECK довжини note. Індекси `(farm_id,issue_id,created_at,id)`, `(farm_id,actor_id)`; частковий UNIQUE(issue_id) WHERE event_kind='created'. Події не редагуються/не видаляються API; ЛБ №2 вимагає actor_id у сервісі. Узгодження поточного статусу issues та останньої події забезпечує транзакція, не звичайний CHECK.

## 14. sync_operations — квитанції офлайн-операцій

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| farm_id | uuid | NN, PK/FK | Господарство |
| user_id | uuid | NN, PK/FK | Автор операції |
| operation_id | uuid | NN, PK | Ключ повтору від клієнта |
| resource_type | varchar(32) | NN | `inspection`, `issue` |
| resource_id | uuid | NN | Ідентифікатор результату |
| payload_hash | char(64) | NN | Відбиток канонічної команди |
| http_status | smallint | NN | 200 або 201 |
| response_body | jsonb | NN | Початкова успішна відповідь |
| created_at | timestamptz | NN, CURRENT_TIMESTAMP | Час успіху |

PK(farm_id,user_id,operation_id); FK farm_id → farms.id; FK(farm_id,user_id) → farm_memberships(farm_id,user_id). CHECK переліків resource_type/http_status; hex-хеш; `jsonb_typeof(response_body)='object'`. Індекс `(farm_id,created_at)` для майбутньої політики зберігання. resource_id є типізованим посиланням сервісу, не FK на кілька таблиць; це свідомий виняток для технічної квитанції.

Зберігаються лише успішні операції, атомарно з результатом. Помилки не утворюють квитанцій; після зміни команди клієнт створює новий operation_id. Результат успішного повтору віддається з квитанції лише після повторної перевірки поточних прав. Квитанції №2 не очищуються; політика очищення без порушення повторів потребує окремого рішення.

## 15. farm_changes — журнал серверної синхронізації

| Поле | Тип | NULL/default | Значення |
|---|---|---|---|
| farm_id | uuid | NN, PK/FK | Господарство |
| revision | bigint | NN, PK | Монотонна ревізія господарства |
| resource_type | varchar(32) | NN | Тип синхронізованої сутності |
| resource_id | uuid | NN | Ідентифікатор сутності |
| operation | varchar(8) | NN | `upsert` / `delete` |
| payload | jsonb | NN | Безпечна проєкція або tombstone |
| actor_user_id | uuid | NULL, FK | Користувач |
| actor_station_id | uuid | NULL, FK | Станція |
| created_at | timestamptz | NN, CURRENT_TIMESTAMP | Серверний час |

PK(farm_id,revision); FK farm_id → farms.id; FK(farm_id,actor_user_id) → farm_memberships(farm_id,user_id); FK(farm_id,actor_station_id) → stations(farm_id,id). CHECK `revision >= 1`, operation, `jsonb_typeof(payload)='object'`, `num_nonnulls(actor_user_id,actor_station_id)<=1` (обидва NULL для початкового налаштування). Індекси `(farm_id,resource_type,resource_id,revision)`, `(farm_id,actor_user_id)`, `(farm_id,actor_station_id)`.

CHECK resource_type: `pasture`, `water_point`, `station`, `station_deployment`, `inspection`, `photo`, `issue`, `issue_event`. Тип `measurement` вилучено з журналу з обґрунтуванням у `05-sync-and-validation.md`: незмінні виміри синхронізуються безпосередньо через A25 за ingest_revision, без втрати функції Android. resource_id перевіряється сервісом; універсального FK не існує. users, farm_memberships, sync_operations і сам журнал сюди не копіюються. Незмінний measurement_types читається окремим GET. Поле actor_station_id збережено як необов'язкове походження зміни для майбутніх сценаріїв; звичайне приймання телеметрії його не заповнює і запису журналу не створює.

payload — повний публічний стан сутності після зміни, з id, farm_id та version для змінюваних сутностей. Видалення/архівування — tombstone `{id,version,deleted_at}`. Не включати password_hash/token_digest/storage_key, підписи токенів та приватні шляхи. Файли фото і вимірювання не входять у JSON-журнал. Пропуски номерів revision через приймання телеметрії допустимі: читач іде за курсором до W, а не чекає кожного цілого номера. Сервісна проєкція не може довільно змінюватися без версії контракту журналу.

## Зв'язки та нормалізація

- farms 1:N farm_memberships, pastures, stations та всі записи свого господарства; users M:N farms через farm_memberships.
- pasture 1:N water_points; station 1:N station_deployments; кожне розміщення має одне пасовище й 0..1 поїлку, але в часі станція має не більше одного розміщення.
- deployment 1:N measurements; measurement_type 1:N measurements. Належність виміру поїлці/пасовищу відновлюється через історичне розміщення.
- pasture/water_point 1:N inspections; inspection 1:N photos та 0:N issues як першоджерело.
- issue має рівно одну предметну ціль і 1:N issue_events після успішного створення через сервіс. Сам FK не гарантує наявності хоча б однієї події; це перевірка транзакції й тестів.

Бізнес-атрибути зберігаються у власних сутностях. farm_id дублюється у дочірніх таблицях навмисно для ізоляції та складених FK. Поточний статус проблеми й історія подій також є керованою денормалізацією для швидкого читання. JSONB використовується лише для квитанцій/синхронізації, не замість предметної моделі. Кожен додатковий індекс треба перевірити EXPLAIN на реальних запитах; індекси не є доказом досягнення 3 секунд.

## Обов'язкове btree_gist у міграціях

Цей контракт реалізований початковою міграцією та `extensions.py`; нижче збережено порядок і діагностику. Міграція створює/перевіряє розширення до таблиці з EXCLUDE, не змінюючи структури проєкту:

1. До створення station_deployments і EXCLUDE перевірити встановлене розширення через pg_extension із його схемою/версією; якщо не встановлене — перевірити наявність у pg_available_extensions.
2. Перша Alembic-міграція має виконати `CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public` у цільовій БД. Після цього перевірити схему public і наявність GiST-класу для uuid. IF NOT EXISTS саме по собі не доводить відповідність раніше встановленого розширення. Невідповідна схема — явна зупинка EXTENSION_SCHEMA_MISMATCH з описом потрібного налаштування адміністратором, без автоматичного перенесення чужих об'єктів.
3. Якщо розширення вже належно встановив адміністратор БД, міграція використовує його без вимоги CREATE EXTENSION для прикладного користувача. Якщо ні, роль міграції повинна мати право встановлення: для trusted-розширення — CREATE на поточну БД та потрібні права на схему; конкретні права перевіряються на обраній версії PostgreSQL. Runtime-роль застосунку не отримує superuser/CREATE EXTENSION.
4. SQLSTATE 42501 під час установлення означає EXTENSION_PERMISSION_DENIED. Міграція завершується з ненульовим кодом і повідомленням: «Немає прав для встановлення btree_gist у цільовій БД. Зверніться до адміністратора БД для попереднього встановлення або надання прав ролі міграції та повторіть upgrade». Паролі й DSN з обліковими даними не виводяться.
5. Якщо сервер не має файлів розширення — EXTENSION_UNAVAILABLE: адміністратор установлює пакет розширень PostgreSQL, потім повторює upgrade. Не підміняти це помилкою прав і не продовжувати без EXCLUDE. Збій у межах транзакції відкочує встановлення/створення схеми цього запуску.
6. Downgrade прибирає лише об'єкти цієї роботи; спільне розширення btree_gist автоматично не видаляється. Відсутність розширення не маскується переходом на слабшу перевірку у Python.

Джерела: [btree_gist](https://www.postgresql.org/docs/current/btree-gist.html), [CREATE EXTENSION](https://www.postgresql.org/docs/current/sql-createextension.html), перевірено 02.12.2026. Усі 15 предметних/технічних таблиць залишаються в узгодженому складі; службові об'єкти розширення не є шістнадцятою таблицею проєкту.
