# Попередній REST API

Статус 0.6: реалізовані всі 47 операцій A01–A47, OpenAPI генерується на `/openapi.json`, Swagger — `/docs`. Базовий шлях `/api/v1`. Початкові контракти збережені; уточнення — №09/№11 та [13-sync-contract-decisions.md](13-sync-contract-decisions.md), актуальна синхронізація/приклади — [14-sync-api-runbook.md](14-sync-api-runbook.md). Адміністративні й аналітичні маршрути №3 відокремлені наприкінці.

Порядок реалізації всіх 47 операцій, без додавання прихованого 48-го маршруту, наведено у [07-implementation-stages.md](07-implementation-stages.md). Створення навчального господарства/користувачів та видавання тестових ключів — локальне початкове налаштування першого етапу, не публічний адміністративний API.

## Спільний контракт

- JSON UTF-8; час — RFC 3339 з обов'язковим зсувом, у відповідях UTC `Z`. Час без зони відхиляється. UUID у текстовому форматі. Decimal у запитах/відповідях — десятковий рядок із крапкою, наприклад `"52.300"`, не локалізоване число. Одиниці фіксує metric_code, довільної конверсії на сервері немає.
- sample_seq і лічильники revision/ingest_revision/sync_revision/watermark у JSON та query — десяткові рядки без початкових нулів (крім самого `"0"`); БД використовує bigint. version у прикладах лишається цілим номером версії об'єкта. Підпис і відкритий ключ у JSON — стандартний Base64; у БД — bytea довжиною 64/32 байти відповідно.
- Авторизація: `Authorization: Bearer <access_token>` для людини; окремий `Authorization: Bearer <station_token>` тільки на IoT-маршруті. Токени в прикладах — назви параметрів, не реальні секрети.
- `F`, `P`, `W`, `S`, `D`, `I`, `PH`, `IS`, `EV` у прикладах — умовні UUID господарства, пасовища, поїлки, станції, розміщення, огляду, фото, проблеми й події. Перед надсиланням їх замінюють UUID. Це скорочені приклади DTO, а не готові для копіювання HTTP-запити.
- Позначення прав: **У** — чинний учасник свого господарства; **А** — admin; **В** — автор огляду/фото або admin; **С** — автентифікована станція. Worker може створити проблему й змінити її статус; редагування опису та архівування проблеми — автор або admin.
- У маршрутах `/{f}/...` f — farm_id. Він звіряється з поточним членством. Вкладені UUID мають належати цьому f. `farm_id`, author_id, submitted_by, version, received_at, storage_key і секретні поля не приймаються як довільні атрибути create/PATCH.
- У відповідях предметних сутностей: `id`, `farm_id`, їх публічні поля зі специфікації БД; для змінюваних — `version`, `created_at`, `updated_at`, маркер архівування/вилучення. Повернення секретних полів заборонене. `ETag: "<version>"` на detail/create/PATCH.
- PATCH і DELETE: обов'язковий `If-Match: "1"` (приклад). Відсутність — 428; застаріла онлайн-версія — 412. `base_version` використовується лише в sync-команді; конфлікт там має код 409 у результаті операції. PATCH — частковий JSON з дозволеними полями; невідомі поля — 422. Явний null дозволений тільки для nullable поля.
- POST предметного об'єкта приймає UUID `id`; повтор існуючого UUID з тим самим доступним станом створення повертає 200 без зміни; інший вміст — 409. Якщо запис вже змінений, повтор може дати 409; для гарантованого відтворення відповіді огляду/проблеми слід використовувати sync_operations. UUID з іншого господарства не розкривається, відповідь — 404.
- DELETE — логічне вилучення/архівування, відповідь 204 без тіла. Повтор уже виконаного DELETE доступного автору об'єкта — 204 після перевірки права; для такого повтору ETag не порівнюється. Наявність залежностей може дати 409 до архівування.
- List: `limit` default 50, максимум 200; measurements/changes максимум 500. Відповідь `{items:[...],next_cursor:null|"..."}`. Стабільний порядок: реєстри — id, часові ряди — (measured_at,id), огляди — (occurred_at,id), події — (created_at,id). Курсор непрозорий, прив'язаний до фільтрів, користувача та господарства. Звичайні списки не є узгодженим офлайн-знімком; для нього є журнал змін.
- Усі часові фільтри `[from,to)`; у режимі історії measurements обидва обов'язкові, максимум 31 доба. Окремий режим sync того самого A25 працює за ingest_revision без часових/станційних фільтрів. Запізнілий запис може мати давній measured_at, але завжди отримує нову ingest_revision.

