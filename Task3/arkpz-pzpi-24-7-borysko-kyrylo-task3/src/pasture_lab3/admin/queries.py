"""Читання в дозволеній області, підписані курсори та безпечні проєкції."""
from datetime import datetime, timedelta, timezone
from uuid import UUID
from sqlalchemy import and_, or_, select, func, tuple_, text
from pasture_db.api_errors import ApiError
from pasture_db.models import User, FarmMembership, Station
from pasture_db.security import CursorCodec
from ..models import SystemRoleAssignment, SystemSetting, AuditEvent, MaintenanceJob
from ..analytics.models import AnalysisRun
from ..llm.models import LLMGeneration
from .service import AdminService
from .schemas import AuditRead, StationStateRead, MonitoringRead


class AdminQueries:
    def __init__(self, session, actor):
        self.session, self.actor = session, actor
        self.service = AdminService(session, actor)

    def page(self, statement, model, params, resource, scope, convert, *, timeline=False):
        filters = params.model_dump(mode='json', exclude={'cursor', 'limit'}, exclude_none=True)
        context = dict(resource='admin.'+resource, user_id=str(self.actor.id), scope=str(scope), limit=params.limit, filters=filters)
        codec = CursorCodec(self.actor.request.app.state.settings)
        column = model.user_id if model is FarmMembership else model.id
        if params.cursor:
            _, position = codec.decode(params.cursor, context)
            try:
                if timeline:
                    if len(position) != 2:
                        raise ValueError()
                    at, uid = datetime.fromisoformat(position[0]), UUID(position[1])
                    if at.tzinfo is None:
                        raise ValueError()
                    statement = statement.where(tuple_(model.created_at, column) > (at, uid))
                else:
                    if len(position) != 1:
                        raise ValueError()
                    statement = statement.where(column > UUID(position[0]))
            except (ValueError, TypeError, AttributeError):
                raise ApiError(400, 'INVALID_CURSOR', 'Позиція курсора некоректна.') from None
        ordering = [model.created_at, column] if timeline else [column]
        rows = self.session.scalars(statement.order_by(*ordering).limit(params.limit+1)).all()
        shown = rows[:params.limit]
        position = ([shown[-1].created_at.isoformat(), str(getattr(shown[-1], column.key))] if timeline else
                    [str(getattr(shown[-1], column.key))]) if shown else None
        cursor = codec.encode(context, position) if len(rows) > params.limit else None
        return dict(items=[convert(row) for row in shown], next_cursor=cursor)

    def users(self, params):
        statement = select(User)
        if params.q:
            statement = statement.where(or_(User.email.icontains(params.q, autoescape=True), User.display_name.icontains(params.q, autoescape=True)))
        if params.is_active is not None:
            statement = statement.where(User.is_active == params.is_active)
        assigned = select(SystemRoleAssignment.user_id).where(SystemRoleAssignment.user_id == User.id,
            SystemRoleAssignment.is_active.is_(True)).exists()
        if params.is_operator is not None:
            effective = and_(assigned, User.is_active.is_(True))
            statement = statement.where(effective if params.is_operator else ~effective)
        if params.farm_id:
            statement = statement.where(select(FarmMembership.user_id).where(FarmMembership.user_id == User.id,
                FarmMembership.farm_id == params.farm_id, FarmMembership.is_active.is_(True)).exists())
        return self.page(statement, User, params, 'users', 'system', self.service.user_read)

    def members(self, farm_id, params):
        statement = select(FarmMembership).where(FarmMembership.farm_id == farm_id)
        if params.role:
            statement = statement.where(FarmMembership.role == params.role)
        if params.is_active is not None:
            statement = statement.where(FarmMembership.is_active == params.is_active)
        return self.page(statement, FarmMembership, params, 'memberships', farm_id, self.service.member_read)

    def audit(self, params, farm_id=None):
        statement = select(AuditEvent)
        scope = farm_id or 'system'
        if farm_id is not None:
            statement = statement.where(AuditEvent.farm_id == farm_id)
        elif getattr(params, 'farm_id', None):
            statement = statement.where(AuditEvent.farm_id == params.farm_id)
        for key in ('actor_id', 'action', 'target_type', 'outcome'):
            value = getattr(params, key)
            if value is not None:
                statement = statement.where(getattr(AuditEvent, key) == value)
        if params.from_time:
            statement = statement.where(AuditEvent.created_at >= params.from_time)
        if params.to_time:
            statement = statement.where(AuditEvent.created_at < params.to_time)
        def safe(row):
            # Імена змінених полів, enum/лічильники; не довільні описи/тіла запитів.
            keys = {'fields', 'role_before', 'role_after', 'is_active_before', 'is_active_after', 'key_revoked',
                    'version', 'security_version', 'cutoff', 'algorithm', 'objects', 'status', 'code', 'provider',
                    'key', 'previous', 'current'}
            details = {key: value for key, value in row.details.items() if key in keys}
            return AuditRead(**{key: getattr(row, key) for key in AuditRead.model_fields if key != 'details'}, details=details)
        return self.page(statement, AuditEvent, params, 'audit', scope, safe, timeline=True)

    def station_states(self, farm_id, stations):
        from .station_status import station_states
        return station_states(self.session, farm_id, stations)

    def station(self, farm_id, uid):
        row = self.session.scalar(select(Station).where(Station.farm_id == farm_id, Station.id == uid))
        if row is None:
            raise ApiError(404, 'NOT_FOUND', 'Станцію не знайдено.')
        return self.station_states(farm_id, [row])[0]

    def stations(self, farm_id, params):
        statement = select(Station).where(Station.farm_id == farm_id)
        if params.is_active is not None:
            statement = statement.where(Station.is_active == params.is_active)
        result = self.page(statement, Station, params, 'stations', farm_id, lambda row: row)
        result['items'] = self.station_states(farm_id, result['items'])
        return result

    def monitoring(self, farm_id=None):
        self.session.execute(text('SELECT 1'))
        now = datetime.now(timezone.utc)
        hours = self.service.setting_read('monitoring.activity_window_hours').value.value
        overdue = self.service.setting_read('monitoring.job_overdue_minutes').value.value
        since = now-timedelta(hours=hours)
        users = select(User)
        if farm_id:
            users = users.join(FarmMembership).where(FarmMembership.farm_id == farm_id)
        user_rows = users.subquery()
        user_counts = dict(total=self.session.scalar(select(func.count()).select_from(user_rows)),
            active=self.session.scalar(select(func.count()).select_from(user_rows).where(user_rows.c.is_active.is_(True))))
        if farm_id:
            user_counts['active_memberships'] = self.session.scalar(select(func.count()).select_from(FarmMembership).where(
                FarmMembership.farm_id == farm_id, FarmMembership.is_active.is_(True)))
            user_counts['effective_users'] = self.session.scalar(select(func.count()).select_from(FarmMembership).join(User).where(
                FarmMembership.farm_id == farm_id, FarmMembership.is_active.is_(True), User.is_active.is_(True)))
        def scoped(query, model):
            return query.where(model.farm_id == farm_id) if farm_id else query
        stations = scoped(select(Station), Station).subquery()
        station_counts = dict(total=self.session.scalar(select(func.count()).select_from(stations)),
            active=self.session.scalar(select(func.count()).select_from(stations).where(stations.c.is_active.is_(True))),
            key_revoked=self.session.scalar(select(func.count()).select_from(stations).where(stations.c.key_revoked_at.is_not(None))))
        analyses = self.session.scalar(scoped(select(func.count()).select_from(AnalysisRun).where(AnalysisRun.created_at >= since), AnalysisRun))
        llm = dict(self.session.execute(scoped(select(LLMGeneration.status, func.count()).where(
            LLMGeneration.created_at >= since).group_by(LLMGeneration.status), LLMGeneration)).all())
        jobs = dict(self.session.execute(scoped(select(MaintenanceJob.state, func.count()).group_by(MaintenanceJob.state), MaintenanceJob)).all())
        recent_jobs = self.session.scalars(scoped(select(MaintenanceJob).order_by(MaintenanceJob.created_at.desc(), MaintenanceJob.id).limit(10), MaintenanceJob)).all()
        safe_jobs = [dict(id=str(j.id), job_type=j.job_type, state=j.state, attempts=j.attempts,
            error='JOB_FAILED' if j.state == 'failed' else 'LEASE_EXPIRED' if j.state == 'running' and j.lease_expires_at <= now else
                  'PENDING_OVERDUE' if j.state == 'pending' and j.available_at < now-timedelta(minutes=overdue) else None,
            has_error=j.error_code is not None) for j in recent_jobs]
        return MonitoringRead(scope='farm' if farm_id else 'system', farm_id=farm_id, checked_at=now, server='up',
            postgres='available', activity_window_hours=hours, users=user_counts, stations=station_counts,
            analysis_runs=analyses, llm_generations=llm, background_jobs={'worker_implemented': True,
                'worker_mode': 'local-cli', 'parallelism': 1, 'counts': jobs, 'recent': safe_jobs})
