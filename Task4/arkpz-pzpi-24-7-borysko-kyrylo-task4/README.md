# Pasture Monitor — IoT-клієнт ESP32

C++/Arduino, PlatformIO, Wokwi. Зчитування трьох датчиків, Serial-конфігурація
Preferences/NVS, канонічні записи telemetry-v1, Ed25519 та постійна черга LittleFS.
Є Wi-Fi з перепідключенням, SNTP і пакетний HTTPS до наявного Backend із перевіркою
сертифіката та окремим токеном станції. BLE GATT надає захищене читання підписаної
черги в локальному 120-секундному вікні. Android-клієнт описано в [Task5](../../Task5/README.md). Приватні ключі,
токени, паролі, flash-образи й бібліотеки не додавати в Git.

## Датчики та модулі

| Метрика | Підключення | Одиниця / межі |
| --- | --- | --- |
| `air_temperature_c` | DHT22 SDA → GPIO15 | `Cel` (°C), −40…80 |
| `soil_moisture_pct` | Потенціометр SIG → GPIO34, ADC1_CH6 | `%`, 0…100 |
| `water_level_pct` | Потенціометр SIG → GPIO35, ADC1_CH7 | `%`, 0…100 |

Живлення 3V3, спільна GND, підтяжка SDA DHT22 — 10 кОм. Піни й diagram.json
збережені. ADC1 сумісний із Wi-Fi. `percent = raw × 100.0 / 4095`;
позамежні raw/NaN/Infinity відхиляються, а не обрізаються. Це модель потенціометрів,
не калібрування фізичних датчиків. Від'єднаний ADC-вхід може дати правдоподібне число.
Помилка DHT22 виводиться з driver_status (TIMEOUT/CHECKSUM); попередній вимір не підставляється.

- `measurements.h/.cpp`, `sensor_reader.h/.cpp`, `device_config.h` — перетворення та драйвери.
- `settings.h/.cpp`, `settings_store.h/.cpp` — валідація та NVS мережевих параметрів.
- `serial_commands.h/.cpp`, `sample_schedule.h` — обмежений ввід, команди та неблокувальне очікування.
- `telemetry.h/.cpp` — записи, час, канонізація, підпис, перевірка та логіка черги без Arduino API.
- `telemetry_commands.cpp` — локальне налаштування ідентичності, UTC та діагностика.
- `telemetry_storage.h/.cpp` — адаптери Preferences/LittleFS, монотонний таймер та UUID ESP32.
- `transmission.h/.cpp` — спільні пакети, суворі квитанції, backoff та мережеві параметри.
- `esp_network.h/.cpp` — Wi-Fi/SNTP, Preferences та окреме FreeRTOS-завдання HTTPS.
- `ble_protocol.h/.cpp` — незалежні від радіо доступ, знімок UUID, сторінки й MTU-фрагменти.
- `esp_ble.h/.cpp` — NimBLE GATT, спарювання й обмежений кеш/черга між BLE-callbacks та loop.
- `host_client.cpp`, `scripts/local_client.py`, `scripts/run_integration.py` — локальний інтеграційний режим.
- `main.cpp` — інтеграція; валідні показники індивідуально накопичуються після налаштування ідентичності.
- `partitions.csv`, `data/layout.txt`, `scripts/merge_firmware.py` — початковий образ flash для Wokwi.
- `test/test_measurements`, `test/test_settings`, `test/test_telemetry` — Unity-тести.
- `scripts/verify_telemetry.py` — міжмовна перевірка справжнім Python-контрактом Task2 без БД/HTTP.
- `scripts/native_crypto.py`, `native_rng_guard.cpp` — лише host: виключення Arduino RNG;
  спроба генерації ключа у native завершує процес. Ed25519 sign/verify не підміняються.

## Контракт telemetry-v1 та час

Джерело істини: [специфікація API Task2](../../Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/api-specification.md)
і `pasture_db/telemetry.py`. Backend не змінюється.

Кожний придатний показник отримує UUIDv4, farm_id, station_id, deployment_id, новий
boot_id поточного запуску та sample_seq (0…2^63−1). Лічильник зростає для окремих
показників усіх трьох типів; пропуски при відмові збереження допустимі. UUID формує
ESP32 RNG, приватні ключі прошивка не генерує. Значення округлюється до 0,001 у
ціле milliValue, у DTO — десятковий рядок із трьома знаками, без float-серіалізації.
Нуль нормалізується до `0.000`. Непридатне читання не стає телеметричним записом.

Підписуються ASCII-байти `pasture-telemetry-v1` + LF + компактний JSON з ключами
в алфавітному порядку: boot_id, deployment_id, farm_id, id, measured_at, metric_code,
quality, sample_seq, station_id, time_quality, value. **Усі канонічні значення — рядки.**
UUID — lowercase; UTC — `YYYY-MM-DDTHH:MM:SS.ffffffZ`; signature — Base64 64 байтів.
Використано бібліотечні `Ed25519::derivePublicKey/sign/verify` (Crypto 0.4.0), не власну криптографію.

