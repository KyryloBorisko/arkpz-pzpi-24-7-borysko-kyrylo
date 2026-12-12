# Бізнес-логіка: аналітика, плани й LLM

Task3 розширює єдиний сервер Task2. Підсумок: 26 таблиць/283 поля та 91 REST-операція A01–A47/B01–B44; head 0005_lab3_llm. У цьому документі — алгоритми, аналітичні/планувальні/LLM-таблиці та B01–B12. Базова БД — [Task2](../../Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/database-specification.md); адміністрування — [administration.md](administration.md).

## Аналітика: дані, формули, параметри та B01–B05

### Вхідні дані та часові межі

`as_of` обов'язковий, із часовим поясом, нормалізується в UTC; не раніше 1970-01-08 і не пізніше часу сервера. Це забезпечує фіксований момент аналізу без прихованого використання поточного часу в обчисленнях. `daily` — останні 24 години, `weekly` — останні 168 годин, а не календарні доба/тиждень. Обидва вікна напіввідкриті: `[as_of - тривалість, as_of)`.

Відбір виконується SQL з обов'язковими farm_id вимірювання і розміщення, спільними station_id/deployment_id, одним metric_code і ціллю історичного station_deployment. При переміщенні станції її попередні показники залишаються за старим об'єктом. Придатний час має належати `[starts_at, ends_at)`; відкрите ends_at не обмежує верхню межу. Архівування станції/об'єкта не приховує історію від чинних учасників господарства.

Найточніша ціль визначає належність: якщо deployment має water_point_id, точки належать лише цій поїлці; загальна серія пасовища використовує тільки deployment з water_point_id=NULL. Агрегування показників поїлок у пасовище не виконується. Різні metric_code ніколи не змішуються. Відповідність об'єкту означає місце вимірювання, а не поточне положення станції.

Додатково `received_at <= as_of` і `ingest_revision <= W`, де W — знімок farm.sync_revision. Пізно доставлена точка не вважається відомою до моменту отримання, а її свіжість рахується **виключно за measured_at**. Отже, історичний аналіз показує доступні тоді показники, а не всі пізніше завантажені дані. Це не повна реконструкція історії налаштувань: застосовуються поточні параметри, їхню версію й значення явно збережено у результаті.

### Якість і статистика

Придатна точка повинна мати quality=`valid`, time_quality=`synced` і коректний інтервал історичного розміщення. `suspect`, `estimated` та вихід за інтервал розміщення виключаються. Числові технічні діапазони, скінченність і три типи величин уже обмежені PostgreSQL/прийманням Task2; повторна криптографічна перевірка підпису в аналітиці не виконується. Позначка synced є заявленою якістю часу після штатного приймання, не незалежною перевіркою фізичного годинника ESP32.

Для n придатних точок: `count=n`, `min=min(v_i)`, `max=max(v_i)`, `mean=Σv_i/n`. Середнє арифметичне точок, не середнє за тривалістю. При n=0 числові статистики NULL; при n=1 min=max=mean. Відсутні години не заповнюються нулями або інтерполяцією. Вікно повертає також excluded_count та кількість виключень за причиною. Кожній виключеній точці призначається одна основна причина в порядку: інтервал розміщення, quality, time_quality.

#### Тенденція hourly-median-ols-v1

1. Розбити вікно на годинні інтервали від його початку. Для кожної непорожньої години обчислити медіану придатних значень; для парної кількості — середнє двох центральних. Одна година має однакову вагу незалежно від частоти надсилання.
2. Потрібні щонайменше три придатні вимірювання у трьох різних годинах. Інакше trend=`INSUFFICIENT_DATA`, slope_per_hour і trend_delta=NULL. Одна свіжа придатна точка може визначити NORMAL/WARNING, але не достатню тенденцію.
3. Для k годинних медіан y_j та номерів годин x_j:

   `b = (k·Σ(x_j·y_j) - Σx_j·Σy_j) / (k·Σ(x_j²) - (Σx_j)²)`

   `delta = b·(x_last - x_first)`

4. UP, якщо delta > epsilon; DOWN, якщо delta < -epsilon; інакше FLAT, включно з рівністю межі. epsilon налаштовується окремо для кожної величини, початково 0.100. Це допуск сумарної зміни, а не нахилу. Номери годин не стискаються при пропусках.

При значеннях 10, 20, 30 у трьох послідовних годинних інтервалах b=10 одиниць/годину, delta=20, тенденція UP. Для відсоткових величин b вимірюється у відсоткових пунктах/годину, delta — у відсоткових пунктах; для температури — °C/годину і °C. Вхідні значення/мінімум/максимум/середнє використовують одиниці %, %, °C відповідно.

Обчислення Decimal з точністю 40 цифр; рішення за неокругленими значеннями. Статистики зберігаються з 6 знаками, нахил/delta — з 9, ROUND_HALF_EVEN. Сортування timestamp/UUID і детерміновані правила вибору доказів усувають залежність від порядку SQL. При однаковому наборі даних, розміщень, параметрах, алгоритмі та as_of результати однакові; UUID/created_at нового запуску можуть відрізнятися.

### Параметри й стани