## Помилки

Єдиний формат: `{"error":{"code":"VERSION_CONFLICT","message":"Версія запису змінилася","details":{"current_version":2}},"request_id":"..."}`. Стабільний code призначений для локалізації клієнта. Не повертати SQL, хеші, токени або дані чужого господарства.

| HTTP | Код / причина |
|---|---|
| 400 | INVALID_CURSOR, некоректний/змінений курсор |
| 401 | AUTH_REQUIRED / INVALID_CREDENTIALS / TOKEN_EXPIRED |
| 403 | FORBIDDEN: власне господарство, але немає права дії |
| 403 | STATION_DISABLED / STATION_NOT_PROVISIONED / STATION_KEY_REVOKED: канал/стан джерела не дозволяє імпорт |
| 404 | NOT_FOUND: відсутній, вилучений або чужий об'єкт |
| 409 | CODE_EXISTS, RESOURCE_CONFLICT, MEASUREMENT_CONFLICT, OPERATION_REUSED, DEPLOYMENT_OVERLAP, OBJECT_IN_USE |
| 410 | CURSOR_EXPIRED, якщо підписаний курсор має строк дії |
| 412 | VERSION_CONFLICT онлайн PATCH/DELETE |
| 413 | PAYLOAD_TOO_LARGE: пакет або фото перевищує ліміт |
| 415 | UNSUPPORTED_MEDIA_TYPE |
| 422 | VALIDATION_ERROR: поля, діапазони, час, зв'язки, недопустимий перехід стану |
| 422 | INVALID_MEASUREMENT_SIGNATURE / DEPLOYMENT_TIME_MISMATCH / RECOVERY_TIME_MISMATCH: підпис або історичні межі виміру |
| 428 | VERSION_REQUIRED |
| 500 / 503 | INTERNAL_ERROR / STORAGE_UNAVAILABLE; клієнт безпечно повторює операцію з тим самим ключем |

Кожен маршрут нижче успадковує 401/403/404, де застосовно, та 422 для параметрів/тіла. У колонці помилок наведені додаткові характерні випадки.

## Вхід і довідники

| ID | Метод і шлях | Право | Приклад запиту → відповіді | Особливі помилки |
|---|---|---|---|---|
| A01 | POST `/auth/token` | Без токена | Form `username=student@example.invalid&password=<пароль>` → 200 `{access_token:"<access_token>",token_type:"bearer",expires_in:900}` | 401 невірний пароль/неактивний користувач; 415 не form |
| A02 | GET `/users/me` | Користувач | Без тіла → 200 `{id:"U",display_name:"Тестовий користувач",locale:"uk"}` | 401 |
| A03 | GET `/farms` | Користувач | `?limit=50` → 200 `{items:[{id:"F",name:"Навчальне господарство",role:"worker"}],next_cursor:null}` | 400 курсор |
| A04 | GET `/farms/{f}` | У | Без тіла → 200 `{id:"F",name:"Навчальне господарство",timezone:"Europe/Kyiv"}` | 404 |
| A05 | GET `/measurement-types` | Користувач | Без тіла → 200 `{items:[{code:"water_level_pct",unit:"%",name_uk:"Рівень води",name_en:"Water level"},...]}` | 401 |

Refresh token, публічна реєстрація, зміна паролів і керування членством не входять у цей перелік №2. Після закінчення 15-хвилинного access token користувач повторно входить; точна політика погоджується.

## Пасовища, поїлки та станції

Префікс усіх шляхів таблиці — `/farms/{f}`. Записи реєстру створює admin як базові дані для API №2; це не повний інтерфейс адміністрування №3.