`TimeSource` відокремлений від збору й черги. `BootTimeSource` приймає вручну задану
довірену прив'язку UTC, а різницю часу виміру відновлює за 64-бітовим монотонним
таймером **лише того самого boot_id**. Uptime не є UTC. До прив'язки зберігаються
непідписані pending-записи з tick_ms. Команда utc підписує тільки відновлювані записи.
Ручний годинник має `time_quality=estimated`; callback успішної SNTP-синхронізації
встановлює прив'язку з `time_quality=synced`. Придатні сенсорні дані — quality=valid.
SNTP запускається після Wi-Fi (pool.ntp.org / time.cloudflare.com), далі оновлюється
стандартним SNTP-клієнтом. Час перевіряється перед використанням; TLS не запускається
до SNTP цього boot. NTP не автентифікований і не замінює перевірку сертифіката.
Постійного RTC немає. Підтриманий діапазон UTC — 2020–2037
для сумісності з 32-бітовим time_t native-інструментів.

Прив'язка живе в RAM. Після restart без RTC неможливо встановити тривалість знеструмлення:
старі pending-записи залишаються заблокованими й займають місце; нова прив'язка їх не
переписує. Цей стан явно показує buffer-info. Підписані записи після restart готові
без нового годинника; UUID, measured_at, deployment_id, boot_id, sample_seq та signature
не змінюються при повторному читанні/відправці або корекції годинника.

`buffer-peek` показує діагностичну оболонку `{farm_id, station_id, item}`; `item`
відповідає MeasurementInput. HTTPS формує DirectBatch `{station_id,items}` по шість
підписаних записів (серверна межа — 500). `Authorization: Bearer STATION_TOKEN`
передається тільки на POST `/api/v1/iot/measurements:batch` (A23), без farm_id у тілі.
Історичне розміщення та авторизацію перевіряє сервер. Recovery-mode цим прямим
маршрутом не виконується; вимкнена/відкликана станція не обходить серверну заборону.
Рівень води Backend приймає лише для розміщення біля поїлки. Тут ця серверна перевірка
не підміняється локальним припущенням.

## Постійна черга

Межа — **64 окремі показники**, а не 64 трійки. Для нового запису використовується
вільний слот `/rNN.json`. Файл спочатку пишеться в `.tmp`, закривається й атомарно
перейменовується LittleFS; наявна ціль перед rename не видаляється. RAM оновлюється
лише після успіху. Невдалі/незавершені `.tmp` не є підтвердженими локальними записами.
Стабільні файли перевіряються при старті; пошкодження підпису/формату, помилки читання,
запису чи заповнення діагностуються. За непридатного сховища нові записи не приймаються.
При переповненні старі записи не витісняються; нові відхиляються з повідомленням.

Партиція LittleFS: label spiffs, offset 0x210000, size 0x1f0000 у 4 MB flash.
Автоформатування після довільної помилки mount **заборонене**. Початкова ініціалізація
дозволена тільки коли кожний байт нової партиції дорівнює 0xff; непорожня непридатна
партиція зберігається для діагностики. Повний образ уже містить порожнє LittleFS.

`acknowledgeConfirmed(id, signature)` викликає лише транспорт після автентифікованої
HTTPS-відповіді й повної перевірки квитанції. **Serial-команди видалення немає.**
HTTP 200 має містити accepted, duplicates, ingest_revision та items з рівно тими UUID,
які були відправлені; допустимі стани — accepted/duplicate. Невідомі/повторні UUID,
неповні переліки, неправильні лічильники, revision, JSON чи Content-Type відхиляють
усю квитанцію до будь-якого видалення. Порядок items може відрізнятися. При помилці
локального видалення лишаються невилучені файли: їхній повтор безпечний.
Помилка мережі/TLS, redirect, 401/403/409/422/429/5xx або завелика відповідь не
видаляють записи. Втрачений після серверного commit відгук спричиняє повтор незмінного
пакета й duplicate на сервері.
Заблоковані старі pending-записи автоматично не видаляються і можуть вичерпати ліміт;
відновлення їхнього UTC без зовнішнього доказу не підтримується.

## Serial та NVS

115200 baud, команда окремим рядком LF/CRLF, до 384 байтів. Команди не повторюються
виводом. Непридатний ввід відхиляється повністю. Лише wifi/server підтримують лапки
для параметрів із пробілами; у лапках допускаються escape подвійної лапки та зворотної риски.