Параметри зберігаються у system_settings: scope=`farm`, farm_id поточного господарства, key=`analytics.parameters.v1`. До першого збереження API повертає source=`default`, version=0. PUT записує всі параметри одним об'єктом і вимагає expected_version; версія збільшується, застаріла версія дає 409. Пошкоджений JSON не замінюється мовчки дефолтами: 503 ANALYTICS_SETTINGS_INVALID; адміністратор може виправити PUT із поточною версією.

| Величина | Початковий демонстраційний поріг | Технічні межі налаштування |
|---|---|---|
| water_level_pct | minimum="20" | 0..100 % |
| soil_moisture_pct | minimum="25" | 0..100 % |
| air_temperature_c | maximum="32" | -80..100 °C |

Ці пороги — параметри навчального прототипу, не універсальні агрономічні норми. Допускаються minimum і/або maximum, minimum <= maximum; decimal передається рядком, без NaN/Infinity. Обов'язкові всі три типи величин; невідомі поля заборонені. epsilon 0..1000, не більше трьох десяткових знаків. max_age_minutes — ціле 1..1440, початково 60; bool не приймається. Верхня межа обрана для добового вікна прототипу.

Поточний стан в обох вікнах визначається останньою придатною відомою точкою до as_of, включно зі старішою за тиждень. Статистика і тенденція обчислюються окремо для кожного вікна, поточний стан може збігатися.

| Пріоритет перевірки | Стан | Причина |
|---|---|---|
| 1 | NO_DATA | NO_MEASUREMENTS або NO_USABLE_MEASUREMENTS |
| 2 | STALE | LAST_USABLE_TOO_OLD: вік measured_at перевищує max_age_minutes |
| 3 | WARNING | BELOW_MINIMUM або ABOVE_MAXIMUM за останнім свіжим придатним значенням |
| 4 | NORMAL | WITHIN_THRESHOLDS за наявності свіжого придатного значення |

Рівно 60 хвилин при початковому налаштуванні — ще свіже; рівно порогове значення — не відхилення. STALE має перевагу над пороговим WARNING. Непридатна нова точка не робить старий показник свіжим. За відсутності свіжого придатного значення NORMAL неможливий. NO_DATA/STALE не підміняються нулем. WARNING тут означає порогове відхилення, а не статистичну аномалію. Немає пріоритизації оглядів.

Докази: UUID останнього придатного вимірювання, станції/розміщення, value, measured_at/received_at, quality/time_quality; вік у секундах, застосований поріг, число годинних інтервалів і виключення. Для непорожнього вікна також наведено репрезентативні min/max/first/last вимірювання. Весь список телеметрії у JSON результату не дублюється.

### Нові таблиці та транзакції

Спільна історія: `0001_initial → 0002_lab3_foundation → 0003_lab3_analytics`. Нова міграція створює **тільки дві таблиці**, не редагує попередні. Разом 23 предметні таблиці; alembic_version окремо.

| Таблиця | Поля та призначення | Обмеження |
|---|---|---|
| analysis_runs | id, farm_id, requested_by, pasture_id, water_point_id, metric_code, as_of, watermark, settings_version, parameters, algorithm_version, created_at — 12 полів | UUID PK; UQ(farm_id,id); FK farm, user, membership, measurement_type та складені FK цілей у тому самому господарстві; finite times, невід'ємні версії, parameters object, непорожній algorithm; індекс farm/created_at/id |
| analysis_findings | id, farm_id, run_id, period, window_start, window_end, usable_count, excluded_count, minimum, maximum, mean, slope_per_hour, trend_delta, trend, state, reason_codes, evidence — 17 полів | UUID PK; складений FK farm/run; UQ(run,period); enum-like CHECK, кількості >=0, finite/ordered window; JSON array/object; узгоджені NULL/statistics/trend; індекс farm/run |

Зв'язки RESTRICT, SQLAlchemy run.findings/finding.run — явні viewonly. Numeric(14,6) для статистик, Numeric(24,9) для b/delta. parameters/evidence/reason_codes — JSONB, час — timestamptz. Чинне членство перевіряється сервісом; FK зберігає належність автора, не замінює перевірку активності.

Типізовані параметри зберігаються з версією у system_settings; їхній знімок у analysis_run забезпечує відтворюваність. Плани зберігаються в inspection_plans та inspection_plan_items. Аналіз виконується синхронно й не потребує фіктивного завдання maintenance_jobs.

Запуск аналізу й зміна параметрів повторно перевіряють членство/admin під тим самим farm lock, що застосовує Task2 для записів/телеметрії. Знімок W, дані, параметри, run, обидва findings і audit_events узгоджені в одній request-транзакції. При помилці — rollback без часткового результату. Сервіс не виконує прихованих commit. Сторонні прямі SQL-записи, які обходять штатний farm lock, не є підтримуваним конкурентним протоколом.

Обчислення обмежено 10000 кандидатів за сім діб на об'єкт/величину; при перевищенні 413, без мовчазного обрізання. Відбір останньої придатної точки/наявності даних охоплює всю історію, щоби відрізнити STALE від NO_DATA. Збережені результати й налаштування не збільшують W і не додають записи у farm_changes. Автоматична Android-синхронізація аналітики не надається; B05 є сторінками списку, не change feed.

### REST API і права

Префікс `P=/api/v1/farms/{farm_id}/analytics`.