| ID | Метод і шлях | Право | Приклад запиту → відповіді | Особливі помилки |
|---|---|---|---|---|
| A06 | GET `/pastures` | У | `?limit=50` → 200 `{items:[{id:"P",code:"P-01",name:"Північне",version:1}],next_cursor:null}` | 400 |
| A07 | POST `/pastures` | А | `{id:"P",code:"P-01",name:"Північне",area_m2:"25000.00"}` → 201 `{id:"P",version:1,...}` | 409 код/UUID |
| A08 | GET `/pastures/{p}` | У | Без тіла → 200 `{id:"P",code:"P-01",name:"Північне",version:1,...}` | 404 |
| A09 | PATCH `/pastures/{p}` | А | If-Match, `{name:"Північне пасовище"}` → 200 `{id:"P",version:2,...}` | 412/428 |
| A10 | DELETE `/pastures/{p}` | А | If-Match, без тіла → 204 | 409 активна поїлка/відкрите розміщення; 412/428 |
| A11 | GET `/water-points` | У | `?pasture_id=P` → 200 `{items:[{id:"W",pasture_id:"P",code:"W-01",version:1,...}],next_cursor:null}` | 400 |
| A12 | POST `/water-points` | А | `{id:"W",pasture_id:"P",code:"W-01",name:"Поїлка 1",latitude:"49.000000",longitude:"36.000000",capacity_l:"500.000"}` → 201 `{id:"W",version:1,...}` | 409 код; 422 пасовище |
| A13 | GET `/water-points/{w}` | У | Без тіла → 200 `{id:"W",pasture_id:"P",version:1,...}` | 404 |
| A14 | PATCH `/water-points/{w}` | А | If-Match, `{capacity_l:"600.000"}` → 200 `{id:"W",version:2,...}` | 412/428; 422 зміна pasture_id |
| A15 | DELETE `/water-points/{w}` | А | If-Match, без тіла → 204 | 409 відкрите розміщення; 412/428 |
| A16 | GET `/stations` | У | `?pasture_id=P` → 200 `{items:[{id:"S",code:"S-01",current_deployment_id:"D",version:1,...}],next_cursor:null}` | 400 |
| A17 | POST `/stations` | А | `{id:"S",hardware_uid:"esp32-demo-01",code:"S-01",name:"Станція 1",public_key:"<Base64 відкритого ключа Ed25519, 32 байти>"}` → 201 `{id:"S",is_active:false,deactivated_at:null,key_revoked_at:null,version:1,...}` | 409 hardware_uid/код/ключ; 422 формат ключа |
| A18 | GET `/stations/{s}` | У | Без тіла → 200 `{id:"S",current_deployment_id:"D",version:1,...}` | 404 |
| A19 | PATCH `/stations/{s}` | А | If-Match, `{name:"Станція біля поїлки"}` → 200 `{id:"S",version:2,...}` | 412/428; 422 зміна token_digest/is_active/farm_id/public_key/deactivated_at/key_revoked_at |
| A20 | DELETE `/stations/{s}` | А | If-Match, без тіла → 204; сервер встановлює is_active=false, archived_at і deactivated_at (якщо раніше не задано) | 409 незакрите розміщення; 412/428 |
| A21 | GET `/stations/{s}/deployments` | У | Без тіла → 200 `{items:[{id:"D",pasture_id:"P",water_point_id:"W",starts_at:"2026-12-01T08:00:00Z",ends_at:null,version:1}],next_cursor:null}` | 400 |
| A22 | POST `/stations/{s}/deployments` | А | `{id:"D2",pasture_id:"P",water_point_id:null,starts_at:"2026-12-01T12:00:00Z",previous_deployment_id:"D",previous_version:1}` → 201 `{id:"D2",version:1,closed_deployment_id:"D"}` | 409 перетин/конкурентна зміна; 422 час/зв'язок |
| A47 | PATCH `/station-deployments/{d}` | А | If-Match, `{ends_at:"2026-12-01T12:00:00Z"}` → 200 `{id:"D",ends_at:"2026-12-01T12:00:00Z",version:2,...}` | 412/428; 422 час/уже закрито |

A22 атомарно закриває попереднє розміщення на starts_at нового та створює нове. Для першого обидва previous-поля NULL. Якщо відкрите розміщення існує, обидва previous-поля обов'язкові. Час зміни не може виключати вже збережені виміри. Нове розміщення починається не пізніше поточного серверного часу; сервер/станція мають узгодити D перед наступним вимірюванням. Переміщення без закриття старого відхиляється. Створення/ротація токена та активація станції не надаються A19: для тестів їх налаштують фікстури, для користувача — засоби №3.

A47 закриває відкрите розміщення без створення нового, наприклад перед демонтажем станції. Дозволено лише ends_at: після starts_at, не пізніше часу сервера і пізніше всіх уже збережених measured_at цього розміщення. Закриту історію не редагують. Після закриття можна архівувати станцію; старий підписаний буфер після деактивації приймається лише через admin recovery A24 за правилами `05-sync-and-validation.md`. Звичайна деактивація та відкликання ключа — окремі адміністративні операції №3 або контрольоване тестове налаштування №2, не нові маршрути цього переліку.