| Команда | Дія |
| --- | --- |
| `help`, `status`, `config` | Допомога, стан, мережеві налаштування без пароля |
| `wifi "SSID" "PASSWORD"` | SSID до 32 байтів, пароль порожній або 8–63 друковані ASCII-символи |
| `server "https://host[:port][/path]"` | До 192 ASCII-байтів, без userinfo/query/fragment; IPv6 не підтримується |
| `interval N` | 2–3600 секунд, не більше send-interval |
| `send-interval N` | Від інтервалу вимірювання до 86400 секунд; період початку циклу відправлення |
| `sample`, `restart` | Позачергове читання з обмеженням DHT22; ESP.restart |
| `reset-config` → `reset-config CONFIRM` | Наступною непорожньою командою протягом 30 с; тільки мережеві/інтервальні defaults |
| `identity FARM_UUID STATION_UUID DEPLOYMENT_UUID` | Перевірити й зберегти ідентифікатори |
| `sign-key HEX_SEED` | Локально зберегти Ed25519 seed, рівно 32 байти / 64 hex; не station bearer token |
| `utc UNIX_SECONDS` | Довірений поточний UTC, прив'язка цього запуску, estimated |
| `telemetry-info` | boot_id, ідентифікатори, ознака ключа й відкритий public_key_ed25519 |
| `buffer-info` | Кількість, pending, заблокований час старих запусків і стан сховища |
| `buffer-peek` | Перший підписаний запис; без секретного ключа |
| `send` | Запланувати цикл HTTPS; не обходить backoff |
| `network-info` | Wi-Fi/SNTP/HTTPS та лише ознаки наявності токена й CA |
| `station-token TOKEN` | Окремий серверний токен станції, 16–256 URL-safe символів; ніколи не друкується |
| `tls-ca-begin` | Почати локальне введення відкритого кореневого CA |
| `tls-ca-add BASE64_FRAGMENT` | До 256 Base64-символів DER за команду, разом до 4096 |
| `tls-ca-save` | Перевірити X.509/ознаку CA та зберегти PEM; без зміни чинного CA за помилки |

Зміна ідентифікаторів/ключа дозволена тільки при порожній справній черзі; це захищає
історичні дані від переприв'язки чи непомітного перепідписання. Ідентичність і seed —
один валідований blob у Preferences namespace pasture4id/key identity. Мережеві
параметри — namespace pasture4/key config. При невдалому NVS commit RAM не змінюється.
Reset-config не стирає ключі, чергу чи чужі namespaces. При відсутній ідентичності
сенсори працюють, але записи не накопичуються; фіктивні ідентифікатори не підставляються.

NVS і LittleFS не шифруються; фізичний/локальний доступ довірений. Передавання ключа
через Serial не є захищеним каналом. Для справжнього пристрою provisioning виконувати
лише у довіреному локальному середовищі; не публікувати seed, історію Serial або flash.
У публічному Wokwi — виключно синтетичні UUID та загальновідомий тестовий ключ нижче.

Очікування між вимірами неблокувальне; DHT22 читається не частіше 2 секунд. Читання
датчика, підпис і запис flash синхронні. Deep sleep немає; економія енергії не вимірювалася.

## Складання й тести — PowerShell