| ID | Операція | Успіх | Права |
|---|---|---|---|
| B01 | GET P/settings | 200 AnalyticsSettingsRead | чинний admin/worker |
| B02 | PUT P/settings | 200 AnalyticsSettingsRead | admin |
| B03 | POST P/runs | 201 AnalyticsRunRead з двома findings | admin |
| B04 | GET P/runs/{run_id} | 200 AnalyticsRunRead | чинний admin/worker |
| B05 | GET P/runs?limit=50&cursor=... | 200 {items,next_cursor} | чинний admin/worker |

Ті самі підписані UserBearer JWT, перевірка активності користувача, членства й відклику токенів Task3. Системний operator без членства не обходить farm isolation. StationBearer не надає доступу до аналітики. Усі запити/відповіді JSON, десяткові результати — рядки. Збережені результати доступні лише в межах поточного господарства. Новий POST створює новий run; повтор не перезаписує попередній, окремого idempotency key тут немає.

B05: limit 1..100, підписаний курсор максимум 8192 символи, зв'язаний із користувачем/господарством/limit/resource, keyset created_at/id. Невідомі/повторні query-параметри відхиляються. Сторінки не гарантують незмінного списку при паралельному створенні запусків; для оновлення слід перечитати список з початку.

#### Приклади

GET P/settings до першого PUT:

```json
{"version":0,"source":"default","parameters":{"max_age_minutes":60,"thresholds":{"water_level_pct":{"minimum":"20","maximum":null,"trend_epsilon":"0.100"},"soil_moisture_pct":{"minimum":"25","maximum":null,"trend_epsilon":"0.100"},"air_temperature_c":{"minimum":null,"maximum":"32","trend_epsilon":"0.100"}}}}
```

PUT P/settings: `{"expected_version":0,"parameters":{...повний parameters з GET...}}`. Відповідь має той самий об'єкт parameters, version=1, source="farm". Для зміни лише freshness спочатку GET, оновити max_age_minutes, передати повний parameters та прочитану version.

POST P/runs:

```json
{"object_type":"pasture","object_id":"11111111-1111-4111-8111-111111111111","metric_code":"water_level_pct","as_of":"2026-12-01T12:00:00Z"}
```

UUID прикладовий; потрібен справжній доступний об'єкт. Для поїлки object_type="water_point". Схематична відповідь (UUID підставляються сервером):

```json
{"id":"...","farm_id":"...","object_type":"pasture","object_id":"...","metric_code":"water_level_pct","as_of":"2026-12-01T12:00:00Z","watermark":"8","settings_version":1,"algorithm_version":"hourly-median-ols-v1","created_at":"...","parameters":{"...":"знімок параметрів"},"findings":[{"period":"daily","window_start":"2026-11-30T12:00:00Z","window_end":"2026-12-01T12:00:00Z","usable_count":3,"excluded_count":0,"minimum":"29.000000","maximum":"32.000000","mean":"30.333333","slope_per_hour":"-1.500000000","trend_delta":"-3.000000000","trend":"DOWN","state":"NORMAL","reason_codes":["WITHIN_THRESHOLDS"],"evidence":{"...":"ідентифікатори, часові мітки та параметри"}},{"period":"weekly","...":"незалежна тижнева статистика"}]}
```

B04 повертає збережену відповідь B03 без перерахунку; зміна порогів не змінює попередній run. B05 повертає скорочені run без findings/parameters: `{"items":[{"id":"...","farm_id":"...","object_type":"pasture","object_id":"...","metric_code":"water_level_pct","as_of":"...","watermark":"8","settings_version":1,"algorithm_version":"hourly-median-ols-v1","created_at":"..."}],"next_cursor":null}`. Повні схеми й фактичні приклади генеруються в /docs, /openapi.json; наведені скорочення `...` пояснювальні, не запити для копіювання.

Помилки мають успадкований формат `{"error":{"code":"...","message":"...","details":{}}}`; details може бути null. 401 INVALID_CREDENTIALS — токен відсутній/недійсний/відкликаний; 403 FORBIDDEN — worker на B02/B03; 404 NOT_FOUND — відсутнє членство або чужий/відсутній об'єкт/run; 409 VERSION_CONFLICT — expected_version застаріла, details.current_version; 400 INVALID_CURSOR — пошкоджений/невідповідний курсор, 410 — прострочений; 413 ANALYTICS_LIMIT_EXCEEDED; 422 VALIDATION_ERROR — невідомі поля/величини, невалідні пороги, час, limit; 503 ANALYTICS_SETTINGS_INVALID — пошкоджені параметри, або успадкована помилка недоступності БД. Незареєстровані/неактивні користувачі не отримують доступу.

## Плани: бали, докази, зберігання та B06–B10

### Вхід і узгодженість доказів

Клієнт передає UUID плану, `as_of`, expected_settings_version і список analysis_run_ids. Для **кожного вибраного об’єкта потрібні рівно три аналізи**, по одному для water_level_pct, soil_moisture_pct, air_temperature_c. Відсутній аналіз не підміняється NO_DATA: спочатку створити справжній analysis_run через B03, який навіть за відсутності вимірювань збереже NO_DATA з null-доказом. Максимум 50 об’єктів/150 вхідних UUID. Повторення того самого UUID нормалізуються; два різні run однієї величини/об’єкта — 409 AMBIGUOUS_ANALYSIS.

