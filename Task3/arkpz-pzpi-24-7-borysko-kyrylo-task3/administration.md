# Адміністрування, безпека та експлуатаційні контракти

Системний оператор і адміністратор господарства мають різні області доступу. Авторизація й членство перевіряються сервером у кожному запиті. У цьому документі — базові таблиці Task3, B13–B44, правила вебсесій, backup/JSON/TLS та вебмаршрути. Команди й налаштування — [runbook.md](runbook.md).

## Базові таблиці, історія міграцій і відклик токенів

### Склад та обмеження таблиць

Типи UUID, bigint, timestamptz, JSONB; усі зв'язки з users/farms ведуть до незмінних таблиць Task2. FK мають RESTRICT, історія авторства фізично не каскадується. Часи перевіряються на finite; JSONB-поля є об'єктами.

| Таблиця | Поля | Ключі, обмеження й індекси |
|---|---|---|
| system_role_assignments | user_id, role, is_active, granted_by, granted_at | PK(user_id,role); role лише operator; FK обох користувачів; viewonly user/grantor |
| user_security_state | user_id, token_cutoff, security_version, updated_at | PK/FK user_id; обидва лічильники >=0; cutoff у UTC Unix seconds; відсутній рядок означає відсутність додаткового відклику |
| admin_web_sessions | id, token_digest, user_id, security_version, created_at, expires_at, revoked_at | PK id; UNIQUE digest, лише 64 hex; FK user_id; expiry після створення, revocation не раніше створення; індекс user_id/expires_at |
| system_settings | id, scope, farm_id, key, value, version, changed_by, updated_at | PK id; scope system із NULL farm або farm із FK; непорожній key, version>=1; UNIQUE NULLS NOT DISTINCT(scope,farm_id,key) |
| audit_events | id, farm_id, actor_id, action, target_type, target_id, outcome, details, created_at | PK id; FK farm/actor, непорожні action/target_type; outcome success/failure; індекси farm/time/id та actor/time; UPDATE/DELETE/TRUNCATE відхиляються тригерами SQLSTATE42501 |
| maintenance_jobs | id, farm_id, requested_by, job_type, state, priority, attempts, max_attempts, idempotency_key, payload, result, error_code, created_at, available_at, started_at, completed_at, lease_owner, lease_expires_at | PK id; FK farm/requester; перевірені типи/стани, priority0..100, 1..10 спроб; running потребує повної оренди та started_at, інші стани не мають оренди; кінцеві стани мають completed_at; частковий pending-індекс і UNIQUE ідемпотентності з NULLS NOT DISTINCT |

Виконавець maintenance_jobs, журнал адміністративних дій та дозволені налаштування описані у [administration.md](administration.md) і [administration.md](administration.md). Секрети не зберігаються у system_settings або audit_events.

### Спільна історія та транзакції

0001_initial завантажується зі свого справжнього шляху у Task2. Нова 0002 містить зафіксований DDL і не імпортує ORM для створення схеми. Downgrade до 0001 видаляє тільки шість нових таблиць/функцію тригерів. Повний downgrade до base перевіряється виключно всередині транзакції на тимчасовій тестовій БД. Міграції не виконуються на startup застосунку.

Використовуються наявні Database/sessionmaker та межі транзакцій Task2. CLI сам відкриває транзакцію й друкує успіх після commit. Сервіси не приховують commit усередині операції: їх можна атомарно об'єднувати й перевіряти rollback. Bootstrap серіалізований advisory transaction lock. Відклик блокує users до створення першого security_state: дві конкурентні операції не втрачають security_version і не конфліктують при першому INSERT.

### Рішення щодо авторизації

Початковий проєкт припускав додатковий JWT claim із версією безпеки. У Task2 A01 безпосередньо викликає існуючий IdentityService, а стандартна залежність не видає токени. Для claim-version знадобився б окремий адаптер видачі A01. Використано простіший сумісний механізм: порівняння вже наявного підписаного iat з token_cutoff. A01 не замінюється й не дублюється; формат токена та JSON-відповідь збережені.

Factory Task3 встановлює app.dependency_overrides тільки у своєму екземплярі FastAPI для початкової current_user. Перевірка виконує стандартну автентифікацію Task2, повторно перевіряє підпис/claims і читає cutoff у тій самій request Session. Усі користувацькі маршрути, включно з A45/A46, проходять цю залежність. StationBearer не замінюється. Новий код помилки не вводиться: відкликаний токен отримує наявний 401 INVALID_CREDENTIALS та стандартний формат помилки.

Межа секундної точності документована в README. Відклик має вплив після commit на наступні HTTP-запити; уже допущена транзакція чи розпочатий offline batch не переривається. Активність користувача та членство продовжує перевіряти Task2. Оператор не обходить ізоляцію господарств. Видавання, завершення й відклик серверних вебсесій описані у [administration.md](administration.md).

## Матриця прав, користувачі, станції, налаштування та B13–B37

### Матриця повноважень

| Функція | Системний operator | Admin господарства | Worker |
|---|---|---|---|
| Облікові записи, пароль, глобальний відклик токенів | Так | Ні | Ні |
| Призначення/відклик operator | Так, із підтвердженням пароля | Ні | Ні |
| Глобальна зміна членства B24 | Так, явний глобальний маршрут | Ні | Ні |
| Список/зміна членства B22/B23 | Лише якщо сам має farm admin | Власне господарство | Ні |
| Стани/токени/ключі станцій | Лише якщо сам має farm admin | Власне господарство | Ні |
| Глобальні параметри/моніторинг/журнал | Так | Ні | Ні |
| Моніторинг/журнал господарства | Лише якщо сам має farm admin | Власне господарство | Ні |
| Readiness | Публічний мінімальний GET | Так | Так |

Operator не є неявним учасником усіх господарств і не отримує доступу до їх телеметрії через звичайні farm API. B24 явно дозволяє глобальне адміністрування членства й первинне призначення іншого farm admin. Farm admin не створює глобальні акаунти, не змінює email/пароль/активність спільного користувача і не відкликає його токени для інших господарств. Для додавання використовує відомий UUID активного користувача; глобальний каталог користувачів йому недоступний.

Усі захищені запити перевіряють чинний UserBearer JWT, активність акаунта, token_cutoff та поточні роль/членство. Перед записом перевірки повторюються після адміністративного guard. Господарські ролі не беруться з JWT claims і змінюють доступ наступним запитом із тим самим невідкликаним токеном; зміна глобальних повноважень operator додатково відкликає старі JWT. Припинення членства дає404 для господарства, залишаючи доступ користувача до інших господарств. Глобальна деактивація/відклик/скидання пароля дають401 на захищених маршрутах.

### Акаунти й безпека паролів