З каталогу цього README, Python 3 та PlatformIO Core 6.2.0. Встановлення, якщо потрібно:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install platformio==6.2.0
$task4CorePath = Join-Path $env:USERPROFILE '.platformio'
New-Item -ItemType Directory -Force -Path $task4CorePath | Out-Null
$env:PLATFORMIO_CORE_DIR = (New-Object -ComObject Scripting.FileSystemObject).GetFolder($task4CorePath).ShortPath
.\.venv\Scripts\pio.exe run -e esp32dev
.\.venv\Scripts\pio.exe run -e esp32dev -t buildfs
.\.venv\Scripts\python.exe scripts/merge_firmware.py
```

Короткий ASCII-шлях обходить проблему GCC з кирилицею в Windows-профілі. Якщо 8.3
недоступне, використати власний короткий ASCII-каталог кешу, наприклад C:/pio-core.
GPIO15/34/35 незмінні. Залежності завантажуються тільки в ігноровані .pio та зовнішній
кеш: DHT sensor library for ESPx 1.19.0, Crypto 0.4.0, ArduinoJson 7.3.1, NimBLE-Arduino 2.3.6.
Preferences/LittleFS — складові Arduino ESP32 2.0.17; не встановлювати їх окремо.
Результат для симулятора — `.pio/build/esp32dev/firmware.merged.bin` (4 MB),
містить bootloader, partitions, app та початковий FS. **Повторне завантаження повного
образу створює початкову flash, не є тестом збереження черги; перевіряти саме restart.**

Native-тестам потрібен GCC. Варіант без зміни системного PATH:

```powershell
.\.venv\Scripts\pio.exe pkg install --global --tool platformio/toolchain-gccmingw32
$task4OriginalPath = $env:PATH
try {
    $env:PATH = (Join-Path $env:PLATFORMIO_CORE_DIR 'packages/toolchain-gccmingw32/bin') + ';' + $env:PATH
    .\.venv\Scripts\pio.exe test -e native
} finally { $env:PATH = $task4OriginalPath }
# Використовує встановлені залежності Task2, але не запускає його сервер/БД/pytest:
..\..\Task2\arkpz-pzpi-24-7-borysko-kyrylo-task2\.venv\Scripts\python.exe scripts/verify_telemetry.py
```

94 C++ тести: 75 попередніх і 19 BLE. Додані перевірки доступу, строку вікна,
повторних читань, MTU 23/24/64/185/247/517, пагінації, заповненої черги,
незмінності UUID/часу/deployment/підпису, паралельного HTTPS-видалення та відсутності BLE ACK.
Зібрана з MTU=23 сторінка додатково проходить RelayBatch DTO A24 та перевірку двох
підписів у Python; це не радіо чи HTTP-випробування A24. Перевірено RFC8032, точні канонічні
байти, межі/UTC, відмови сховища, квитанції, переповнення, незмінність повторів,
заблокований час, фізичні host-файли після нового екземпляра черги. Чотири C++ вектори
у .local/telemetry-vectors.jsonl перевіряються справжніми DTO/верифікатором Task2,
порівнюються з Python Ed25519 та мають вісім негативних перевірок підміни. Це не HTTP-приймання.

## Wokwi: оновлення та ручна перевірка

**Найточніший браузерний шлях без обов'язкової платної підписки:** відкрити
[ESP32 Custom Firmware](https://wokwi.com/projects/new/esp32), скопіювати незмінний
наш diagram.json, натиснути F1 у редакторі → Upload Firmware and Start Simulation,
вибрати локальний firmware.merged.bin. Цей файл не завантажувати в Git. Спосіб описаний
в [офіційній документації](https://docs.wokwi.com/guides/esp32#custom-application-firmware).
У VS Code wokwi.toml вказує на той самий повний образ; умови ліцензування розширення окремі.

Для звичайної браузерної збірки Arduino лишити sketch.ino порожнім; у корінь Wokwi
перенести всі наявні include/*.h та src/*.cpp зі збереженням імен (native_rng_guard.cpp
та host_client.cpp можна пропустити). Для цього етапу оновити main.cpp,
serial_commands.cpp, telemetry.h/.cpp, додати transmission.h/.cpp та esp_network.h/.cpp.
Для BLE також додати ble_protocol.h/.cpp та esp_ble.h/.cpp, оновити main.cpp,
telemetry.h/.cpp і libraries.txt. Інші власні файли залишаються потрібними.
Для етапу BLE рекомендується саме повний образ PlatformIO: браузерне Arduino-складання
не враховує наші security build_flags й може мати замалу app-партицію. Без SC-only
параметрів код відмовляє у відкритті BLE замість зниження захисту. Звичайне зчитування,
Serial та Wi-Fi не потребують відкриття BLE.
Library Manager: DHT sensor library for ESPx, Crypto (Rhys Weatherley), ArduinoJson, NimBLE-Arduino
із версіями libraries.txt. Локальні platformio.ini/partitions.csv браузерна Arduino-збірка
автоматично не використовує: її стандартна FS-партиція може відрізнятися. За помилки
LittleFS не вимикати перевірки й не форматувати непорожню flash — використати повний
образ. Браузерна збірка не доводить тотожності локальній PlatformIO-збірці.

Наступний сценарій UTC виконувати на початковому образі без мережевого налаштування.
Для повтору попередньо вимкнути Wi-Fi командою wifi "" "" та виконати restart, щоб
SNTP цього boot ще не встановив час. Спочатку збільшити інтервал:

```text
send-interval 3600
interval 3600
identity aaaaaaaa-aaaa-4aaa-8aaa-000000000100 aaaaaaaa-aaaa-4aaa-8aaa-000000000101 aaaaaaaa-aaaa-4aaa-8aaa-000000000102
sign-key 9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60
telemetry-info
sample
buffer-info
buffer-peek
```

Ключ вище — **опублікований RFC8032 вектор**, не використовувати для реальної станції.
Після завершеного sample очікуються 3 pending і жодного готового запису. Поточний UTC
отримати на комп'ютері: `[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()`, потім швидко
ввести `utc ЧИСЛО_З_КОМПЮТЕРА`. Не вводити буквально цю підказку чи старий epoch.
Повторити buffer-info (pending=0), buffer-peek та зберегти показані UUID/UTC/signature.

```text
restart
telemetry-info
buffer-info
buffer-peek
```

Очікується новий boot_id пристрою, але ті самі поля підписаного запису й черга.
Годинник нового запуску ще не прив'язаний. Після прогріву виконати sample, зачекати
на завершення, buffer-info: ще 3 pending. Зробити restart до utc: старі pending
мають бути позначені як невідновний час. Нова utc їх не перетворює на сучасні виміри.
`identity ...`/`sign-key ...` при непорожньому буфері мають бути відхилені.
Некоректні `utc -1`, `sign-key short` не змінюють налаштувань.

Для переповнення виконати interval 2 і дочекатися 64 записів: наступні відхиляються,
перший buffer-peek незмінний. Зменшити частоту назад interval 3600. Команди очищення
немає. Reset-config/CONFIRM перевіряє лише defaults 5/60 с, не видаляючи телеметрію.
Stop/Start чи перезавантаження вкладки можуть пересоздати flash; збереження між
окремими сесіями симулятора не гарантується.

## Wi-Fi, SNTP та HTTPS

Wi-Fi читає SSID/пароль з чинної конфігурації NVS. Перепідключення асинхронне,
із затримками 5/10/20/40/60 с; зміна wifi негайно перезапускає план підключення.
TLS вимагає SNTP у поточному boot, окремий токен і явно налаштований CA.
`server` приймає HTTPS origin, origin/api/v1 або точний URL маршруту; інші шляхи
діагностуються як непридатні. HTTP, userinfo, query/fragment і redirects не дозволені.
WiFiClientSecure перевіряє ланцюжок CA, hostname та строк сертифіката; insecure-режиму немає.

Секретний токен і відкритий CA — окремий атомарний blob namespace pasture4net/key network.
CA спочатку накопичується в RAM, потім перевіряється mbedTLS та зберігається.
Секретні ключі Ed25519 не надсилаються. NVS не шифрується: provisioning тільки через
довірений локальний Serial; реальні tokens/seed не вводити у публічний Wokwi.
Reset-config не стирає ідентичність, credentials чи чергу; очищені SSID/URL зупиняють відправлення.

Періодичний або ручний цикл надсилає ready-записи порціями по шість до спорожнення
підписаної частини черги; пауза між успішними порціями — 250 мс. Інтервал NVS визначає
наступний цикл. Повтор після помилки: 5/10/20/40/80/160/300 с, далі до 300 с; send
не обходить цей ліміт. Одночасно виконується тільки один запит. DNS/TLS/HTTP чекає
окреме FreeRTOS-завдання (connect 3 с, TLS handshake 4 с, HTTP I/O 5 с), а loop
продовжує Serial і збір. Підготовка підписаного пакета та flash I/O залишаються
короткими синхронними операціями; жорсткий real-time deadline не заявляється.
Відповідь обмежена 4096 байтами. Черга доступна тільки loop, worker має копію запиту.
Зміна URL/токена/CA під час очікування скасовує застосування старої квитанції.

Зразок налаштування для станції з доступом до свого сервера (заповнювати лише локально):

```text
wifi "SSID" "PASSWORD"
server "https://SERVER:PORT"
station-token STATION_TOKEN
network-info
```

CA вводиться без приватного ключа: tls-ca-begin, далі tls-ca-add з кожним фрагментом
Base64 DER кореневого сертифіката, потім tls-ca-save. Для PEM-файлу можна отримати
команди PowerShell (на екран потрапляє тільки відкритий CA):

```powershell
$task4CaPath = Read-Host 'Шлях до відкритого CA PEM'
$task4CaBody = ((Get-Content -LiteralPath $task4CaPath) | Where-Object { $_ -notmatch '^-----' }) -join ''
 'tls-ca-begin'
for ($task4Offset = 0; $task4Offset -lt $task4CaBody.Length; $task4Offset += 256) {
    'tls-ca-add ' + $task4CaBody.Substring($task4Offset, [Math]::Min(256, $task4CaBody.Length - $task4Offset))
}
 'tls-ca-save'
```

Після Wi-Fi й SNTP виконати sample, зачекати читання, buffer-info, send, network-info,
buffer-info. За підтвердження accepted/duplicate видаляються лише відповідні UUID.
Некоректний CA, відсутні налаштування або відмова сервера не очищають чергу.

## Безкоштовний браузерний Wokwi та локальний стенд

[Офіційна політика Wokwi Wi-Fi](https://docs.wokwi.com/guides/esp32-wifi#internet-access):
Public Gateway доступний усім, але не має доступу до локальної мережі; Private Gateway
для браузера вказаний як платний. Тому **безкоштовна браузерна ESP32 не з'єднується
з нашим localhost FastAPI**. Публічний tunnel/port forwarding не створюється.

У браузері можна окремо перевірити запуск нового firmware та:

```text
wifi "Wokwi-GUEST" ""
network-info
status
send
wifi "Absent-Demo-SSID" ""
network-info
sample
buffer-info
wifi "Wokwi-GUEST" ""
```

Очікувати діагностику з'єднання й SNTP за доступності NTP через шлюз. Без токена/CA
HTTPS не починається. Це ще не демонстрація доставки до локального Backend. Ручний
utc лишається estimated і не обходить вимогу SNTP для TLS у прошивці.

Для фактичної локальної інтеграції є env integration: C++ executable використовує ті самі
captureRecord, signRecord, TelemetryQueue, prepareBatch, applyReceipt. Тільки адаптери
середовища інші: host-файли замість ESP32 LittleFS, UTC ОС замість SNTP; Python stdlib
виконує HTTPS із CA/hostname verification. Це **не** випробування Wi-Fi/HTTPS віртуальної ESP32.
Координатор лише один; не запускати два процеси для того самого каталогу черги.

Потрібні Docker Desktop, локальний образ postgres:16 та налаштоване Python .venv Task3
із наявними залежностями сервера. Нових Python-залежностей не потрібно. Із каталогу Task4:

```powershell
# PLATFORMIO_CORE_DIR — короткий шлях із розділу складання.
$task4OriginalPath = $env:PATH
try {
    $env:PATH = (Join-Path $env:PLATFORMIO_CORE_DIR 'packages/toolchain-gccmingw32/bin') + ';' + $env:PATH
    .\.venv\Scripts\pio.exe run -e integration
} finally { $env:PATH = $task4OriginalPath }
$env:PYTHONUTF8 = '1'
..\..\Task3\arkpz-pzpi-24-7-borysko-kyrylo-task3\.venv\Scripts\python.exe scripts/run_integration.py
# Для ручного огляду окремого тимчасового вебстенда до Enter:
..\..\Task3\arkpz-pzpi-24-7-borysko-kyrylo-task3\.venv\Scripts\python.exe scripts/run_integration.py --hold
```

Скрипт створює тільки власний новий контейнер pasture-task4-test-UUID, PostgreSQL
pasture_lab3_test на випадковому loopback-порту та справжній FastAPI Task3 на HTTPS
localhost із тимчасовим CA. Використовує незмінні міграції й bootstrap/service/API
наявного Backend; .env та постійні pasture/pasture_lab3 не читає й не змінює.
Створює синтетичного адміністратора, пасовище, поїлку, станцію й історичне розміщення;
секрети передаються C++ через stdin, не argv/логи. Приватні TLS-файли — в системному
тимчасовому каталозі; незасекречені тестові записи черги — .local/integration-UUID.

13 автоматичних перевірок: міграція, C++ підписаний пакет, accepted=3, PostgreSQL commit,
неповна квитанція, втрачена відповідь/duplicate=3, недоступний endpoint, HTTP 401,
TLS hostname mismatch, чужий CA, відновлення з'єднання, рівно шість рядків без дублів
у БД/історії, захищені HTML overview/details із фактичними показниками.
Після завершення видаляє тільки створений ним контейнер; дані тестової БД не зберігаються.
--hold запитує пароль НОВОГО тестового користувача iot-admin@example.invalid без echo,
показує URL стенда. Для браузера потрібне явне довірення тимчасовому тестовому CA;
скрипт не встановлює системні сертифікати. Після Enter стенд закривається.

## BLE GATT — контракт для Task5

Залежність — [NimBLE-Arduino 2.3.6](https://github.com/h2zero/NimBLE-Arduino/tree/2.3.6),
завантажується тільки до кешу, без копій бібліотеки в Git. GPIO й партиції не змінено.
BLE за замовчуванням вимкнено; бібліотека ініціалізується лише за Serial-командою.

```text
ble-info
ble-open
ble-close
```

ble-open потребує налаштованої identity/key та придатного сховища. Відкриває рівно
120 с (не подовжується читанням), показує на довіреному локальному Serial випадковий
одноразовий шестизначний код. На телефоні ввести цей код через системне спарювання.
Немає типового/постійного PIN чи автоматичного погодження Numeric Comparison.
ble-info не повторює код. Закриття, restart або disconnect закінчують доступ; повторне
підключення потребує нового локального ble-open та коду. Постійне bonding не запитується.
Advertising — лише назва Pasture Monitor і UUID сервісу, без farm/station IDs або секретів.

PlatformIO вмикає одну BLE-лінію, MYNEWT_VAL_BLE_SM_SC_ONLY=1 та
MYNEWT_VAL_BLE_SM_LEGACY=0. Використовуються LE Secure Connections, MITM/Passkey Entry,
16-байтовий ключ шифрування; legacy/Just Works не надають доступу. Кожне читання/запис
знову перевіряє чинне вікно, connection handle, encryption/authentication і розмір ключа.
Це фізичний локальний дозвіл, не перевірка членства користувача: її при relay виконує
Backend. Не передаються Wi-Fi password, station token, seed/private key, фотографії чи налаштування.
Оператор має фізичний доступ до Serial; автономне польове provisioning/кнопка не реалізовані.

| Елемент | UUID | Доступ / обмеження |
| --- | --- | --- |
| Сервіс | `c8b10000-6d2f-4e89-9bd4-42ac3551a501` | Discovery лише у відкритому вікні |
| Information | `c8b10001-6d2f-4e89-9bd4-42ac3551a501` | READ, encryption + authentication; 20 байтів |
| Control | `c8b10002-6d2f-4e89-9bd4-42ac3551a501` | WRITE з відповіддю, encryption + authentication; до 8 байтів |
| Data | `c8b10003-6d2f-4e89-9bd4-42ac3551a501` | READ, encryption + authentication; до min(MTU−3,200) байтів |

Немає NOTIFY, CCCD, WRITE для даних або ACK/delete-характеристики. Android виконує
послідовні write-with-response/read, не запускаючи кілька команд одночасно.
Callbacks не читають LittleFS і не змінюють TelemetryQueue: Control потрапляє в RTOS-чергу
на одну команду, loop готує дані, read повертає тільки обмежений кеш. Під час обробки
Data має статус BUSY; телефон може повторювати READ із паузою (наприклад 50 мс).
Wi-Fi/HTTPS та збір даних продовжують працювати; їхнє реальне співіснування з BLE ще не перевірене.

### Information і Control

Information — рівно 20 байтів, без JSON/long-read:

| Зміщення | Розмір | Значення |
| --- | --- | --- |
| 0 | 1 | Версія 1 |
| 1 | 1 | bit0: є активний snapshot; решта 0 |
| 2 | 1 | Поточна кількість ready-записів (0–64) |
| 3 | 1 | Поточна кількість pending (без підписаного UTC) |
| 4 | 16 | station_id, байти UUID у звичайному hex/network порядку |

Багатобайтові числа в Control/Data — **unsigned little-endian**. UUID у Information
не перевертати як little-endian integer. Статистика Information оновлюється приблизно раз на 100 мс.

| Opcode | Байти запиту | Дія |
| --- | --- | --- |
| `01` SNAPSHOT | `01` | Фіксує список ready UUID і новий snapshot_id; Data стає маніфестом |
| `02` PAGE | `02 + snapshot_id:u32 + start_index:u16 + count:u8` | count 1–6, індекс у зафіксованому списку; Data стає JSON сторінкою, offset=0 |
| `03` CHUNK | `03 + snapshot_id:u32 + byte_offset:u16` | Вибрати зміщення в поточному JSON; наступний READ Data повертає фрагмент |

Будь-який інший opcode, неправильна довжина, індекс/MTU або застарілий snapshot_id
відхиляється; підтверджень приймання від телефона тут немає. Повтор READ/CHUNK
не просуває курсор і не змінює файли. SNAPSHOT навмисно створює новий ідентифікатор.

### Data: заголовок і JSON

| Зміщення | Розмір | Значення |
| --- | --- | --- |
| 0 | 1 | Версія 1 |
| 1 | 1 | Статус нижче |
| 2 | 4 | snapshot_id, для OK; при помилці 0 |
| 6 | 2 | byte_offset у поточному JSON |
| 8 | 2 | Повна довжина JSON у байтах, не більше 8192 |
| 10 | 2 | Довжина payload цього фрагмента |
| 12 | N | UTF-8 payload; N = min(MTU−3,200)−12 або залишок |

Для MTU 23 кадр до 20 байтів: 12 заголовка + до 8 даних. Для MTU 247 — до 200
байтів, 188 даних. Підтримується negotiated MTU 23–517; зміна MTU не змінює JSON.
Кінець: offset+payload_length == total_length; offset==total дозволений і повертає
порожній payload. На помилці — тільки 12-байтовий заголовок, жодних даних.

| Статус | Значення |
| --- | --- |
| 0 OK | Перевірити snapshot_id, offset, total та фактичну довжину; додати payload |
| 1 DENIED | Немає захищеного доступу |
| 2 INVALID_COMMAND | Неправильна команда/розмір/MTU |
| 3 NO_SNAPSHOT | Потрібен новий SNAPSHOT або передано застарілий id |
| 4 SNAPSHOT_CHANGED | Запис уже видалений за підтвердженням HTTPS; отримати новий SNAPSHOT |
| 5 INVALID_OFFSET | Зміщення поза документом |
| 6 STORAGE_ERROR | Непридатне сховище, чужа станція/господарство або непридатний підпис |
| 7 CLOSED | Вікно закрито/прострочено |
| 8 BUSY | loop ще обробляє Control; повторити READ, не додавати payload |

Маніфест після SNAPSHOT (UUID тут умовні):

```json
{"protocol":"pasture-ble-v1","farm_id":"F","station_id":"S","boot_id":"CURRENT_BOOT","snapshot_id":"124","ready":2,"pending":1,"page_limit":6}
```

Сторінка після PAGE:

```json
{"farm_id":"F","station_id":"S","snapshot_id":"124","page_start":0,"next_index":null,"items":["MeasurementInput objects"]}
```

items — **ті самі** об'єкти MeasurementInput, які надсилає HTTPS: id, deployment_id,
boot_id, sample_seq, metric_code, value, measured_at, quality, time_quality, signature.
Decimal/counter — рядки, signature — Base64, UTC та deployment збережені, новий boot_id
станції не підміняє boot_id історичного запису. Pending не експортуються.
У JSON не копіюється Identity або NVS. Нові/щойно підписані виміри не підмішуються
до списку snapshot; потрібен наступний SNAPSHOT. Якщо HTTPS встиг видалити ще не
зібрану сторінку — SNAPSHOT_CHANGED, без мовчазного пропуску. Уже зібрана сторінка
кешується незмінно до наступної PAGE/SNAPSHOT або закриття вікна.

### Протокол передавання телеметрії Android через A24

1. Локальний оператор відкриває вікно. Телефон знаходить сервіс, спарюється кодом,
   читає Information і звіряє station_id із доступним серверним реєстром.
2. SNAPSHOT → READ Data до OK → за CHUNK збирає весь маніфест. Не об'єднує різні snapshot_id,
   різні total_length або неправильні offset/довжини. Після втрати зв'язку створює новий сеанс.
3. PAGE(start=0,count=6) → CHUNK/READ до повного JSON, наступні PAGE за next_index до null.
   Сторінки перевіряє й зберігає локально за UUID без зміни значень/часу/підписів.
4. Із дозволом чинного учасника господарства надсилає HTTPS
   `POST /api/v1/farms/{farm_id}/measurements:batch`, UserBearer, тіло
   `{station_id,items,recovery_mode:false}`. BLE-метадані snapshot/page та farm_id у тіло
   не включаються. station token/private key телефонові не потрібні.
5. Backend перевіряє членство/ключ/історичне розміщення/UTC та підписи. Незмінні повтори
   стають duplicate; конфлікти не переписуються. Admin recovery — тільки явний окремий
   сценарій чинного A24, не обхід заборони для відкликаного ключа.
6. Телефон обробляє серверні UUID-квитанції для СВОЄЇ локальної черги. ESP32 **не видаляє**
   дані від читання або заяви телефона про успіх: A24-відгук не має серверної підписаної
   квитанції для перевірки offline-пристроєм. Коли ESP32 сам отримає HTTPS accepted/duplicate
   через A23, спільний механізм applyReceipt може видалити відповідні локальні файли.

Наслідок MVP: без подальшого Wi-Fi/HTTPS підтвердження буфер ESP32 може заповнитися
навіть після успішного relay. Старі дані не стираються, нові відхиляються з діагностикою.
Серверний підпис квитанцій, дистанційне очищення та довгострокове налаштування
довіри між пристроями залишаються поза межами MVP.

### Перевірки без радіо та майбутня ручна перевірка

З поточним native GCC у PATH:

```powershell
.\.venv\Scripts\pio.exe test -e native
..\..\Task2\arkpz-pzpi-24-7-borysko-kyrylo-task2\.venv\Scripts\python.exe scripts/verify_telemetry.py
.\.venv\Scripts\pio.exe run -e esp32dev
.\.venv\Scripts\pio.exe run -e esp32dev -t buildfs
.\.venv\Scripts\python.exe scripts/merge_firmware.py
```

Браузерний Wokwi не перевіряє BLE-радіо. Завантажити повний образ, залишити BLE закритим
і перевірити попередні сенсори, Serial та Wi-Fi/SNTP. ble-info/ble-close безпечні без
ініціалізації BLE. **Не використовувати ble-open у Wokwi як доказ спарювання чи доставки.**
На справжній платі знадобляться Android/інший GATT-клієнт із LE SC + Passkey Entry:
ble-open → знайти сервіс → спаритися → прочитати Information → передати `01` → зібрати
маніфест/сторінки через наведені бінарні команди. Повторне читання має лишати buffer-info
незмінним; після ble-close, disconnect або 120 с доступ закінчується. Це сценарій,
а не запис виконаної апаратної перевірки.

## Межі перевірки

Для поточного BLE-коду фактично виконані: збірка ESP32, 94 native-тести (75 попередніх
і 19 BLE), чотири міжмовні вектори та DTO A24/два підписи з відновленої MTU=23 сторінки.
BLE-доступ, MTU, snapshot/пагінація й недопустимість видалення перевірені як чиста C++ логіка.
Повний образ створюється наведеними buildfs/merge-командами, артефакти виключені з Git.
Попередні Wi-Fi/SNTP/reconnect, зчитування датчиків і відображення даних користувач
підтвердив на етапі 4; його 13 локальних HTTPS/PostgreSQL перевірок тут не повторювалися.
Немає фізичної ESP32: фактично НЕ перевірені advertising, LE SC/MITM спарювання,
BLE permissions, ATT MTU negotiation, час відгуку GATT, радіосумісність Wi-Fi/BLE,
ресурси heap під одночасним BLE/HTTPS та споживання енергії. Нова спільна прошивка
у браузерному Wokwi не дає змоги перевірити BLE-радіозв’язок. У Task5 ланцюг від кадрів
Task4 до реального A24 перевірено з тестовим транспортом і тимчасовим сервером.

Джерела: [Ed25519 Crypto](https://rweather.github.io/arduinolibs/classEd25519.html),
[Wokwi: application vs full image](https://docs.wokwi.com/vscode/project-config#esp32-application-image-vs-full-image),
[PlatformIO](https://docs.platformio.org/en/latest/core/installation/index.html),
[Preferences](https://docs.espressif.com/projects/arduino-esp32/en/latest/tutorials/preferences.html),
[Wi-Fi ESP32](https://docs.espressif.com/projects/arduino-esp32/en/latest/api/wifi.html).