## Телеметрія

| ID | Метод і шлях | Право | Приклад запиту → відповіді | Особливі помилки |
|---|---|---|---|---|
| A23 | POST `/iot/measurements:batch` | С, лише активна станція | Підписаний пакет нижче → 200 `{accepted:1,duplicates:0,ingest_revision:"120",items:[{id:"M",status:"accepted"}]}` | 403 стан; 409 конфлікт; 413/422 |
| A24 | POST `/farms/{f}/measurements:batch` | У для активної; А для recovery | Той самий підписаний пакет через BLE → 200 `{accepted:0,duplicates:1,ingest_revision:null,items:[{id:"M",status:"duplicate"}]}` | 403 recovery/ключ; 404 чужа станція; 409/413/422 |
| A25 | GET `/farms/{f}/measurements` | У | `?station_id=S&metric_code=water_level_pct&from=2026-12-01T00:00:00Z&to=2026-12-02T00:00:00Z&limit=100` → 200 `{items:[{id:"M",value:"52.300",unit:"%",measured_at:"2026-12-01T08:10:00Z",received_at:"2026-12-01T09:00:00Z",...}],next_cursor:null}` | 422 інтервал/фільтр |
| A26 | GET `/farms/{f}/stations/{s}/latest-measurements` | У | Без тіла → 200 `{items:[{metric_code:"water_level_pct",value:"52.300",measured_at:"2026-12-01T08:10:00Z",...}]}` | 404 |

A25 має два взаємовиключні режими на тому самому шляху, це одна REST-операція:

- **Історія:** приклад у таблиці; обов'язкові from/to, необов'язкові station_id, deployment_id, metric_code; відповідь mode=`history`, порядок (measured_at,id).
- **Синхронізація:** `?after_ingest_revision=0&until_revision=120&limit=200` → 200 `{mode:"sync",items:[{id:"M",ingest_revision:"120",...}],watermark:"120",next_cursor:"...",completed_ingest_revision:null}`. На фінальній сторінці next_cursor=null та completed_ingest_revision=`"120"`. Немає from/to чи інших предметних фільтрів. until_revision можна не задавати: сервер фіксує поточний W на першій сторінці; далі використовується cursor. Межі після/до W та пагінація за (ingest_revision,id) визначені у `05-sync-and-validation.md`.

A25 читає історичні виміри за їхнім господарством навіть після архівування станції/об'єкта; це не дозвіл надсилання нових даних. Збереження історії та синхронізація не повинні приховано фільтрувати архівні розміщення.

Пакет: не більше 500 рядків і 1 MiB JSON, одна станція на пакет. UUID прикладу M — `00000000-0000-4000-8000-000000000009`. Приймання всього пакета атомарне; при конфлікті будь-якого рядка жоден новий рядок не записується. Дублікати в одному пакеті обробляються так само, як дублікати з БД.

```json
{
  "station_id": "00000000-0000-4000-8000-000000000006",
  "items": [{
    "id": "00000000-0000-4000-8000-000000000009",
    "deployment_id": "00000000-0000-4000-8000-000000000007",
    "boot_id": "00000000-0000-4000-8000-000000000008",
    "sample_seq": "17",
    "metric_code": "water_level_pct",
    "value": "52.300",
    "measured_at": "2026-12-01T08:10:00Z",
    "quality": "valid",
    "time_quality": "synced",
    "signature": "<Base64 Ed25519-підпису, 64 байти>"
  }]
}
```

Приклад показує форму JSON, але placeholder signature треба замінити справжнім підписом тестового генератора; це не готовий валідний тестовий вектор. Формат підписуваних байтів — telemetry-v1 у `05-sync-and-validation.md`. Для A24 оболонка додатково допускає `recovery_mode` (default false); для A23 це поле заборонене. Admin-відновлення: `{station_id:"S",recovery_mode:true,items:[<ті самі підписані записи>]}`; жодного довільного виправлення часу/цілі.

transport, submitted_by, received_at та ingest_revision встановлює сервер. Нові рядки пакета мають одну ingest_revision; повний duplicate повертає ingest_revision=null без просування лічильника. A26 повертає останнє за measured_at значення кожної величини; відсутні величини не підміняються нулями. Для прототипу зафіксовано water_level_pct (%), soil_moisture_pct (%) та air_temperature_c (Cel, відображення °C); калібрування конкретних датчиків — етап IoT. Порогів «норма/небезпека» чи LLM-висновку тут немає.