Усі аналізи повинні належати господарству, мати вказаний as_of, поточний farm.sync_revision (W), поточні параметри/версію аналітики та підтримуваний алгоритм. Кожний run повинен містити daily/weekly finding з узгодженим поточним станом. Неповний набір — 409 ANALYSIS_INCOMPLETE; зміна телеметрії/реєстрів/проблем або аналітичних параметрів після знімків — 409 ANALYSIS_OUTDATED. Оновити весь набір B03, а не мовчки використати застарілі результати. Не вибирається довільний «останній» run з неоднозначного набору.

`as_of` — явний UTC-момент оцінки **телеметрії**, такий самий, як у вибраних аналізів. Можна відтворити історичну оцінку; план з минулим as_of не є твердженням про поточну свіжість показників. Для оперативного плану слід створити аналізи на актуальний as_of. За однакових вхідних знімків і параметрів бали/порядок/рекомендації однакові. Метадані нового плану можуть відрізнятися.

Проблеми є окремим **поточним** знімком під farm lock у явно повернутому `issues_as_of`, а не реконструкцією їхніх минулих станів на as_of телеметрії. До плану входять неархівовані issues зі статусом open/in_progress. Проблема ділянки не дублюється в усіх її поїлках; проблема поїлки не переноситься на пасовище. Проблема станції прив’язується до фактичного station_deployment на issues_as_of (`starts_at <= t < ends_at`). Після переміщення бонус стосується нового місця станції, а її попередні вимірювання залишаються у старому історичному об’єкті відповідно до analysis_run. Без чинного розміщення проблема станції не приписується вигаданому об’єкту. Загального списку неприкріплених проблем цей API не замінює.

Архівовані об’єкти/батьківські пасовища не включаються в нові плани: 409 OBJECT_UNAVAILABLE або ANALYSIS_OUTDATED, якщо змінилася W. Історичні плани продовжують читатися чинними учасниками.

### Балова модель max-base-confirmed-trend-v1

| Параметр | Початково | Застосування |
|---|---:|---|
| water_level_score | 60 | Свіжий пороговий WARNING рівня води, початково нижче 20% |
| soil_moisture_score | 35 | Свіжий пороговий WARNING вологості, початково нижче 25% |
| air_temperature_score | 30 | Свіжий пороговий WARNING температури, початково вище 32 °C |
| stale_score | 40 | STALE хоча б однієї величини |
| no_data_score | 45 | NO_DATA хоча б однієї величини |
| trend_bonus | 15 | Підтверджена несприятлива тенденція хоча б однієї свіжої величини |
| issue_bonus | 20 | Хоча б одна нерозв’язана проблема об’єкта/розміщеної станції |

Початкові пороги/60 хвилин та якість визначає аналітика B01–B05. Це демонстраційні параметри навчального прототипу, не універсальні сільськогосподарські норми. Ваги налаштовуються цілими числами 0..100, bool/float/невідомі поля відхиляються. Якщо в аналітиці змінено напрям порога (наприклад, задано maximum для води), відповідний фактичний WARNING використовує вагу тієї величини; причина зберігається як ABOVE_MAXIMUM/BELOW_MINIMUM, не називається помилково «низька вода».

Для об’єкта обчислити кандидати базових балів за daily finding кожної величини:

- WARNING → вага відповідної величини; зберегти фактичну порогову причину.
- STALE → stale_score; колишній пороговий стан не є свіжим відхиленням.
- NO_DATA → no_data_score; жодних штучних значень чи ідентифікаторів вимірювання.
- NORMAL → 0.

`base = max(0, усі застосовні базові кандидати)`

`score = min(100, max(0, base + trend_bonus_if_confirmed + issue_bonus_if_any))`

Декілька порогових WARNING/STАLE/NO_DATA **не додаються**. Наведені у reasons candidate_score пояснюють вибір максимуму; їх не слід сумувати. Обидва бонуси додаються не більш ніж один раз на об’єкт. Бонуси дозволені й за base=0; нульова налаштована вага не приховує саму причину.

Тенденція підтверджена, лише якщо **daily і weekly того самого metric_code** мають однаковий несприятливий UP/DOWN, кожне містить >=3 придатні точки, а поточний стан NORMAL/WARNING, тобто дані свіжі. Реальні finding уже вимагають >=3 годинних інтервали для визначеної тенденції. Падіння несприятливе за наявності minimum; зростання — maximum. Початково це DOWN води/вологості та UP температури. При двобічному порозі обидва напрями потенційно несприятливі. Неповна/суперечлива тенденція, FLAT або INSUFFICIENT_DATA — без бонусу. STALE/NO_DATA ніколи не отримують бонус тенденції цієї величини. Якщо інша величина свіжа й має підтверджену тенденцію, її бонус дозволений навіть за STALE/NO_DATA першої.

Якість врахована через придатність/свіжість analysis_findings: погані або estimated точки не створюють свіжого порогового WARNING і не беруть участі у тенденції. Якщо всі точки непридатні — NO_DATA. Якщо існує свіжа придатна точка поряд із виключеними, окремого вигаданого балу за якість немає; додається дія перевірки датчика/годинника/розміщення, зберігаються реальні exclusion_counts.

