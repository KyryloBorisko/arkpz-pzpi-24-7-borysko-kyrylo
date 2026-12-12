"""Адміністративні записи: advisory guard → farms UUID order → users; один commit зовні."""
from datetime import datetime, timezone
from uuid import UUID
from sqlalchemy import select, text, func
from pydantic import ValidationError
from pasture_db.models import User, FarmMembership, Station
from pasture_db.api_errors import ApiError
from pasture_db.services import IdentityService, require_admin
from pasture_db.security import hash_password, verify_password, new_station_token, station_token_digest
from pasture_db.repositories import lock_farm, record_change
from ..dependencies import current_user
from ..services import require_operator, revoke_user_tokens
from ..models import SystemRoleAssignment, UserSecurityState, SystemSetting, AuditEvent
from .schemas import AdminUserRead, MembershipRead, SettingRead

GLOBAL_SETTINGS = {'monitoring.activity_window_hours': (24, 168), 'monitoring.job_overdue_minutes': (15, 1440)}


class AdminService:
    def __init__(self, session, actor):
        self.session, self.actor = session, actor

    def guard(self, *, farm_id=None, global_scope=False, target_user=None):
        self.session.execute(text('SELECT pg_advisory_xact_lock(73100301)'))
        from .access import actor_user
        user = actor_user(self.actor, self.session)
        if global_scope:
            require_operator(self.session, user.id)
        farms = {farm_id} if farm_id is not None else set()
        if target_user is not None:
            farms.update(self.session.scalars(select(FarmMembership.farm_id).where(
                FarmMembership.user_id == target_user, FarmMembership.is_active.is_(True), FarmMembership.role == 'admin')).all())
        for uid in sorted(farms, key=lambda uid: uid.int):
            lock_farm(self.session, uid)
        if not global_scope:
            require_admin(IdentityService(self.session, self.actor.request.app.state.settings).membership(farm_id, user.id))

    def audit(self, action, kind, target_id, details, farm_id=None):
        self.session.add(AuditEvent(actor_id=self.actor.id, farm_id=farm_id, action=action,
            target_type=kind, target_id=target_id, outcome='success', details=details))

    def user(self, uid, *, lock=False):
        query = select(User).where(User.id == uid).execution_options(populate_existing=True)
        row = self.session.scalar(query.with_for_update() if lock else query)
        if row is None:
            raise ApiError(404, 'NOT_FOUND', 'Користувача не знайдено.')
        return row

    def version(self, uid):
        row = self.session.get(UserSecurityState, uid, populate_existing=True)
        return row.security_version if row else 0

    def check_version(self, expected, actual):
        if expected != actual:
            raise ApiError(409, 'VERSION_CONFLICT', 'Стан уже змінено.', {'current_version': actual})

    def user_read(self, row):
        assigned = self.session.get(SystemRoleAssignment, (row.id, 'operator'), populate_existing=True)
        return AdminUserRead(id=row.id, email=row.email, display_name=row.display_name, locale=row.locale,
            is_active=row.is_active, is_operator=bool(row.is_active and assigned and assigned.is_active),
            version=self.version(row.id), created_at=row.created_at)

    def create_user(self, payload):
        self.guard(global_scope=True)
        old = self.session.get(User, payload.id)
        if old:
            if (old.email == payload.email and old.display_name == payload.display_name and old.locale == payload.locale
                    and verify_password(old.password_hash, payload.password.get_secret_value())):
                return self.user_read(old), False
            raise ApiError(409, 'IDEMPOTENCY_CONFLICT', 'UUID користувача вже зайнято.')
        row = User(id=payload.id, email=payload.email, display_name=payload.display_name, locale=payload.locale,
                   password_hash=hash_password(payload.password.get_secret_value()))
        self.session.add(row)
        self.session.flush()
        self.audit('admin.user_create', 'user', row.id, {'fields': ['email', 'display_name', 'locale']})
        return self.user_read(row), True

    def patch_user(self, uid, payload):
        self.guard(global_scope=True)
        row = self.user(uid, lock=True)
        self.check_version(payload.expected_version, self.version(uid))
        changes = payload.model_dump(exclude_unset=True, exclude={'expected_version'})
        fields = [key for key, value in changes.items() if getattr(row, key) != value]
        if fields:
            revoke_user_tokens(self.session, actor_id=self.actor.id, user_id=uid)
            for key in fields:
                setattr(row, key, changes[key])
            self.audit('admin.user_update', 'user', uid, {'fields': sorted(fields)})
            self.session.flush()
        return self.user_read(row)

    def remaining_admin(self, farm_id, uid):
        return self.session.scalar(select(func.count()).select_from(FarmMembership).join(User).where(
            FarmMembership.farm_id == farm_id, FarmMembership.user_id != uid, FarmMembership.role == 'admin',
            FarmMembership.is_active.is_(True), User.is_active.is_(True)))

    def remaining_operator(self, uid):
        return self.session.scalar(select(func.count()).select_from(SystemRoleAssignment).join(User, User.id == SystemRoleAssignment.user_id).where(
            SystemRoleAssignment.user_id != uid, SystemRoleAssignment.is_active.is_(True), User.is_active.is_(True)))

    def user_state(self, uid, payload):
        self.guard(global_scope=True, target_user=uid)
        row = self.user(uid, lock=True)
        self.check_version(payload.expected_version, self.version(uid))
        if row.is_active == payload.is_active:
            return self.user_read(row)
        role = self.session.get(SystemRoleAssignment, (uid, 'operator'))
        if not payload.is_active:
            if role and role.is_active and not self.remaining_operator(uid):
                raise ApiError(409, 'LAST_OPERATOR', 'Не можна деактивувати останнього чинного оператора.')
            for farm in self.session.scalars(select(FarmMembership.farm_id).where(
                    FarmMembership.user_id == uid, FarmMembership.role == 'admin', FarmMembership.is_active.is_(True))):
                if not self.remaining_admin(farm, uid):
                    raise ApiError(409, 'LAST_FARM_ADMIN', 'Спочатку призначте іншого чинного адміністратора.', {'farm_id': str(farm)})
        revoke_user_tokens(self.session, actor_id=self.actor.id, user_id=uid)
        old = row.is_active
        row.is_active = payload.is_active
        self.audit('admin.user_state', 'user', uid, {'is_active_before': old, 'is_active_after': row.is_active})
        self.session.flush()
        return self.user_read(row)

    def password_reset(self, uid, payload):
        self.guard(global_scope=True)
        actor = self.user(self.actor.id)
        if not verify_password(actor.password_hash, payload.operator_password.get_secret_value()):
            raise ApiError(403, 'REAUTH_REQUIRED', 'Підтвердіть пароль оператора.')
        row = self.user(uid, lock=True)
        self.check_version(payload.expected_version, self.version(uid))
        new_hash = hash_password(payload.new_password.get_secret_value())
        revoke_user_tokens(self.session, actor_id=self.actor.id, user_id=uid)
        row.password_hash = new_hash
        self.audit('admin.password_reset', 'user', uid, {'fields': ['password']})
        return self.user_read(row)

    def revoke(self, uid, payload):
        self.guard(global_scope=True)
        row = self.user(uid, lock=True)
        self.check_version(payload.expected_version, self.version(uid))
        revoke_user_tokens(self.session, actor_id=self.actor.id, user_id=uid)
        return self.user_read(row)

    def operator_role(self, uid, payload):
        self.guard(global_scope=True)
        actor = self.user(self.actor.id)
        if not verify_password(actor.password_hash, payload.operator_password.get_secret_value()):
            raise ApiError(403, 'REAUTH_REQUIRED', 'Підтвердіть пароль оператора.')
        row = self.user(uid, lock=True)
        self.check_version(payload.expected_version, self.version(uid))
        role = self.session.get(SystemRoleAssignment, (uid, 'operator'), populate_existing=True)
        before = bool(role and role.is_active)
        if before == payload.is_active:
            return self.user_read(row)
        if payload.is_active and not row.is_active:
            raise ApiError(409, 'ACCOUNT_INACTIVE', 'Спочатку активуйте обліковий запис.')
        if uid == self.actor.id and payload.is_active:
            raise ApiError(403, 'SELF_PROMOTION', 'Самопідвищення повноважень заборонено.')
        if not payload.is_active and row.is_active and not self.remaining_operator(uid):
            raise ApiError(409, 'LAST_OPERATOR', 'Не можна відкликати останнього чинного оператора.')
        revoke_user_tokens(self.session, actor_id=self.actor.id, user_id=uid)
        if role is None:
            role = SystemRoleAssignment(user_id=uid, role='operator')
            self.session.add(role)
        role.is_active, role.granted_by, role.granted_at = payload.is_active, self.actor.id, datetime.now(timezone.utc)
        self.audit('admin.operator_role', 'user', uid, {'is_active_before': before, 'is_active_after': role.is_active})
        self.session.flush()
        return self.user_read(row)

    def member_version_row(self, farm_id, uid):
        return self.session.scalar(select(SystemSetting).where(SystemSetting.scope == 'farm',
            SystemSetting.farm_id == farm_id, SystemSetting.key == 'admin.membership.'+str(uid)).execution_options(populate_existing=True))

    def member_read(self, row):
        user = self.user(row.user_id)
        version = self.member_version_row(row.farm_id, row.user_id)
        return MembershipRead(farm_id=row.farm_id, user_id=row.user_id, role=row.role, is_active=row.is_active,
            account_is_active=user.is_active, display_name=user.display_name, version=version.version if version else 0)

    def membership(self, farm_id, uid, payload, *, global_scope=False):
        self.guard(farm_id=farm_id, global_scope=global_scope)
        user = self.user(uid, lock=True)
        row = self.session.get(FarmMembership, (farm_id, uid), populate_existing=True)
        version = self.member_version_row(farm_id, uid)
        self.check_version(payload.expected_version, version.version if version else 0)
        if payload.is_active and not user.is_active:
            raise ApiError(409, 'ACCOUNT_INACTIVE', 'Користувач неактивний глобально.')
        if row and row.role == payload.role and row.is_active == payload.is_active:
            return self.member_read(row)
        if uid == self.actor.id and payload.is_active and (row is None or not row.is_active or (row.role == 'worker' and payload.role == 'admin')):
            raise ApiError(403, 'SELF_PROMOTION', 'Не можна підвищувати власне членство.')
        if row and row.is_active and row.role == 'admin' and user.is_active and (not payload.is_active or payload.role != 'admin'):
            if not self.remaining_admin(farm_id, uid):
                raise ApiError(409, 'LAST_FARM_ADMIN', 'Потрібен інший чинний адміністратор.')
        before = {'role_before': row.role, 'is_active_before': row.is_active} if row else {}
        if row is None:
            row = FarmMembership(farm_id=farm_id, user_id=uid, role=payload.role, is_active=payload.is_active)
            self.session.add(row)
        row.role, row.is_active = payload.role, payload.is_active
        if version is None:
            version = SystemSetting(scope='farm', farm_id=farm_id, key='admin.membership.'+str(uid),
                                    value={'user_id': str(uid)}, version=1, changed_by=self.actor.id)
            self.session.add(version)
        else:
            version.version += 1
            version.changed_by, version.updated_at = self.actor.id, datetime.now(timezone.utc)
        self.audit('admin.membership_update', 'user', uid, {**before, 'role_after': row.role,
            'is_active_after': row.is_active, 'version': version.version}, farm_id=farm_id)
        self.session.flush()
        return self.member_read(row)

    def station_change(self, farm_id, uid, payload, operation):
        self.guard(farm_id=farm_id)
        row = self.session.scalar(select(Station).where(Station.farm_id == farm_id, Station.id == uid)
                                  .execution_options(populate_existing=True))
        if row is None:
            raise ApiError(404, 'NOT_FOUND', 'Станцію не знайдено.')
        self.check_version(payload.expected_version, row.version)
        if row.archived_at is not None:
            raise ApiError(409, 'STATION_ARCHIVED', 'Станцію архівовано.')
        if row.key_revoked_at is not None and operation != 'revoke-key':
            raise ApiError(409, 'STATION_KEY_REVOKED', 'Скомпрометований ключ не можна відновити.')
        now, token = datetime.now(timezone.utc), None
        if operation in {'token', 'rotate-token'}:
            if row.deactivated_at is not None:
                raise ApiError(409, 'STATION_TERMINAL', 'Завершене джерело допускає лише admin recovery.')
            if (operation == 'token') == (row.token_digest is not None):
                raise ApiError(409, 'TOKEN_STATE_CONFLICT', 'Первинна видача та ротація мають різні передумови.')
            token = new_station_token()
            row.token_digest = station_token_digest(token)
        elif operation == 'state':
            if row.is_active == payload.is_active:
                return row, None
            if payload.is_active:
                if row.deactivated_at is not None or row.token_digest is None:
                    raise ApiError(409, 'STATION_TERMINAL', 'Активація лише первинного джерела з виданим токеном.')
                row.is_active = True
            else:
                row.is_active, row.deactivated_at, row.token_digest = False, now, None
        else:
            if row.key_revoked_at is not None:
                return row, None
            row.is_active, row.key_revoked_at = False, now
            row.deactivated_at, row.token_digest = row.deactivated_at or now, None
        row.version += 1
        row.updated_at = now
        farm = lock_farm(self.session, farm_id)
        record_change(self.session, farm, 'station', row, self.actor.id)
        self.audit('admin.station_'+operation.replace('-', '_'), 'station', uid,
            {'version': row.version, 'is_active_after': row.is_active, 'key_revoked': row.key_revoked_at is not None}, farm_id=farm_id)
        self.session.flush()
        return row, token

    def setting_read(self, key):
        if key not in GLOBAL_SETTINGS:
            raise ApiError(404, 'SETTING_NOT_ALLOWED', 'Параметр не належить до дозволеного списку.')
        row = self.session.scalar(select(SystemSetting).where(SystemSetting.scope == 'system',
            SystemSetting.farm_id.is_(None), SystemSetting.key == key))
        value = row.value if row else {'value': GLOBAL_SETTINGS[key][0]}
        try:
            result = SettingRead(key=key, version=row.version if row else 0, value=value)
            if result.value.value > GLOBAL_SETTINGS[key][1]:
                raise ValueError()
            return result
        except (ValidationError, ValueError):
            raise ApiError(503, 'SETTINGS_INVALID', 'Параметр у БД потребує виправлення.') from None

    def put_setting(self, key, payload):
        self.guard(global_scope=True)
        current = self.setting_read(key)
        self.check_version(payload.expected_version, current.version)
        if payload.value.value > GLOBAL_SETTINGS[key][1]:
            raise ApiError(422, 'VALIDATION_ERROR', 'Значення поза діапазоном параметра.')
        row = self.session.scalar(select(SystemSetting).where(SystemSetting.scope == 'system',
            SystemSetting.farm_id.is_(None), SystemSetting.key == key))
        if row is None:
            row = SystemSetting(scope='system', key=key, version=1, value=payload.value.model_dump(), changed_by=self.actor.id)
            self.session.add(row)
        else:
            row.version += 1
            row.value = payload.value.model_dump()
            row.changed_by, row.updated_at = self.actor.id, datetime.now(timezone.utc)
        self.session.flush()
        self.audit('admin.setting_update', 'system_setting', row.id,
            {'key': key, 'previous': current.value.value, 'current': payload.value.value, 'version': row.version})
        self.session.flush()
        return self.setting_read(key)
