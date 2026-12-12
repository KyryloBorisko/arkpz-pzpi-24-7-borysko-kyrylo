"""Читання поточних проблем та їх фактичних цілей із farm isolation."""
from sqlalchemy import and_, or_, select
from pasture_db.models import Issue, StationDeployment as D
from pasture_db.api_errors import ApiError

MAX_ISSUES = 1000


def unresolved_issues(session, farm_id, targets, issues_as_of):
    pastures = [p for p, w in targets if w is None]
    waters = [w for p, w in targets if w is not None]
    statement = select(Issue, D.id, D.pasture_id, D.water_point_id).outerjoin(
        D, and_(Issue.farm_id == D.farm_id, Issue.station_id == D.station_id,
                D.starts_at <= issues_as_of, or_(D.ends_at.is_(None), D.ends_at > issues_as_of))
    ).where(Issue.farm_id == farm_id, Issue.archived_at.is_(None),
            Issue.status.in_(['open', 'in_progress']), or_(
                Issue.pasture_id.in_(pastures), Issue.water_point_id.in_(waters),
                and_(D.water_point_id.is_(None), D.pasture_id.in_(pastures)), D.water_point_id.in_(waters)
            )).order_by(Issue.id).limit(MAX_ISSUES + 1)
    rows = session.execute(statement).all()
    if len(rows) > MAX_ISSUES:
        raise ApiError(413, 'PLAN_LIMIT_EXCEEDED', 'Понад 1000 відповідних нерозв’язаних проблем.')
    result = {key: [] for key in targets}
    water_parents = {w: p for p, w in targets if w is not None}
    for issue, deployment_id, pasture_id, water_id in rows:
        if issue.station_id:
            key = pasture_id, water_id
        elif issue.water_point_id:
            key = water_parents[issue.water_point_id], issue.water_point_id
        else:
            key = issue.pasture_id, None
        if key not in result:
            continue
        result[key].append(dict(id=str(issue.id), status=issue.status, title=issue.title,
            version=issue.version, opened_at=issue.opened_at.isoformat(), updated_at=issue.updated_at.isoformat(),
            station_id=str(issue.station_id) if issue.station_id else None,
            deployment_id=str(deployment_id) if issue.station_id else None))
    return result