## Огляди та фотографії

Префікс `/farms/{f}`. Для I: `result IN ('ok','attention','unavailable')`. Координати можуть бути відсутні; pasture_id обов'язковий, water_point_id необов'язковий.

| ID | Метод і шлях | Право | Приклад запиту → відповіді | Особливі помилки |
|---|---|---|---|---|
| A27 | GET `/inspections` | У | `?water_point_id=W` → 200 `{items:[{id:"I",result:"attention",version:1,...}],next_cursor:null}` | 400 |
| A28 | POST `/inspections` | У | `{id:"I",pasture_id:"P",water_point_id:"W",occurred_at:"2026-12-01T08:00:00Z",result:"attention",comment:"Потрібен огляд кріплення"}` → 201 `{id:"I",version:1,...}` | 409 UUID; 422 зв'язок |
| A29 | GET `/inspections/{i}` | У | Без тіла → 200 `{id:"I",author_id:"U",version:1,...}` | 404 |
| A30 | PATCH `/inspections/{i}` | В | If-Match, `{comment:"Кріплення перевірено",result:"ok"}` → 200 `{id:"I",version:2,...}` | 412/428; 422 зміна автора/цілі |
| A31 | DELETE `/inspections/{i}` | В | If-Match, без тіла → 204, разом з логічним вилученням фото | 412/428 |
| A32 | GET `/inspections/{i}/photos` | У | Без тіла → 200 `{items:[{id:"PH",upload_state:"pending",version:1,...}],next_cursor:null}` | 404 |
| A33 | POST `/inspections/{i}/photos` | В | `{id:"PH",mime_type:"image/jpeg",size_bytes:204800,sha256:"<64 малі hex-символи>",captured_at:null}` → 201 `{id:"PH",upload_state:"pending",version:1,...}` | 409 UUID; 413 розмір; 422 хеш |
| A34 | GET `/photos/{ph}` | У | Без тіла → 200 `{id:"PH",inspection_id:"I",upload_state:"ready",size_bytes:204800,version:2,...}` | 404 |
| A35 | PUT `/photos/{ph}/content` | В | Content-Type image/jpeg, бінарний вміст згідно з метаданими → 200 `{id:"PH",upload_state:"ready",version:2,...}` | 409 інший хеш/вилучено; 413/415/422; 503 |
| A36 | GET `/photos/{ph}/content` | У | Без тіла → 200, тіло image/jpeg, приватне кешування | 409 PHOTO_NOT_READY; 404; 503 |
| A37 | DELETE `/photos/{ph}` | В | If-Match, без тіла → 204 | 412/428 |

A35 не використовує If-Match: це повторюване завантаження незмінного вмісту за id+sha256. Повтор готового файла з тим самим вмістом — 200 без нової версії. Зміна файла вимагає нового PH. За час тривалого завантаження огляд/фото може бути вилучено: перед переходом ready сервіс повторно перевіряє стан і право, не відновлює вилучений запис. Клієнт не може завантажувати фото до ще не синхронізованого огляду.

GPS-EXIF має бути очищений клієнтом до розрахунку sha256; сервер повертає 422 PHOTO_GPS_METADATA, якщо GPS-EXIF залишився. Отже хеш стосується фактично збереженого файла, без прихованого перекодування після завантаження.

## Ручні проблеми та історія

Префікс `/farms/{f}`. Рівно одна ціль `pasture_id`, `water_point_id` або `station_id` задається при створенні. Якщо це water_point_id, pasture_id у команді проблеми не задається. Не плутати це з DTO огляду.