Приклади: вода WARNING 60 + підтверджена тенденція 15 + декілька проблем 20 = 95. Вода WARNING 60 + вологість WARNING 35 = 60 без бонусів. STALE води з давнім низьким значенням = 40, а не 60+40. NO_DATA всіх трьох величин = 45, не 135. Свіжі нормальні дані й одна проблема = 20. Без порушень/тенденцій/проблем = 0.

| Бал | Пріоритет |
|---|---|
| 0 | NONE |
| 1..29 | LOW |
| 30..59 | MEDIUM |
| 60..79 | HIGH |
| 80..100 | CRITICAL |

Сортування: score за спаданням, потім object_type за зростанням (`pasture`, `water_point`), потім UUID об’єкта за зростанням. Імена, порядок запиту, кількість однакових вимірювань і кількість проблем не змінюють розв’язання рівності. Один об’єкт має один item і один rank. NONE зберігається для прозорості охоплення; рекомендовано регулярний моніторинг, а не невідкладний виїзд.

### Докази та рекомендації

Елемент містить тип/UUID/знімок назви й коду об’єкта, score/priority, base_score, фактичні бонуси, список причин, три явні UUID analysis_run і повні знімки daily/weekly findings з їх справжніми UUID. У evidence збережені параметри й алгоритм аналізу, стан/тенденція/статистика, min/max/first/last/latest_usable вимірювання, station_id/deployment_id, measured_at та received_at, якість, виключення. Для NO_DATA latest_usable=null, вигадані дані не створюються. Докази зберігають вихідний час отримання, він не замінює час вимірювання.

Проблеми мають фактичні UUID, статус, версію, заголовок, opened_at/updated_at і, для станції, UUID використаного розміщення. Рекомендації — фіксовані українські рядки за кодами причин: перевірка порогового показника на місці; зв’язку/живлення; наявності/якості/часу телеметрії; причини тенденції; нерозв’язаних проблем. Повторені рекомендації усуваються й сортуються. LLM-текст, вигадані норми, автоматичні ремонтні дії або маршрут проїзду не формуються.

### Зберігання й міграція

`0001_initial → 0002_lab3_foundation → 0003_lab3_analytics → 0004_lab3_inspection_plans`.

Попередні міграції й 23 таблиці не редагуються. Додано **дві таблиці / 29 полів**, разом 25 предметних таблиць / 265 полів, службова alembic_version окремо.

| Таблиця | Поля | Обмеження |
|---|---|---|
| inspection_plans | farm_id, id, requested_by, request_hash, as_of, issues_as_of, watermark, settings_version, parameters, algorithm_version, created_at — 11 | PK(farm_id,id), FK farm і membership автора, hash 64hex, finite times, версії >=0, parameters JSON object; індекс farm/created/id |
| inspection_plan_items | id, farm_id, plan_id, rank, pasture_id, water_point_id, object_snapshot, water_analysis_run_id, soil_analysis_run_id, temperature_analysis_run_id, base_score, trend_bonus, issue_bonus, score, priority, reasons, evidence, recommended_actions — 18 | UUID PK; складені FK farm/plan, farm/pasture, farm/pasture/water, три farm/run; UQ farm/plan/rank; UQ farm/plan/pasture/water NULLS NOT DISTINCT; rank1..50; компоненти0..100; CHECK формули й відповідності priority; JSON object/array; індекс farm/plan |

Зв’язки SQLAlchemy plan.items/item.plan — viewonly; FK RESTRICT. Доменна відповідність metric/object/as_of кожного run перевіряється сервісом, складені FK додатково блокують міжгосподарські посилання прямим SQL. Всі три analysis_run мають власний FK, не лише список у JSON. Snapshot результатів/налаштувань не змінюється через API після створення. Адміністратор PostgreSQL із прямим записом не є частиною цього захисного протоколу.

Параметри балів повторно використовують system_settings: scope=farm, key=`planning.parameters.v1`, version0/default до першого PUT, далі CAS expected_version. Пошкоджені параметри дають 503 PLANNING_SETTINGS_INVALID, можуть бути виправлені PUT із відомою версією. Окремі таблиці політик/зв’язків/черги не потрібні; плани не змінюють inspections, issues, farm_changes або W.

Запис параметрів/плану повторно перевіряє admin під farm lock. Перевірка ревізії/джерел, читання проблем, створення plan/items/audit виконуються однією request-транзакцією. Помилка — повний rollback, прихованих commit немає. Не більше 1000 відповідних нерозв’язаних проблем; перевищення дає 413, без обрізання доказів.

### REST B06–B10

Префікс `P=/api/v1/farms/{farm_id}/inspection-plans`.

| ID | Операція | Успіх | Права |
|---|---|---|---|
| B06 | GET P/settings | 200 PlanningSettingsRead | чинний admin/worker |
| B07 | PUT P/settings | 200 PlanningSettingsRead | admin |
| B08 | POST P | 201 новий PlanRead, 200 повтор | admin |
| B09 | GET P/{plan_id} | 200 PlanRead | чинний admin/worker |
| B10 | GET P?limit=50&cursor=... | 200 {items,next_cursor} | чинний admin/worker |