Створення: клієнтський UUID, нормалізований email, непорожнє display_name, locale uk/en і приватний початковий пароль12..1024 символів. Використовується наявний hash_password/verify_password — Argon2id, не новий алгоритм. Новий користувач не отримує operator або членство автоматично. Повтор того самого UUID за незмінних полів/пароля повертає200; конфлікт UUID/email —409. Сервер не повертає пароль, password_hash або secret state.

Дозволене редагування тільки email/display_name/locale. is_active змінюється окремо; роль operator — окремо. Редагування профілю, зміна активності/повноважень, reset і revoke відкликають попередні токени та підвищують security_version атомарно з аудитом. При повторному ввімкненні акаунта збережені членства/призначення ролей не зникають; старі JWT залишаються відкликаними.

Password reset вимагає **поточний пароль оператора** і новий приватний пароль користувача; неправильне підтвердження —403 REAUTH_REQUIRED. Новий пароль передається лише в захищеному запиті, хешується й не потрапляє у відповідь/аудит. Старі токени/вебсесії відкликаються тією самою транзакцією. Надсилання паролів або reset-посилань поштою не реалізоване; узгоджена позасистемна приватна доставка лишається оператору.

Збережено секунду точності JWT Task2: cutoff=max(previous,now_seconds+1). Після reset/revoke/редагування новий вхід для подальших захищених запитів виконувати після cutoff, зазвичай до однієї секунди. Сам A01 не дублюється. Уже допущені запити не скасовуються; наступні проходять повторну перевірку БД.

### Членство, останні адміністратори та конкурентність

FarmMembership зберігається фізично: role admin/worker, is_active. Припинення/відновлення не видаляє історію FK і не переписує joined_at. Поточний стан та зміни простежуються через audit_events.

Не можна понизити/припинити членство останнього **чинного** farm admin: враховано і is_active membership, і is_active user. Глобальна деактивація користувача перевіряє всі його господарства й так само блокується, якщо залишить будь-яке без адміністратора. Спочатку оператор має призначити заміну через B24. Не можна відкликати роль/деактивувати останнього чинного operator — також з урахуванням активності акаунта. Неактивні акаунти не є запасними адміністраторами.

Самопідвищення/самовідновлення власного членства через B23/B24 заборонено, навіть глобальному operator; worker не має доступу до зміни ролей. Власне пониження/припинення дозволено лише за наявності іншого чинного адміністратора. Призначення operator вимагає чинного operator та його пароля. Неактивному користувачу не призначається чинна роль/членство.

Для нового адміністративного запису порядок блокувань: `pg_advisory_xact_lock(73100301)` (той самий, що bootstrap), потім farms за UUID, потім цільовий users FOR UPDATE. Цей простий guard серіалізує адміністративні зміни прототипу й захищає від одночасного видалення двох «останніх» адміністраторів/операторів. Попередня farm-авторизація нових маршрутів не бере farm write lock перед guard, щоб не створити зворотний порядок блокувань. Старі маршрути не змінюються.

CAS: усі адміністративні записи існуючого стану вимагають expected_version, інакше422. Застаріла версія —409 VERSION_CONFLICT з current_version. Акаунт/роль operator використовують user_security_state.security_version, станція — stations.version, global setting — system_settings.version. Членство використовує зарезервований farm setting `admin.membership.<user_uuid>` з монотонною version; успадковане членство без такого запису має version0, перша зміна —1. Це також захищає від ABA role/state, а не лише порівнює хеш поточних полів. Новий reserved setting не доступний через звичайний settings API. Локальний довірений прямий SQL, який обходить guard, не є підтримуваним конкурентним протоколом.

### Станції, токени й історія

Станції створюються наявним A18 із Ed25519 public_key; адміністративний модуль не змінює ключ і hardware UID. Первинна видача B26 можлива лише коли token_digest=NULL і джерело не завершено/не відкликано; станція залишається неактивною до B28. Активація потребує виданого токена. Ротація B27 потребує наявного токена: старий digest одразу замінюється, старий токен більше не автентифікується. Токен станції незалежний від UserBearer.

**Виняток для необхідної видачі credentials:** тільки B26/B27 повертають новий plaintext token один раз, авторизованому farm admin, з Cache-Control:no-store і Pragma:no-cache. Це не пароль користувача. Звичайні списки/стани/аудит/моніторинг не містять token або token_digest. Повтор старої expected_version дає409 без повторного показу секрету; при втраті відповіді прочитати version і свідомо виконати ротацію. Токен зберігається лише digest у stations; секрет не додається в farm_changes.

Деактивація фіксує deactivated_at, вимикає джерело й прибирає token_digest, зберігаючи public_key/розміщення/історію. За погодженим Task2 протоколом це **завершене джерело**, не тимчасова пауза. Повторна активація/нове розміщення такого джерела не відкриваються. Admin recovery через чинний A24 залишається: автентифікований farm admin, справжній підпис, історичний deployment та measured_at < deactivated_at. Не переписується час вимірювання й не підміняється станція.

B29 відкликає скомпрометований ключ назавжди: key_revoked_at, inactive, deactivated_at, token_digest=NULL. Навіть admin recovery більше не приймає дані цього ключа. Відклик не можна скасувати через B28/B26/B27 або старий PATCH (він не змінює public_key). UNIQUE(public_key) збереженого запису не дозволяє зареєструвати той самий скомпрометований ключ в іншій станції. Нове обладнання/ідентичність з новим ключем реєструється окремо; перевидача ключа зі стиранням історії не реалізована.

Кожна фактична зміна станції підвищує version, записує безпечний station upsert у наявний farm_changes та відповідний audit_event. Значення token_digest виключає наявний serializer Task2. Адміністративні дії не змінюють вимірювання/часові інтервали deployment.

### Глобальні й господарські налаштування

B30/B31 дозволяють лише два scope=system ключі:

| Ключ | Початкове значення | Діапазон | Використання |
|---|---:|---|---|
| monitoring.activity_window_hours |24|1..168|Статистика створених analysis_runs/LLM-генерацій за останнє вікно |
| monitoring.job_overdue_minutes |15|1..1440|Попередження про прострочене очікування pending job |

Значення зберігається як JSON object `{"value":24}`, version0/default до першого PUT, далі1,2… CAS. int strict: bool/float/невідомі поля відхиляються. Зміна записується з актором/часом/версією в аудиті. Пошкоджений параметр у БД не замінюється мовчки дефолтом —503 SETTINGS_INVALID; відновлення такого нетипового пошкодження через прямий доступ БД не входить у звичайний API.

Секрети оточення, DB URL, ключі LLM/JWT, параметри HTTPS не є settings і не повертаються/не редагуються тут. Господарські analytics.parameters.v1 та planning.parameters.v1 залишаються B01/B02 і B06/B07. Reserved admin.membership.* не є користувацьким параметром. Немає дублюючого універсального endpoint запису довільного system_settings.

### Моніторинг і незмінний журнал

