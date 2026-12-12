"""Read-only проєкція: чинне членство, наявні показники та збережений план."""
from uuid import UUID
from decimal import Decimal
from sqlalchemy import select, func
from pasture_db.models import Farm, FarmMembership, Pasture, Station, Issue
from pasture_db.services import IdentityService
from pasture_db.api_errors import ApiError
from ..models import SystemRoleAssignment
from ..analytics.service import AnalyticsService
from ..analytics.calculations import calculate
from ..admin.station_status import station_states
from ..planning.models import InspectionPlan, InspectionPlanItem
from .security import WebError

STATE_LABELS = {'NORMAL': 'Норма', 'WARNING': 'Відхилення', 'STALE': 'Застарілі дані', 'NO_DATA': 'Немає даних'}
PRIORITY_LABELS = {'NONE': 'Без пріоритету', 'LOW': 'Низький', 'MEDIUM': 'Середній', 'HIGH': 'Високий', 'CRITICAL': 'Критичний'}


def context(session, request, user, farm_id=None):
    farms = session.execute(select(Farm, FarmMembership.role).join(FarmMembership,
        FarmMembership.farm_id == Farm.id).where(FarmMembership.user_id == user.id,
        FarmMembership.is_active.is_(True)).order_by(Farm.name, Farm.id)).all()
    operator = session.scalar(select(SystemRoleAssignment.user_id).where(
        SystemRoleAssignment.user_id == user.id, SystemRoleAssignment.role == 'operator',
        SystemRoleAssignment.is_active.is_(True))) is not None
    result = dict(user=user, farms=farms, operator=operator, farm=None, role=None)
    if farm_id is None:
        if not farms:
            return result
        farm_id = farms[0][0].id
    try:
        farm_id = UUID(str(farm_id))
    except ValueError:
        raise WebError(404, 'Господарство недоступне.') from None
    # Системна роль не є членством і не відкриває приватний огляд.
    try:
        access = IdentityService(session, request.app.state.settings).membership(farm_id, user.id)
    except ApiError:
        raise WebError(404, 'Господарство недоступне.') from None
    farm = next((f for f, _ in farms if f.id == farm_id), None)
    if farm is None:
        raise WebError(404, 'Господарство недоступне.')
    try:
        parameters = AnalyticsService(session, access).settings().parameters
    except ApiError:
        raise WebError(503, 'Параметри аналітики потребують виправлення адміністратором.') from None
    stations = session.scalars(select(Station).where(Station.farm_id == farm_id,
        Station.archived_at.is_(None)).order_by(Station.name, Station.id)).all()
    # Спільна проєкція адміністративного Backend: якість часу та історичний інтервал розміщення.
    states = station_states(session, farm_id, stations)
    rows, warnings = [], 0
    for station, snapshot in zip(stations, states):
        cells = []
        for metric in snapshot.metrics:
            latest = None if metric['measurement_id'] is None else dict(id=metric['measurement_id'],
                station_id=station.id, deployment_id=metric['deployment_id'], value=Decimal(metric['value']),
                measured_at=metric['measured_at'], received_at=metric['received_at'], quality='valid', time_quality='synced')
            state = calculate([], latest, latest is not None, as_of=snapshot.as_of, hours=24,
                rule=parameters.thresholds[metric['metric_code']], max_age_minutes=parameters.max_age_minutes)['state']
            warnings += state != 'NORMAL'
            cells.append(dict(code=metric['metric_code'], value=metric['value'], state=state,
                measured_at=metric['measured_at'], received_at=metric['received_at']))
        # Кожен показник має власний стан; застарілий показник не стає свіжим від іншої величини.
        severity = {'NORMAL': 0, 'NO_DATA': 1, 'STALE': 2, 'WARNING': 3}
        state = max((c['state'] for c in cells), key=severity.get)
        rows.append(dict(station=station, cells=cells, state=state))
    plan = session.scalar(select(InspectionPlan).where(InspectionPlan.farm_id == farm_id)
        .order_by(InspectionPlan.created_at.desc(), InspectionPlan.id.desc()).limit(1))
    items = session.scalars(select(InspectionPlanItem).where(InspectionPlanItem.farm_id == farm_id,
        InspectionPlanItem.plan_id == plan.id, InspectionPlanItem.score > 0)
        .order_by(InspectionPlanItem.rank).limit(10)).all() if plan else []
    result.update(farm=farm, role=access.role, stations=rows, station_count=len(stations), warnings=warnings,
        pasture_count=session.scalar(select(func.count()).select_from(Pasture).where(Pasture.farm_id == farm_id, Pasture.archived_at.is_(None))),
        issues=session.scalar(select(func.count()).select_from(Issue).where(Issue.farm_id == farm_id,
            Issue.archived_at.is_(None), Issue.status.in_(['open', 'in_progress']))),
        plan=plan, items=items, max_age=parameters.max_age_minutes)
    return result