Ті самі UserBearer JWT, активність користувача, відклик і членство. Системний operator без членства не обходить ізоляцію; StationBearer непридатний для цих операцій. Невідомий/чужий plan/run або господарство — 404. Історія доступна всім чинним учасникам свого господарства. B10: limit1..100, курсор до8192 символів, підписаний і зв’язаний із ресурсом/farm/user/limit; keyset created_at/id. Це список історії, не Android change feed і не незмінний snapshot сторінок при паралельних вставках.

#### Запити та відповіді

GET P/settings до першого збереження:

```json
{"version":0,"source":"default","parameters":{"water_level_score":60,"soil_moisture_score":35,"air_temperature_score":30,"stale_score":40,"no_data_score":45,"trend_bonus":15,"issue_bonus":20}}
```

PUT P/settings (повна заміна параметрів; відсутні поля отримують описані дефолти Pydantic):

```json
{"expected_version":0,"parameters":{"water_level_score":60,"soil_moisture_score":35,"air_temperature_score":30,"stale_score":40,"no_data_score":45,"trend_bonus":15,"issue_bonus":20}}
```

Відповідь 200: той самий parameters, version=1, source="farm". Повтор зі старою expected_version — 409 VERSION_CONFLICT з details.current_version. Зміна балів не перераховує збережені плани.

POST P (UUID аналізів у прикладі замінити на справжні три run одного об’єкта):

```json
{"id":"11111111-1111-4111-8111-111111111111","as_of":"2026-12-01T12:00:00Z","expected_settings_version":0,"analysis_run_ids":["22222222-2222-4222-8222-222222222222","33333333-3333-4333-8333-333333333333","44444444-4444-4444-8444-444444444444"]}
```

PlanRead містить id/farm_id/requested_by/as_of/issues_as_of/created_at/watermark(рядок)/settings_version/algorithm_version, parameters і items. Приклад змісту елемента: rank=1, object_type="pasture", score=95, priority="CRITICAL", base_score=60, trend_bonus=15, issue_bonus=20; reasons містить фактичний BELOW_MINIMUM з run/finding ID та два bonus; evidence.analysis містить три метрики з двома повними findings кожна, evidence.issues — реальні проблеми; recommended_actions — рядки правил. Повна схема відповіді у /docs і /openapi.json, фактична HTTP-відповідь перевірена tests/test_planning.py.

GET P/{id} повертає **ту саму** PlanRead без нового аналізу. GET P повертає скорочені PlanSummary без parameters/items: `{"items":[{"id":"...","farm_id":"...","requested_by":"...","as_of":"...","issues_as_of":"...","created_at":"...","watermark":"8","settings_version":0,"algorithm_version":"max-base-confirmed-trend-v1"}],"next_cursor":null}`. Трикрапки тут пояснювальні; для виконуваного прикладу використати демонстрацію нижче.

Ідемпотентність B08: UUID plan.id належить господарству. Канонічний SHA-256 включає as_of у UTC, expected_settings_version, відсортовані унікальні UUID аналізів та id. Той самий користувач/UUID/нормалізований запит повертає 200 із першим результатом, навіть після зміни налаштувань чи даних. Інший зміст або автор для того самого UUID — 409 IDEMPOTENCY_CONFLICT. Для нового плану потрібен новий UUID. Farm lock серіалізує одночасні повтори, тому створюються один план, один набір items і одна подія аудиту. Повтор перевіряє актуальні права перед поверненням snapshot.

Помилки — успадкований JSON `error.code/message/details`: 401 INVALID_CREDENTIALS, 403 FORBIDDEN, 404 NOT_FOUND, 409 VERSION_CONFLICT/IDEMPOTENCY_CONFLICT/ANALYSIS_OUTDATED/ANALYSIS_INCOMPLETE/AMBIGUOUS_ANALYSIS/OBJECT_UNAVAILABLE, 413 PLAN_LIMIT_EXCEEDED, 422 VALIDATION_ERROR, 400 INVALID_CURSOR, 410 прострочений курсор, 503 PLANNING_SETTINGS_INVALID/недоступна БД. Відсутні/зайві поля, naive/future as_of, понад150 UUID, невалідні бали або пагінація відхиляються.

## LLM: контекст, валідація, fallback та B11–B12

### Архітектура й провайдери

- `LLMProvider` — незалежний Python Protocol: name/model/external та generate(context) → JSON. Не отримує Session, токен користувача, Request або інструменти.
- `MockProvider` — детермінований вибір дозволеного тексту/додаткової дії без мережі; provider="mock", model="deterministic-mock-v1". Це **не реальна мовна модель**. Локальні DI fault-сценарії fabricated/error/timeout не доступні через HTTP-поля.
- `OpenAICompatibleProvider` — HTTPX POST до `{LLM_BASE_URL}/chat/completions`, messages system/user, JSON mode, max_completion_tokens4096, без streaming/tools/retries. Відповідь повинна завершитися finish_reason=stop, без refusal/tool_calls. Формат звірено з [Chat Completions API reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create). Сумісний провайдер має підтримувати використані поля; непідтримуваний формат веде до fallback.
- `context.py` — санітизація, каталог uk/en, fallback та перевірка grounding.
- `LLMService` — коротка reservation-транзакція → провайдер **без PostgreSQL Session** → коротке завершення → повторна авторизація читання.
- API має власну залежність без SessionDep: вона відкриває/закриває коротку транзакцію та викликає чинну current_user Task3 і IdentityService. JWT/відклик/членство не дублюються й не замінюються глобально.