B33 — мінімальний публічний GET readiness: server=up, postgres=available/unavailable, checked_at UTC;200 або503. Він не повертає URI, версію PostgreSQL, лічильники або exception text. Захищений моніторинг при недоступній БД не може обійти DB-авторизацію: повертається503, а не вигаданий успіх.

B32 дає системному operator глобальні агрегати, B34 farm admin — тільки своє господарство: кількість акаунтів/активних акаунтів, активних членств/effective_users (обидві активності), станцій/active/key_revoked, analysis_runs за activity window, LLM counts за статусом. Background jobs: counts та до10 останніх із UUID/type/state/attempts, has_error й безпечним кодом JOB_FAILED/LEASE_EXPIRED/PENDING_OVERDUE; raw error_code/payload/result не повертаються. worker_implemented=false: таблиця доступна, виконавців завдань ще немає.

B25/B35 повертають стани станцій і свіжість трьох величин. Використовуються останні valid/synced точки з правильного історичного deployment, measured_at/received_at <= checked_at. Вік рахується за measured_at; max_age_minutes береться з поточних B01-параметрів господарства (типово60). Показано справжні measurement/deployment/object UUID, value і обидва часи; bad/estimated не роблять станцію свіжою. На рівні величини FRESH/STALE/NO_DATA; станція FRESH лише якщо всі три свіжі, NO_DATA якщо жодної придатної, інакше STALE. Це повнота/свіжість телеметрії, **не** пороговий NORMAL і не заміна B03. Стан inactive/revoked показано окремо від віку історичних даних.

Значущі зміни користувача/оператора/членства/налаштувань/станції та відклики мають audit_events: actor_id, UTC created_at, action, target_type/id, farm_id за господарської дії та безпечні details. Паролі, digest, токени, ключі, operator_password, email/display_name-значення і тіла запитів не журналюються; для профілю — лише назви змінених полів. Global події акаунта видимі тільки operator, не farm admin одного з господарств користувача.

B36 — глобальний журнал, B37 — тільки farm_id із шляху. Фільтри actor_id/action/target_type/outcome/from_time/to_time, у B36 також farm_id. details проєктується на дозволені технічні поля; довільні payload/description не повертаються. Порядок (created_at,id) за зростанням, часове вікно [from_time,to_time). Аудит цього модуля фіксує успішні адміністративні зміни; повне журналювання всіх GET/відмов у доступі не є окремо реалізованим security-log. UPDATE/DELETE/TRUNCATE аудиту залишаються заборонені наявними PostgreSQL-тригерами; endpoint зміни/очищення журналу немає. DB superuser поза цією моделлю загроз.

### REST-операції

Усі шляхи мають префікс `/api/v1`. O — system operator, F — farm admin, P — публічний мінімальний GET.

| ID | Метод і шлях | Право |
|---|---|---|
|B13|POST /admin/users|O|
|B14|GET /admin/users|O|
|B15|GET /admin/users/{user_id}|O|
|B16|PATCH /admin/users/{user_id}|O|
|B17|PUT /admin/users/{user_id}/state|O|
|B18|POST /admin/users/{user_id}/password-reset|O + пароль оператора|
|B19|POST /admin/users/{user_id}/revoke-tokens|O|
|B20|GET /admin/operators|O|
|B21|PUT /admin/operators/{user_id}|O + пароль оператора|
|B22|GET /farms/{farm_id}/admin/memberships|F|
|B23|PUT /farms/{farm_id}/admin/memberships/{user_id}|F|
|B24|PUT /admin/farms/{farm_id}/memberships/{user_id}|O|
|B25|GET /farms/{farm_id}/admin/stations/{station_id}|F|
|B26|POST /farms/{farm_id}/admin/stations/{station_id}/token|F|
|B27|POST /farms/{farm_id}/admin/stations/{station_id}/rotate-token|F|
|B28|PUT /farms/{farm_id}/admin/stations/{station_id}/state|F|
|B29|POST /farms/{farm_id}/admin/stations/{station_id}/revoke-key|F|
|B30|GET /admin/settings|O|
|B31|PUT /admin/settings/{key}|O|
|B32|GET /admin/monitoring|O|
|B33|GET /health/ready|P|
|B34|GET /farms/{farm_id}/admin/monitoring|F|
|B35|GET /farms/{farm_id}/admin/stations|F|
|B36|GET /admin/audit-events|O|
|B37|GET /farms/{farm_id}/admin/audit-events|F|

Пагінація списків: limit1..100 (типово50), підписаний cursor до8192 символів, зв’язаний із user/resource/scope/limit/filters; параметри фільтра повторювати на наступній сторінці. User/member/station — keyset UUID; audit — time/UUID. Пошкоджений/невідповідний cursor400, прострочений410; невідомі/повторні query-параметри422. Списки мають `{items,next_cursor}`. B14: q (literal case-insensitive substring email/display_name), is_active, is_operator, farm_id активного членства. B20 показує активні призначення operator разом зі станом акаунта; ефективність ролі в is_operator. B22: role/is_active, B35: is_active.

Це поточні списки, не незмінний snapshot або offline change feed: при паралельних вставках/зміні фільтрованого стану для повного оновлення перечитати з першої сторінки.

#### Приклади контрактів

B13: `{id: UUID,email:"new@example.invalid",display_name:"Працівник",locale:"uk",password: приватний рядок}` →201 AdminUserRead;200 повтор. Відповідь містить id/email/display_name/locale/is_active/is_operator/version/created_at, **без пароля/хешу**. Виконуваний сценарій створює пароль у пам’яті, не в документі.

B16: `{"expected_version":0,"display_name":"Нове ім’я"}` →200 той самий DTO з новою version. B17: `{"expected_version":1,"is_active":false}` →200 стан. B18: `{expected_version:1,operator_password: приватний пароль,new_password: приватний новий пароль}` →200 DTO/version без credentials. B19: `{"expected_version":2}` →200/version після відклику.

B21: `{expected_version:0,is_active:true,operator_password: приватний пароль}` →200 UserRead з is_operator=true. B23/B24: `{"expected_version":0,"role":"admin","is_active":true}` →200 `{farm_id,user_id,role,is_active,account_is_active,display_name,version}`. UUID з прикладів замінити реальними доступними UUID, «приватний» — пояснення, не буквальний пароль.

B26/B27: `{"expected_version":1}` →200 `{station_id,version,token: новий одноразовий секрет}` з no-store. B28: `{"expected_version":2,"is_active":true}` →200 StationStateRead. B29: `{"expected_version":3}` →200 стан з key_revoked_at. B25/B35 використовують той самий DTO без token/digest; metrics містить час/UUID фактичних даних або null/NO_DATA.

B31: `{"expected_version":0,"value":{"value":48}}` для monitoring.activity_window_hours →200 `{"key":"monitoring.activity_window_hours","version":1,"value":{"value":48}}`. B30 повертає список двох дозволених SettingRead. Жодних довільних ключів із середовища.