| ID | Метод і шлях | Право | Приклад запиту → відповіді | Особливі помилки |
|---|---|---|---|---|
| A38 | GET `/issues` | У | `?status=open&water_point_id=W` → 200 `{items:[{id:"IS",status:"open",version:1,...}],next_cursor:null}` | 422 фільтр |
| A39 | POST `/issues` | У | `{id:"IS",water_point_id:"W",inspection_id:"I",title:"Пошкоджене кріплення",opened_at:"2026-12-01T08:00:00Z"}` → 201 `{id:"IS",status:"open",source:"manual",version:1,...}` | 409 UUID; 422 ціль |
| A40 | GET `/issues/{is}` | У | Без тіла → 200 `{id:"IS",status:"open",version:1,...}` | 404 |
| A41 | PATCH `/issues/{is}` | У для статусу; автор/А для тексту | If-Match, `{status:"resolved",note:"Кріплення відремонтовано"}` → 200 `{id:"IS",status:"resolved",version:2,resolved_at:"2026-12-01T10:00:00Z",...}` | 412/428; 422 перехід; 403 текст |
| A42 | DELETE `/issues/{is}` | Автор/А | If-Match, без тіла → 204 | 412/428 |
| A43 | GET `/issues/{is}/events` | У | Без тіла → 200 `{items:[{id:"EV",event_kind:"created",old_status:null,new_status:"open",...}],next_cursor:null}` | 404 |
| A44 | POST `/issues/{is}/events` | У | If-Match версії проблеми, `{id:"EV2",note:"Матеріали для ремонту доставлено"}` → 201 `{id:"EV2",event_kind:"commented",old_status:"open",new_status:"open",issue_version:2,...}` | 409 UUID; 412/428 |

A39 створює початкову подію; A41 статус і подію змінює в одній транзакції. A44 також збільшує version проблеми для погодженого порядку коментарів і переходів. source, reported_by, resolved_at та вид події задає сервер. Правила переходів наведені у специфікації БД. Автоматичне створення проблем за порогом не входить у №2.

## Офлайн-синхронізація

| ID | Метод і шлях | Право | Приклад запиту → відповіді | Особливі помилки |
|---|---|---|---|---|
| A45 | POST `/farms/{f}/sync/operations` | У, права кожної команди окремо | `{operations:[{operation_id:"O",resource_type:"inspection",action:"update",resource_id:"I",base_version:1,data:{result:"ok"}}]}` → 200 `{results:[{operation_id:"O",status:200,replayed:false,body:{id:"I",version:2,...}}]}` | Загальна 413/422 для оболонки; у results — 403/404/409/422/503 |
| A46 | GET `/farms/{f}/sync/changes` | У | `?after_revision=0&limit=100` → 200 `{items:[{revision:"1",resource_type:"pasture",resource_id:"P",operation:"upsert",payload:{id:"P",version:1,...}}],watermark:"120",next_cursor:"...",last_revision:"1"}` | 400/410; 422 ревізія за межами |

A45 підтримує create/update/delete для inspection, create/update для issue. Архівування проблеми та коментарі через A42/A44 поки онлайн; за потреби розширення sync погоджується. Не більше 100 команд/1 MiB. Кожна команда — окрема транзакція; успіх сусідньої не відкочується через конфлікт іншої. Неправильний формат оболонки відхиляється до виконання; доменна помилка повертається для відповідної команди. delete inspection передає base_version та порожній data. create не має base_version, містить незмінні поля створення у data, UUID задає resource_id. Записи фото та файли передаються A33/A35 після оглядів; телеметрія — A24, а не A45.

Уточнення v1: offline-delete успішний зі status=200/body={id,version,deleted_at}; це дозволяє зберегти квитанцію без зміни CHECK 200/201. На A46 last_revision фінальної сторінки дорівнює watermark=W навіть при порожньому журналі. Повтор квитанції відтворює старий успіх після нової перевірки права; нова команда до вилученого доступного об'єкта — 409 RESOURCE_DELETED. Точні правила хешу/прав/курсорів наведені у №13/№14.

Приклад конфлікту A45: `{operation_id:"O",status:409,error:{code:"VERSION_CONFLICT",current_version:3}}`. Клієнт отримує актуальний ресурс, погоджує зміни і створює новий operation_id. Деталі курсорів і конкурентних транзакцій — у `05-sync-and-validation.md`.

A46 не містить measurement і не створює подію на кожну точку. watermark — спільна межа W також для телеметрії, проте last_revision/завершення A46 стосується лише об'єктів. Android окремо дочитує A25 до until_revision=W; обидва завершені курсори зберігаються незалежно. Пропуски номерів revision у farm_changes нормальні. Порожній A46 не означає відсутності нових вимірів.

## Лише ЛБ №3: ще не контракти №2

Попередні напрями, без обіцянки готового API: `/analytics/...`, `/inspection-priorities`, `/recommendations`, `/admin/users`, `/admin/memberships`, `/admin/station-credentials`, `/admin/backups`, `/admin/imports`, `/admin/exports`, `/admin/certificates`. Їх HTTP-методи, DTO та схеми даних мають визначатися окремо. Маршрути №2 не викликають LLM, не обчислюють ризик і не запускають резервні копії.