### Межі текстової генерації

Для навчального прототипу використано **обмежений каталог**, а не неперевірений довільний переказ. Pydantic сама по собі не доводить правдивості вільного природномовного тексту. Тому пояснення повинно точно відповідати дозволеній фразі, сформованій зі станів справжніх findings; рекомендовані дії — дозволеному каталогу. Модель може додати безпечну дію на кшталт документування огляду або порівняння з ручним вимірюванням. Вільні числові твердження, діагнози чи нові агрономічні норми відхиляються.

Це свідоме обмеження дозволяє суворо забезпечити відсутність вигаданих фактів. Семантичну перевірку довільних перефразувань, переклад користувацьких описів і вільну генерацію плану не заявлено реалізованими. Результат рекомендативний; реальний LLM-виклик у модулі не виконувався.

### Контекст plan-evidence-catalog-v1

Контекст збирається зі справжніх ORM inspection_plan/items, відсортованих за rank. Дозволені поля:

- UUID плану, мова, as_of телеметрії та issues_as_of проблем.
- Фактичний UUID елемента, тип/UUID об’єкта, незмінні rank/score/priority — лише для читання. Новий reference_items у відповіді пов’язує UUID елементів із незмінним контрактом B09.
- Коди трьох величин, стани, daily/weekly тенденції, кількості придатних/виключених точок.
- latest_usable: UUID, value, measured_at, received_at, quality/time_quality або null. Час отримання не підміняє час вимірювання.
- Справжні UUID analysis_run, daily/weekly finding, latest measurement і до16 нерозв’язаних issues на елемент; кількість усіх проблем зберігається. Для пояснення бонусу достатньо цього піднабору, повні докази залишаються у B09.
- Дозволені пояснення/дії та обов’язкові попередження відповідної мови.

**Не передаються** користувачі/імена/email, авторство, паролі/токени/хеші, приватні ключі, підписи, hardware UID, фотографії/шляхи, координати, назви/коди об’єктів, заголовки/описи/коментарі проблем. Користувацькі тексти вважаються недовіреними даними й взагалі не включаються в prompt. System message додатково визначає весь контекст як дані, не інструкції. Інструменти/function calling/виконання команд моделі не надаються.

Ліміт контексту — **65536 UTF-8 bytes**. Перевищення означає CONTEXT_TOO_LARGE та локальний fallback **без мережі**, без мовчазного вилучення об’єктів. Завеликий context не зберігається у таблиці; зберігаються його SHA-256, version, reference_items і сформований локальний результат. Pending завжди має збережений обмежений контекст для відновлення.

### Відповідь і перевірка доказів

`LLMReply = {language, items}`; кожний item має тільки item_id, explanation, recommended_actions, evidence_ids, warnings. Pydantic extra=forbid, обмеження розмірів рядків/списків, UUID та uk/en. Поля score/priority/rank/object_id у відповіді моделі заборонені. Reference_items у зовнішній відповіді додає виключно сервер із початкового плану.

Додаткові перевірки:

1. Рівно стільки ж елементів, та сама мова, UUID і порядок, що у контексті.
2. Множина evidence_ids точно дорівнює дозволеним ідентифікаторам **цього** item; дублі заборонені. Справжній UUID іншого елемента теж неприйнятний.
3. Пояснення є дозволеною фактичною фразою, дії містять усі required_actions й лише allowed_actions, без повторів.
4. Попередження точно відповідають required_warnings: NO_DATA/STALE, недостатність тенденції, виключені непридатні точки й завжди повідомлення про snapshot на as_of. Відсутні дані не можуть перетворитися на NORMAL.
5. Сирий результат до65536 bytes, максимум50 items; мережевий JSON із повторними ключами відхиляється. Невідомі інструменти/відмова/обрізана відповідь теж не приймаються.

Провайдер отримує deepcopy контексту, тому його випадкова зміна не змінює еталон перевірки. У БД не зберігаються сирі неперевірені відповіді, HTTP body помилки або текст винятку. Validation містить code/ passed і безпечні діагностичні метадані за інструкцією `runbook.md`; зберігається перевірений результат або локальний fallback.

### Fallback, ідемпотентність і час

Причини fallback: LLM_DISABLED, MISSING_KEY, EXTERNAL_NOT_AUTHORIZED, CONTEXT_TOO_LARGE, PROVIDER_TIMEOUT/ERROR/INVALID_RESPONSE/RESPONSE_TOO_LARGE, SCHEMA_INVALID, EVIDENCE_MISMATCH, ITEM_ORDER_OR_ID, UNSUPPORTED_CLAIM/ACTION, WARNINGS_MISMATCH, LANGUAGE_OR_COVERAGE, INVALID_RESPONSE, LEASE_EXPIRED. Відповідь має status=fallback, validation.passed=false й причину; це не маскується під успіх моделі.

Fallback локально формує пояснення/попередження та обов’язкові дії за тими самими детермінованими доказами, мовою запиту. Початкові score/priority/rank, вимірювання та сам план не змінюються. Навіть прийнятий Mock явно позначений provider=mock.