B33:200 `{"server":"up","postgres":"available","checked_at":"...UTC..."}` або503 unavailable. B32/B34 MonitoringRead містить scope/farm_id/checked_at/server/postgres/activity_window_hours/users/stations/analysis_runs/llm_generations/background_jobs; B36/B37 — сторінки AuditRead з actor/time/action/target/outcome/safe details. Повні схеми в /docs і /openapi.json, фактичні HTTP-приклади перевіряються tests/test_admin.py.

Помилки в успадкованому JSON error.code/message/details:401 — немає/неактивний/відкликаний JWT;403 FORBIDDEN/REAUTH_REQUIRED/SELF_PROMOTION;404 NOT_FOUND для чужого господарства/об’єкта, SETTING_NOT_ALLOWED для секретного/невідомого ключа;409 VERSION_CONFLICT/IDEMPOTENCY_CONFLICT/LAST_OPERATOR/LAST_FARM_ADMIN/ACCOUNT_INACTIVE/STATION_ARCHIVED/STATION_TERMINAL/STATION_KEY_REVOKED/TOKEN_STATE_CONFLICT;422 — формат/невідомі поля/обмеження;503 — сховище/пошкоджені налаштування. У відмові немає паролів або чутливого тіла.

## Backup/restore, JSON, TLS, worker та B38–B44

### Архітектура й доступ

HTTP лише перевіряє права, створює ідемпотентне pending-завдання та повертає його UUID. Довірений локальний CLI worker обробляє чергу; він не запускається автоматично у FastAPI startup. На одну БД працює один виконавець, захищений session advisory lock73100601. Блокування поза транзакцією й автоматично зникає після завершення процесу.

Стани: pending → running → succeeded/failed. attempts/max_attempts=1: немає небезпечного автоматичного повтору файлових/зовнішніх ефектів. Обробляються тільки завдання з власною позначкою ops_version=ops-v1, старі довільні завдання не виконуються. При отриманні singleton lock виконавець позначає залишені попереднім процесом running ops-завдання як failed/WORKER_INTERRUPTED; мережевий/file effect не повторюється. max-jobs1..100, типово1, після обробки CLI завершується. Черга до20 незавершених ops-завдань.

При виконанні повторно перевіряються активність автора, його security_version і актуальна роль: backup — system operator; export/import — admin відповідного господарства. Для імпорту/експорту перевірка повторюється під farm lock. Зміна авторизації після постановки дає AUTH_CHANGED, не обхід прав. Локальні restore/certificate виконуються синхронно під тим самим singleton lock з фіксацією maintenance_job; чутливі шляхи/ключі не кладуться у payload черги.

Значущі queued/started/succeeded/failed події мають UTC, виконавця, farm_id за потреби, тип і UUID завдання у незмінному audit_events. У details тільки статус/машинний код, не stderr, пароль, ключ, дамп або JSON-тіло. Помилки провайдера ОС/БД не повертають traceback або credentials. CLI/worker не використовують shell=True: програми викликаються списком argv; секрет PostgreSQL передається через PG* environment, не командний рядок.

### Узгоджений backup

System operator ставить B38, після чого локальний worker:

