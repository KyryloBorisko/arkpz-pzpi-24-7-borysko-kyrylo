"""Спільна read-only проєкція станцій; права на farm_id перевіряє викликач."""
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, and_, or_, func
from pasture_db.models import Measurement as M, StationDeployment as D
from pasture_db.api_errors import ApiError
from ..models import SystemSetting
from ..analytics.schemas import AnalyticsParameters
from .schemas import StationStateRead


def station_states(session, farm_id, stations):
    now = datetime.now(timezone.utc)
    setting = session.scalar(select(SystemSetting).where(SystemSetting.scope == 'farm',
        SystemSetting.farm_id == farm_id, SystemSetting.key == 'analytics.parameters.v1'))
    try:
        minutes = (AnalyticsParameters.model_validate(setting.value) if setting else AnalyticsParameters()).max_age_minutes
    except ValueError:
        raise ApiError(503, 'ANALYTICS_SETTINGS_INVALID', 'Параметри свіжості потребують виправлення.') from None
    ids = [row.id for row in stations]
    valid = and_(M.measured_at >= D.starts_at, or_(D.ends_at.is_(None), M.measured_at < D.ends_at))
    ranked = select(M.station_id, M.metric_code, M.id, M.value, M.measured_at, M.received_at,
        M.deployment_id, D.pasture_id, D.water_point_id,
        func.row_number().over(partition_by=(M.station_id, M.metric_code), order_by=(M.measured_at.desc(), M.id.desc())).label('n')
    ).join(D, and_(M.farm_id == D.farm_id, M.station_id == D.station_id, M.deployment_id == D.id)).where(
        M.farm_id == farm_id, D.farm_id == farm_id, M.station_id.in_(ids), valid,
        M.quality == 'valid', M.time_quality == 'synced', M.measured_at <= now, M.received_at <= now).subquery()
    latest = { (r.station_id, r.metric_code): r for r in session.execute(select(ranked).where(ranked.c.n == 1)).all() }
    result = []
    for station in stations:
        metrics = []
        for metric in ['water_level_pct', 'soil_moisture_pct', 'air_temperature_c']:
            row = latest.get((station.id, metric))
            state = 'NO_DATA' if row is None else 'FRESH' if now-row.measured_at <= timedelta(minutes=minutes) else 'STALE'
            metrics.append(dict(metric_code=metric, state=state, measurement_id=str(row.id) if row else None,
                value=str(row.value) if row else None, measured_at=row.measured_at if row else None,
                received_at=row.received_at if row else None, deployment_id=str(row.deployment_id) if row else None,
                pasture_id=str(row.pasture_id) if row else None, water_point_id=str(row.water_point_id) if row and row.water_point_id else None))
        freshness = 'FRESH' if all(m['state'] == 'FRESH' for m in metrics) else 'NO_DATA' if all(m['state'] == 'NO_DATA' for m in metrics) else 'STALE'
        result.append(StationStateRead(id=station.id, farm_id=farm_id, code=station.code,
            is_active=station.is_active, has_token=station.token_digest is not None, key_revoked_at=station.key_revoked_at,
            deactivated_at=station.deactivated_at, archived_at=station.archived_at, version=station.version,
            as_of=now, freshness=freshness, metrics=metrics))
    return result