Один client-generated UUID generation у господарстві. Нормалізований запит включає id/language/allow_external; plan_id та автор перевіряються окремо. Той самий UUID/автор/зміст/план → попередній результат200 або pending202, без нового провайдера. Інший зміст/план/автор →409 IDEMPOTENCY_CONFLICT. Зміна конфігурації не змушує повторно виконати старий UUID. Для нової генерації потрібен новий UUID.

Reservation під farm lock перевіряє чинного admin/план, ліміти та записує pending; COMMIT/close перед очікуванням провайдера. Одночасно дозволена одна pending на план, незалежно від мови; це додатково забезпечено partial UNIQUE. Інший UUID активного плану →409 GENERATION_IN_PROGRESS. Типово до3 нових генерацій/план/годину, до20/господарство/годину та інтервал10 секунд для плану. У ліміти входять fallback і pending, повтор того самого UUID не витрачає нової спроби. Перевищення →429 LLM_RATE_LIMIT. Демонстрація/тести локально DI задають нульовий інтервал і до10 для п’яти сценаріїв; публічного endpoint зміни лімітів немає.

Після провайдера коротка внутрішня транзакція блокує farm і завершує **лише власну pending reservation**. Відклик прав під час уже розпочатого виклику не відміняє витрачений зовнішній запит; результат може бути збережений внутрішньо, але перед поверненням JWT/членство повторно перевіряються. Відкликаний токен отримує401, колишній учасник404. На подальші запити діє звичайна авторизація.

Pending має expires_at = created_at + 3·timeout +30 секунд. Якщо процес перервався, наступний GET або POST цього плану відновлює прострочену reservation як fallback LEASE_EXPIRED із збереженого контексту, без повтору мережі. Пізня відповідь не перезаписує вже завершений fallback. Немає фонового watchdog: до наступного запиту запис може залишатися pending.

HTTPX timeout1..60 секунд для I/O; додатково перевіряється elapsed при читанні chunks. Це не обіцянка примусового переривання довільного стороннього Python-плагіна. Умови провайдера можуть передбачати оплату запиту, що вже дійшов до нього до локального timeout; exactly-once billing не гарантується. Автоматичних повторних зовнішніх викликів немає.

### Таблиця й міграція

Спільний head — **0005_lab3_llm**, down_revision=0004_lab3_inspection_plans. Додається тільки **llm_generations**, 18 полів; разом26 предметних таблиць/283 поля, alembic_version окремо. Міграції0001–0004 і попередні таблиці не змінюються.

Поля: farm_id, id, plan_id, requested_by, language, request_hash, provider, model, status, context_version, context_hash, context, reference_items, validation, result, created_at, expires_at, completed_at. JSONB для контексту/результату/перевірки, timestamptz для часу. PK(farm_id,id), складені FK farm/plan і farm/автор-membership, enum-like CHECK, SHA-25664hex, finite/ordered times, узгоджені pending/result/completed_at, JSON shapes; індекси farm/time, farm/plan/time та partial UNIQUE pending(farm,plan). Явний viewonly generation.plan.

Зберігаються лише назва провайдера й моделі; URL і API-ключ не зберігаються. AuditEvent містить технічний статус/код/провайдера без тексту відповіді/секретів. Записи генерацій не змінюють W/farm_changes. Політика retention/видалення доповнень поки не реалізована.

### REST API B11–B12

Префікс `P=/api/v1/farms/{farm_id}/inspection-plans/{plan_id}/llm-generations`.

| ID | Операція | Успіх | Права |
|---|---|---|---|
| B11 | POST P | 201 створено, 200 повтор, 202 уже pending | чинний admin |
| B12 | GET P/{generation_id} | 200, також може містити pending/result=null | чинний admin/worker |

Той самий UserBearer JWT/відклик, farm membership; operator без членства не обходить ізоляцію, StationBearer не підходить. Нові маршрути не використовують довгоживу SessionDep. API не дозволяє вибирати URL/модель/провайдера або fault-сценарій через JSON.

Приклад B11 (UUID новий на кожний свідомий новий запит):

```json
{"id":"11111111-1111-4111-8111-111111111111","language":"uk","allow_external":false}
```

GenerationRead містить id/plan_id/language/provider/model/status/context_version/context_hash/created_at/expires_at/completed_at, validation, reference_items та result. Приклад змісту успішної Mock-відповіді: provider="mock", model="deterministic-mock-v1", status="succeeded", validation={"passed":true,"code":"OK"}; reference_items містить оригінальні item_id/object_id/type/rank/score/priority; result={"language":"uk","items":[{"item_id":"фактичний UUID","explanation":"Підстави перевірки: ...","recommended_actions":["дозволені дії"],"evidence_ids":["фактичні UUID цього елемента"],"warnings":["обов’язкові попередження"]}]}. Це пояснювальне скорочення; повний контракт у /docs і /openapi.json, виконуваний приклад нижче.

За вимкненої LLM такий самий запит201 повертає status="fallback", provider="disabled", validation={"passed":false,"code":"LLM_DISABLED"}, result з локальними правилами. B12 повертає цей запис без нового виклику. Невідомі/чужі господарство/план/generation →404; немає JWT/відкликаний →401; worker POST →403; конфлікт UUID/активна генерація/пошкоджений початковий план →409; ліміти →429; JSON/мова/UUID/зайві поля →422. Помилки провайдера є збереженим fallback, не500. Недоступність БД не маскується під успішний запис.