1. Відкриває REPEATABLE READ і pg_export_snapshot, перевіряє schema head0005.
2. З того самого snapshot читає всі photos зі станом ready, включно з логічно видаленими, і копіює незмінні файли з приватного LocalPhotoStore. Розмір і SHA-256 кожного перевіряються за метаданими БД. Pending/failed файли та неreferenced orphan-файли не копіюються.
3. Виконує PostgreSQL16 `pg_dump --format=custom --snapshot=... --no-owner --no-acl` з тим самим snapshot. Стандартний інструмент підтримує узгоджений знімок при конкурентній роботі БД; див. [pg_dump16](https://www.postgresql.org/docs/16/app-pgdump.html).
4. Формує manifest.json: format pasture-backup-v1, schema, PostgreSQL major, UTC час, назва вихідної БД без URL/пароля, розмір/SHA-256 дампа та список key/size/SHA-256 фото. manifest.sha256 захищає від випадкового пошкодження метаданих.
5. Лише після успіху атомарно перейменовує власний staging-каталог у backups/{job_uuid}.

Готові фото Task2 незмінні; звичайний DELETE лише логічний. Точка, яка стала ready після snapshot, не входить ні в dump, ні у список фото. Якщо referenced файл зник/пошкоджений, backup не оголошується успішним. Не більше1000 ready-фото і1GiB сумарних фото; дамп до1GiB. Часткові власні staging-файли можуть лишитися для локальної діагностики, але не видаються як готовий backup.

Повний dump **містить стан автентифікації БД**, зокрема хеші/дайджести. Тому bundle приватний, доступний тільки довіреному локальному оператору; HTTP не роздає його файли. Це відрізняється від portable JSON, де credentials відсутні. SHA-256 виявляє пошкодження, не є цифровим підписом/доказом надійності чужого SQL. Відновлювати можна лише довірений власний bundle.

### Restore — лише локальний offline CLI

Немає HTTP endpoint відновлення. Дозволені тільки окремі назви `pasture_lab3_restore` і `pasture_lab3_restore_test`, PostgreSQL16, **порожня** цільова БД без користувацьких relations/functions. pasture, pasture_lab3 і pasture_lab3_test не можуть бути restore-ціллю. Потрібен окремий новий каталог фото, не поточне сховище й не його предок/нащадок. CLI вимагає точне підтвердження `RESTORE:<назва_цілі>`.

До записів перевіряються назва фактично підключеної БД, допустимі URL-параметри, schema/major у manifest, хеші dump/manifest/всіх фото та безпечні імена. Файли symlink/junction/hardlink і traversal-ключі не приймаються. `pg_restore --dbname=<ціль> --single-transaction --no-owner --no-acl --exit-on-error` не використовує --clean або --create. Схема й дані SQL відновлюються транзакційно; див. [pg_restore16](https://www.postgresql.org/docs/16/app-pgrestore.html).

Після успіху:

- Перевіряється відновлений head0005.
- Pending/running завдання старого snapshot скасовуються, не відтворюються як команди.
- Відкликаються користувацькі токени/вебсесії, token_digest станцій очищуються й is_active=false; чинні public_key/key_revoked_at/історія не стираються. Станції потребують явного перевидавання credentials згідно зі своїм історичним станом.
- Зміни станцій потрапляють у farm_changes, підвищується W, додається restore audit event.
- Підготовлені фото публікуються в новий каталог; результат містить offline=true, schema й кількість фото.

Це **відновлення для локальної перевірки**, не автоматичне перемикання сервера на іншу БД. Чинна фабрика Task3 взагалі не приймає restore-назви як робочу DATABASE_URL. Публікація БД і файлової системи не є розподіленою транзакцією: при збої після SQL-restore ціль залишається offline для ручної перевірки; утиліта не очищує й не перезаписує її автоматично. Для введення відновлених даних у роботу потрібні окремо погоджене перемикання, новий API_SECRET_KEY для недійсності старих курсорів/токенів та перевірка актуальних ролей/ключів після дати backup. Це не виконується поточним етапом.

### Предметний JSON pasture-domain-v1

Експорт/імпорт доступні тільки farm admin і лише в області farm_id шляху. Переноситься активний зв’язаний підграф:

- pastures, water_points;
- inspections без вихідного author_id;
- issues для ділянок/поїлок із поточним status/resolved_at, без reported_by/source credentials;
- тільки farm analytics.parameters.v1 і planning.parameters.v1.

**Не переноситься JSON-форматом:** users, memberships, operator roles, security_state, station registrations/ключі/токени, криптографічна телеметрія, фото-файли/метадані, повна історія issue_events/audit, глобальні/зарезервовані settings. Для повного відновлення є backup. Проблеми станцій не копіюються, посилання на невключений/deleted огляд у portable issue стає null. Архівні/deleted об’єкти не видаються за активний каталог. Вільні назви/коментарі й координати є предметними даними, доступними лише авторизованому адміністратору.

Формат має format/source_farm_id/exported_at, чотири списки та settings. Pydantic extra=forbid на всіх рівнях, до1000 записів сумарно, до512KiB канонічного UTF-8 JSON (HTTP додатково обмежений загальним1MiB). Перевіряються типи, UUID/дублі, координати/числові діапазони, зв’язки pasture→water→inspection→issue і узгодженість resolved status/time. Поле users/role/credentials або довільний settings відхиляється до виконання. Документ не надає доступу до БД вказаного source_farm_id — це лише metadata наданого JSON.

Для іншого господарства UUID детерміновано перетворюються uuid5(destination_farm, source_farm:type:source_uuid), посилання перераховуються; в тому самому господарстві зберігаються UUID. Наявний ідентичний запис пропускається; інший зміст/архівний запис/колізія коду дають IMPORT_CONFLICT без перезапису. Повтор з новим request_id є ідемпотентним на рівні даних. Наявні інші налаштування не замінюються: весь імпорт відхиляється при конфлікті.

Імпорт виконується однією транзакцією під farm lock; будь-який конфлікт відкочує всі предметні записи/налаштування/farm_changes. Локальним author/reporter стає імпортер — перенесення **не підтверджує особу початкового виконавця**. Job payload містить вихідний документ і source IDs як provenance, журнал фіксує імпорт. Для поточного стану issue створюються локальні created/status_changed події; вони не видаються за історію вихідних авторів. Жодних акаунтів/членств/повноважень імпорт не створює. Оригінальні підписані докази IoT не реконструюються.

### TLS без власного CA

Локальний tls-check читає надану leaf/chain PEM (до5 сертифікатів) та **незашифрований** PEM private key, перевіряє збіг public key, UTC not_before/not_after і SHA-256 fingerprint. Метадані показують subject/issuer, строк, fingerprint, key_matches/valid_now/strong_key/chain_length. Private key/PEM не повертаються через API.

tls-install потребує чинного system operator як автора локальної дії й підтвердження `INSTALL:<fingerprint>`. Не збіжна, прострочена/ще не чинна або слабка пара відхиляється; мінімум RSA2048/EC256 або Ed25519/Ed448, без MD5/SHA1 підпису. Файли копіюються у приватний tls/{uuid}; current.json перемикається атомарно після перевірки. POSIX0700/0600, Windows owner-only ACL через icacls argv. Worker/сервер мають працювати під дозволеним локальним акаунтом.

B44 перевіряє встановлену пару й повертає тільки метадані; після закінчення строку valid_now=false. Немає перевірки довіри всього ланцюжка/hostname, CA, ACME, автоматичного renewal або reload. Перезапуск Uvicorn/проксі з сертифікатом і key file виконується оператором окремо. Self-signed leaf у demo — виключно тимчасовий тестовий fixture, не production CA.

### Нові REST-операції

Префікс `/api/v1`:

| ID | Метод/шлях | Право |
|---|---|---|
| B38 | POST /admin/operations/backups | system operator |
| B39 | POST /farms/{farm_id}/operations/exports | farm admin |
| B40 | POST /farms/{farm_id}/operations/imports | farm admin |
| B41 | GET /admin/operations/jobs/{job_id} | system operator, тільки ops-завдання |
| B42 | GET /farms/{farm_id}/operations/jobs/{job_id} | farm admin свого господарства |
| B43 | GET /farms/{farm_id}/operations/jobs/{job_id}/export | готовий JSON-експорт, farm admin |
| B44 | GET /admin/operations/tls | system operator |

Operator без farm membership не отримує автоматичного доступу до предметного export/import. Worker не має цих прав. Restore/install/run-worker HTTP маршрутів немає. Секрети середовища/довільні шляхи не приймаються в JSON.

B38/B39: `{"request_id":"новий UUID"}` →202 JobRead. B40: `{"request_id":"UUID","document":{"format":"pasture-domain-v1","source_farm_id":"UUID","exported_at":"UTC RFC3339","pastures":[],"water_points":[],"inspections":[],"issues":[],"settings":{}}}`. Повтор UUID в області автор/type/farm з тим самим змістом →200 і той самий job; інший зміст →409 IDEMPOTENCY_CONFLICT. Зміст request hash не містить credentials. Черга заповнена →429.

JobRead: id/farm_id/job_type/state/attempts/created_at/started_at/completed_at/error_code/result, **без payload**. Pending/running мають result=null. Success backup result: artifact_id, sha256 manifest, photos, schema; import: created/skipped; export: artifact_id/sha256/bytes/format. B43 до успіху →409 ARTIFACT_NOT_READY, пошкоджений артефакт →503. Чужий job/farm →404, недостатня роль →403, немає/відкликаний JWT →401, невалідний документ →422, завеликий →413. Не налаштовано OPS_ROOT →503 OPERATIONS_NOT_CONFIGURED. Типові job error codes: AUTH_CHANGED, WORKER_INTERRUPTED, PG_TOOLS_UNAVAILABLE/PG_TOOL_FAILED, BACKUP_CHECKSUM, SCHEMA_INCOMPATIBLE, IMPORT_CONFLICT, EXPORT_LIMIT. Сирий stderr/тіло помилки не повертається.

Для B43 використано окремі output DTO, щоб FastAPI не перейменував старі request-компоненти PastureCreate/WaterPointCreate/InspectionCreate на *-Input. Порівняння всіх старих paths/components OpenAPI лишилося точним. Повні нові схеми доступні в /docs і /openapi.json.

## Вебавторизація та огляд

### Маршрути та відповіді

| Метод і шлях | Призначення | Результат / помилки |
|---|---|---|
| GET `/login` | Форма входу й підписаний CSRF-виклик | 200; cookie попереднього входу на 15 хв |
| POST `/login` | `email`, `password`, `csrf_token`, form-urlencoded | 303 `/`; 401 однакове повідомлення для неправильних реквізитів; 403 CSRF/HTTPS |
| GET `/` | Захищений огляд; необов’язковий `farm_id` | 200; 303 `/login` без чинної сесії; 404 недоступне/некоректне господарство |
| POST `/logout` | Завершення поточної сесії, поле `csrf_token` | 303 `/login`; 403 недійсний CSRF; GET не завершує сесію |
| GET `/web-static/web.css` | Єдиний загальнодоступний файл стилів | 200; немає приватних даних |

Приклад сценарію в браузері: відкрити `/login`, заповнити власні реквізити, натиснути «Увійти», обрати господарство і натиснути «Обрати господарство». GET `/?farm_id=<UUID>` показує лише господарство з чинним членством. Натискання «Вийти» надсилає POST із прихованим CSRF-полем. Пароль та ідентифікатор сесії не передаються в URL. Браузер автоматично додає cookie; `user_id` у формі не використовується для авторизації.

Маршрути HTML виключені з OpenAPI. Збережено **91 REST-операцію A01–A47/B01–B44**, включно з їх схемами; нової REST-нумерації немає. Зберігаються **26 таблиць / 283 поля**, міграції не змінені, head `0005_lab3_llm`.

### Сесії та права

- Argon2id перевіряє наявний `IdentityService` Task2. Тимчасовий JWT цього сервісу браузеру не повертається. Немає копії A01 чи другого алгоритму перевірки паролів.
- Випадковий 384-бітний ідентифікатор живе тільки у cookie `pasture_web_session`. У `admin_web_sessions` — SHA-256, користувач, security_version, термін дії та відклик. Фіксований час життя — 8 годин, без автоматичного подовження.
- Cookie: HttpOnly, SameSite=Lax, Path=/, без Domain; Secure в HTTPS. Новий вхід змінює ідентифікатор та відкликає попередню сесію цього браузера. POST виходу відкликає запис у БД і видаляє cookie.
- Кожен запит огляду повторно перевіряє користувача, is_active, expires_at, revoked_at та security_version. Членство й ролі читаються з PostgreSQL на кожному запиті. Вже допущений до виконання запит не скасовується заднім числом.
- Існуючі B17/B18/B19 та локальна `revoke-tokens` використовують спільну інфраструктуру відклику; B19 припиняє і JWT, і вебсесії. Створення сесії серіалізоване тим самим блокуванням users, що й адміністративний відклик.
- Worker бачить огляд свого господарства. Farm admin додатково бачить **недоступний** пункт майбутнього адміністрування. Глобальний operator без членства бачить лише власний мінімальний екран; системна роль сама по собі не відкриває приватні дані господарства.
- Карта, станції та огляди в меню позначені «Незабаром» і не мають робочих посилань; жодних адміністративних форм у модулі немає.

CSRF: до входу — випадковий HMAC-підписаний виклик зі строком 15 хв, прив’язаний до HttpOnly cookie та прихованого поля; після входу — HMAC, прив’язаний до конкретної непрозорої сесії. Для POST перевіряється Origin, якщо він переданий. Заміна сесії робить старий CSRF-код непридатним. Додатково застосовані SameSite=Lax, Jinja autoescape, no-store, nosniff, same-origin Referrer-Policy та CSP без inline-скриптів, зовнішніх ресурсів і вбудовування у frame. В HTML не відображаються паролі, хеші, токени чи SQL-помилки.

### Дані огляду

- Лічильники пасовищ і станцій охоплюють неархівовані записи обраного господарства. Деактивовані станції явно позначені.
- «Відхилення та якість даних» — **кількість показників** станцій зі станом WARNING, STALE або NO_DATA, а не кількість об’єктів/проблем. Кожна з трьох величин рахується окремо. Без станцій — 0 і порожня таблиця. Невирішені неархівовані issues (open/in_progress) показані окремим числом.
- Спільна read-only функція `admin.station_status.station_states` повторно використовує попередню SQL-проєкцію Backend: farm-scoped зв’язок measurement/deployment/station, історичний інтервал, quality=valid, time_quality=synced, відсутність майбутніх міток. Метод `AdminQueries.station_states` делегує їй без зміни REST-контракту чи попередньої логіки.
- Пороговий стан рахує наявна чиста функція analytics.calculate; налаштування читає AnalyticsService. GET не створює analysis_run, не перераховує тенденції та не змінює план. Кожна величина має власні measured_at, received_at й стан. Час вимірювання не підміняється часом отримання. Показник старого розміщення відображається як історичне вимірювання станції, а не як показник її нового об’єкта.
- Для стислого загального статусу рядка: WARNING → STALE → NO_DATA → NORMAL; окремі стани всіх величин залишаються видимими. Норма можлива тільки за трьох свіжих придатних показників у межах налаштувань.
- Показані перші 10 ненульових елементів останнього збереженого плану, за його незмінним rank. Час as_of видимий: це знімок, який може застаріти. Пріоритети, бал та правила рекомендацій не дублюються і не перераховуються. Без плану/елементів відображається порожній стан.
- Базові повідомлення покривають відсутність членства, станцій, показників, плану, недоступне господарство та помилку PostgreSQL (503 без приватних подробиць).

## Адміністративні вебформи

### Маршрути й можливості

| HTML-маршрут | Призначення |
|---|---|
| GET `/admin?tab=users` | Пошук за ім’ям/поштою, курсорний список, створення й редагування учасником із системними правами |
| GET `/admin?tab=access` | Членство обраного господарства, системні оператори та системне призначення членства за UUID |
| GET `/admin?tab=stations` | Список станцій обраного господарства, стан/свіжість, первинний токен, ротація та відклик ключа |
| GET `/admin?tab=settings` | Дозволені глобальні параметри та параметри аналітики/пріоритизації господарства |
| GET `/admin?tab=audit` | Незмінний журнал: точний фільтр типу події, результат, курсорна пагінація |
| GET `/admin?tab=maintenance` | Моніторинг, черга резервування/експорту/імпорту, до 20 останніх завдань, TLS-метадані |
| POST `/admin/{action}` | Дозволений набір із 17 дій через HTML-форми, сесію та CSRF |
| GET `/admin/exports/{job_id}?farm_id=<UUID>` | Приватне завантаження готового JSON-експорту з перевіркою господарства та контрольної суми |

Дії: `user-create`, `user-edit`, `user-state`, `password-reset`, `revoke`, `operator`, `membership`, `station-token`, `station-rotate-token`, `station-revoke-key`, `station-state`, `global-setting`, `analytics`, `planning`, `backup`, `export`, `import`.

HTML-маршрути `include_in_schema=False`: залишаються **91 REST-операція A01–A47/B01–B44** з незмінними контрактами. Використані існуючі AdminService/AdminQueries (B13–B37), enqueue/export_artifact/current_metadata (B38–B44), AnalyticsService (B01/B02) та PlanningService (B06/B07). Внутрішніх HTTP-запитів до власного API, копій алгоритмів чи SQL-записів в обхід сервісів немає. Схема не змінена: **26 таблиць / 283 поля**, head `0005_lab3_llm`.

### Повноваження

| Можливість | Системний оператор | Адміністратор господарства | Працівник |
|---|---|---|---|
| Облікові записи: створення/редагування/стан/пароль/відклик | Так, глобально | Ні | Ні |
| Призначення системної ролі | Так, із власним паролем | Ні | Ні |
| Членство | Системне призначення за UUID господарства через правила B24 | Лише своє господарство через B23 | Ні |
| Станції, токени та відклик ключа | Лише якщо також є чинним admin цього господарства | Лише своє господарство | Ні |
| Глобальні дозволені параметри | Так | Ні | Ні |
| Пороги аналітики й бали планування | Лише за чинного farm admin | Лише своє господарство | Ні |
| Журнал / моніторинг | Системна область; за суміщення ролей також своє господарство | Лише своє господарство | Ні |
| Резервна копія | Так | Ні | Ні |
| Предметний JSON-імпорт/експорт і завантаження | Лише за чинного farm admin | Лише своє господарство | Ні |
| TLS-метадані | Так | Ні | Ні |
| Відновлення БД, установлення TLS | Тільки існуюча довірена локальна CLI | Ні | Ні |

Вкладки та дії приховуються згідно з правами, але перевірка повторюється на кожному GET/POST. Системний оператор без членства не отримує приватного огляду чи керування станціями. Список доступних господарств містить тільки активне членство користувача. Для суміщених ролей журнал/моніторинг типово обмежені обраним господарством; посилання «Система» явно перемикає системного оператора до глобальної області. Підміна `scope=system` не надає нових прав.

Для додавання члена використовується UUID існуючого користувача: farm admin не має глобального каталогу облікових записів. Системне редагування членства за UUID господарства вимагає актуальної версії; нове або успадковане членство без запису версії має 0. При 409 показується поточна версія, але зміни не перезаписуються автоматично. Список призначень операторів показує перші 20; загальний пошук користувачів і керування за UUID залишаються доступними.

### Сесії, CSRF та транзакції

- Серверні cookie-сесії: SHA-256 у admin_web_sessions, 8 годин, HttpOnly/SameSite, Secure в HTTPS, без JWT у браузері. HTTPS-перевірка поширена на `/admin`, вкладені шляхи та завантаження. Локальний HTTP дозволений лише за явного loopback-режиму.
- Actor отримав явний внутрішній прапорець `web_session`; він не формується з даних HTML-запиту. AdminService.guard після свого advisory lock повторно автентифікує cookie-сесію. JWT-шлях API збережено окремою гілкою; немає monkey patching чи створення службового JWT для вебоперацій.
- Сесія, користувач та security state перечитуються через populate_existing перед записом. Відклик, деактивація або зміна security_version, що вже відбулися до guard, блокують дію. Членство повторно перевіряють ті самі сервіси.
- Усі POST перевіряють CSRF-поле та Origin; повторні поля відхиляються; до 64 полів форми та 16 query-параметрів. UUID, версії, ролі, стани та параметри проходять наявні Pydantic-схеми. Помилки валідації не відображають введені паролі або JSON.
- Власний пароль вимагається для створення облікового запису, зміни стану, скидання пароля, відклику токенів, зміни системних ролей/членства, станцій та їх секретів, резервування й імпорту. Для скидання пароля й системної ролі також збережена наявна сервісна перевірка пароля.
- Перевірки останнього чинного farm admin/operator, самопідвищення та незворотності відкликаного ключа виконують існуючі сервіси. expected_version з прихованої форми проходить CAS-перевірку; застаріла версія — 409 із необхідністю оновити форму.
- Один POST — одна транзакція. При помилці вся дія відкочується, включно з аудитом. Звичайний успіх — 303 до GET; ідентифікатори створення користувача/експлуатаційного запиту стійкі до мережевого повтору тієї самої форми.
- Первинний/ротований токен станції показується тільки в успішній POST-відповіді після commit: no-store та Pragma:no-cache. GET, журнал і список станцій секрету не містять; повтор зі старою версією дає 409. localStorage/sessionStorage не використовуються. Скинутий пароль не відображається і зберігається лише Argon2id-хешем.
- Зміна власного профілю/пароля або відклик власних токенів може завершити поточну вебсесію: наступний GET перенаправить до входу. Це очікувана поведінка спільної політики відклику.

### Обслуговування

Backup/import/export лише ставляться в maintenance_jobs, не виконуються в HTTP-запиті. Поточний стан читається після оновлення сторінки. Для виконання потрібен попередній CLI-worker і приватний OPS_ROOT. Резервування після постановки переводить оператора до системної області списку завдань.

JSON вставляється у звичайне текстове поле, до **512 КіБ UTF-8**; додатково діє успадкований загальний ліміт тіла HTTP **1 МіБ**, тому дуже великий form-urlencoded документ може бути відхилений раніше. DomainDocument перевіряє формат, зв’язки, дозволені налаштування та відсутність credentials. Сервіс worker застосовує імпорт транзакційно, з наявними правилами конфліктів. Готовий експорт завантажується як attachment після перевірки прав і SHA-256. Фізичний шлях файлу не приймається від браузера.

Закриті ключі TLS, токени/хеші, payload завдань і приватний stderr не відображаються. Показані лише метадані сертифіката. Web restore/TLS-install не підтримуються; їх немає серед дозволених action.

### Приклади запитів і помилок

- GET `/admin?tab=users&q=<пошук>&limit=20` → HTML200; `edit=<UUID>` відкриває форму редагування. Посилання «Наступна сторінка» використовує підписаний курсор існуючого сервісу.
- POST `/admin/user-edit` (form-urlencoded): `csrf_token`, `user_id`, `expected_version`, `display_name`, `email`, необов’язковий `farm_id` → 303. Пароль/стан змінюються окремими явними формами, щоб не об’єднувати кілька адміністративних дій в одну непомітну операцію.
- POST `/admin/station-rotate-token`: `csrf_token`, `farm_id`, `station_id`, `expected_version`, `operator_password` → HTML200 з одноразовим токеном; повтор старої версії → HTML409 без секрету.
- POST `/admin/export`: `csrf_token`, `farm_id`, `request_id` → 303 до черги. POST `/admin/import` додатково вимагає `document` і `operator_password`.
- Без чинної сесії — 303 `/login`; неправильний CSRF/пароль/права — 403; недоступний об’єкт/господарство — 404; версія/унікальність/останній адміністратор — 409; некоректні поля/курсор — 400; завеликий JSON — 413; заповнена черга — 429; недоступна БД/сховище — 503. Помилки не містять секретних значень.

## Карта, станції, огляди та відображення доказів

### Сторінки й права

| Маршрут | Результат |
|---|---|
| GET `/map?farm_id=<UUID>` | Leaflet/OpenStreetMap, точки пасовищ, поїлок і станцій, легенда, масштабування, картки та резервна таблиця |
| GET `/stations?farm_id=<UUID>` | Станції, останні придатні показники, пасовища/поїлки та admin-форми створення/редагування/архівування |
| GET `/stations/{id}?farm_id=<UUID>&metric=water_level_pct&hours=24` | Деталі, три останні величини, час/свіжість, історія, графік, збережена аналітика об’єкта та розміщення |
| GET `/inspections?farm_id=<UUID>&plan=<UUID>` | Історія планів, аналіз і генерація, пріоритети, причини, докази, дії, LLM/fallback, огляди та проблеми |
| POST `/farm-actions/{action}` | Зміни через CSRF-форми й наявні сервіси, успіх 303 до предметної сторінки |

Читання — активним членам господарства. Catalog CRUD, розміщення, аналіз/план і LLM-доповнення — лише його admin; глобальна системна роль без членства не є дозволом. Worker може реєструвати огляди/проблеми; правила власника та зміни стану залишаються у FieldService. На кожній дії перевіряються сесія, стан користувача й членство; зміни каталогів перевіряє також спільний AdminService.guard. При записах використовуються версії та транзакції, невдалий запит відкочується.

HTML виключений з OpenAPI: **91 REST-операція A01–A47/B01–B44** та їх схеми збережені. **26 таблиць / 283 поля**, head `0005_lab3_llm`; нових моделей і міграцій немає. Task1/Task2 не редагувалися.

### Карта, станції та графік

- [Leaflet1.9.4](https://leafletjs.com/download.html) із SRI та Chart.js4.4.8 підключаються з jsDelivr за [CDN-підходом Chart.js](https://www.chartjs.org/docs/latest/getting-started/installation). Тайли — OpenStreetMap із видимою атрибуцією. Потрібен Інтернет; повністю автономного картографічного кешу немає.
- У таблиці stations немає власної GPS-пари. Маркер бере координати об’єкта **поточного чинного розміщення**, а не вигадану точку. Спільні координати об’єднані в одну картку. Без координат/розміщення станція пропускається, кількість пропусків показана. Без точок карта показує лише огляд України, це не координати об’єктів.
- При недоступності CDN/тайлів є українське повідомлення та серверна таблиця. Popup створюється через DOM textContent: назви не стають HTML чи інструкціями.
- Стандартний масштаб, без полігонів, редактора геометрії, додаткових шарів, маршрутизації чи live tracking.
- Історія: тільки обрана станція/господарство/величина, останні 24 години або 168 годин за measured_at UTC; received_at показаний окремо. Враховано історичний deployment та його інтервал. Графік не змішує різні величини, містить лише quality=valid/time_quality=synced; raw-таблиця позначає непридатні точки.
- До 1000 останніх точок за період, обрізання явно позначено, без прихованого усереднення. JavaScript не рахує статистику й бали.
- Відображаються збережені daily/weekly findings об’єкта поточного розміщення з його as_of, мінімумом/максимумом/середнім і тенденцією. Це **аналіз об’єкта**, який може включати інші станції, а не підмінена статистика конкретного пристрою.
- Форми створення/редагування/архівування пасовища/поїлки/станції використовують CatalogService та існуючі Pydantic-схеми. Архівування додатково вимагає чинний пароль користувача. Порожні необов’язкові PATCH-поля не очищають поточне значення. Для реєстрації станції потрібні справжні hardware UID/публічний Ed25519-ключ; приватний ключ не запитується. Видача токенів залишається у вкладці адміністрування.

### Огляди, докази й LLM

Одна явна admin-дія виконує три наявні AnalyticsService-аналізи кожного поточного пасовища/поїлки, з одним as_of, а потім PlanningService.create. Усе атомарно, з наявним farm lock і snapshot параметрів. До 50 об’єктів; без об’єктів 409. UUID форми стійкий до повторів; повтор створеного плану проходить наявну сервісну перевірку власника/ідемпотентності. Не додаються нові правила балів або аналітичні таблиці.

Історія — до 50 планів. Відображаються всі елементи вибраного snapshot, ранг/бал/пріоритет, рекомендовані дії, причини, ID аналізів і реальні proof ID/value/measured_at/received_at; без вимірювань показано відсутність. Плани не перераховуються під час GET.

LLM запускається окремою формою адміністратора з language=uk. Зовнішній запит потребує LLM_ALLOW_EXTERNAL=1 та явного checkbox-згоди для кожного виклику. Без згоди зовнішньої мережі немає. Mock, реальна відповідь і fallback позначаються окремо; конфігурація та діагностика — [runbook.md](runbook.md).

LLMService отримав необов’язковий authorizer: типовий JWT-шлях незмінний, вебшлях повторно перевіряє cookie-сесію і роль у коротких транзакціях. Reservation завершується **до** очікування провайдера; результат читається з повторною авторизацією. Вихідний план/пріоритети не змінюються.

Виконані огляди та ручні проблеми читаються й реєструються через наявні FieldService/DTO; зміни станів проблем з expected_version автоматично пишуть історію за правилами сервісу. Технічні UUID полів дозволяють обрати існуючий об’єкт без нової системи пошуку. Інтерфейс фотографій у модулі не додано; наявні приватні REST-операції збережені.

### Приклади HTML-запитів

- POST `/farm-actions/catalog-create`: `csrf_token`, `farm_id`, `kind=pastures`, `id`, `code`, `name`, необов’язкові парні `latitude`/`longitude` →303.
- POST `/farm-actions/catalog-update`: `csrf_token`, `farm_id`, `kind`, `record_id`, `expected_version`, змінювані поля →303; застаріла версія CatalogService →412, без перезапису.
- POST `/farm-actions/plan`: `csrf_token`, `farm_id`, `id`, `expected_version` параметрів планування →303; worker →403; немає об’єктів/параметри змінились →409.
- POST `/farm-actions/llm`: `csrf_token`, `farm_id`, `plan_id`, `id` →303, потім показ справжнього статусу доповнення.
- POST `/farm-actions/inspection-create`: `csrf_token`, `farm_id`, `id`, `pasture_id`, `occurred_at` (ISO8601 із UTC), `result=ok|attention|unavailable`, необов’язкові поля →303.
- POST `/farm-actions/issue-create`: аналогічно `id`, одна ціль `pasture_id|water_point_id|station_id`, `title`, `opened_at`; зміна стану — `/farm-actions/issue-update` із record_id/expected_version/status/note.

Без сесії303/login; CSRF/права403; чужа ціль404; некоректні поля400; конфлікт409/412; завеликий MVP-набір413. HTTPS потрібен поза явно дозволеним loopback. CSP дозволяє CDN/тайли лише на карті та сторінках станцій, решта сторінок зберігає попередню сувору політику.
