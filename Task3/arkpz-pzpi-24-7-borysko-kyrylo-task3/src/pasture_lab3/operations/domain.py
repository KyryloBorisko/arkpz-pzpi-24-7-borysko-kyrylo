"""Обмежений перенос каталогу/польового журналу; без відновлення credentials."""
from datetime import datetime, timezone
from uuid import uuid5
from sqlalchemy import select
from pasture_db.models import Pasture, WaterPoint, Inspection, Issue, IssueEvent
from pasture_db.repositories import Repository, lock_farm, record_change
from ..models import SystemSetting
from .schemas import DomainDocument, MAX_JSON_BYTES
from .files import encoded, OperationError

TABLES = {'pastures': Pasture, 'water_points': WaterPoint, 'inspections': Inspection, 'issues': Issue}
SETTING_KEYS = {'analytics': 'analytics.parameters.v1', 'planning': 'planning.parameters.v1'}


def export_document(session, farm_id):
    raw = dict(format='pasture-domain-v1', source_farm_id=str(farm_id), exported_at=datetime.now(timezone.utc).isoformat(), settings={})
    for key, model in TABLES.items():
        deleted = model.deleted_at if model is Inspection else model.archived_at
        statement = select(model).where(model.farm_id == farm_id, deleted.is_(None))
        if model is Issue:
            statement = statement.where(Issue.station_id.is_(None))
        rows = session.scalars(statement.order_by(model.id).limit(1001)).all()
        if len(rows) > 1000:
            raise OperationError('EXPORT_LIMIT')
        schema = DomainDocument.model_fields[key].annotation.__args__[0]
        fields = schema.model_fields
        result = []
        for row in rows:
            values = {name: getattr(row, name) for name in fields}
            # Decimal/RFC3339 проходять ті самі строгі вхідні контракти, що й Task2.
            from decimal import Decimal
            from uuid import UUID
            for name, value in values.items():
                if isinstance(value, (Decimal, UUID)):
                    values[name] = str(value)
                elif isinstance(value, datetime):
                    values[name] = value.isoformat()
            result.append(values)
        raw[key] = result
    # Лише повністю зв’язані активні підграфи; не експортувати посилання на приховані/deleted цілі.
    p = {r['id'] for r in raw['pastures']}
    raw['water_points'] = [r for r in raw['water_points'] if r['pasture_id'] in p]
    w = {r['id'] for r in raw['water_points']}
    raw['inspections'] = [r for r in raw['inspections'] if r['pasture_id'] in p and (not r['water_point_id'] or r['water_point_id'] in w)]
    ins = {r['id'] for r in raw['inspections']}
    raw['issues'] = [r for r in raw['issues'] if (r['pasture_id'] in p or r['water_point_id'] in w)]
    for row in raw['issues']:
        if row['inspection_id'] not in ins:
            row['inspection_id'] = None
    for key, setting_key in SETTING_KEYS.items():
        row = session.scalar(select(SystemSetting).where(SystemSetting.scope == 'farm', SystemSetting.farm_id == farm_id, SystemSetting.key == setting_key))
        if row:
            raw['settings'][key] = row.value
    if sum(len(raw[key]) for key in TABLES)>1000:
        raise OperationError('EXPORT_LIMIT')
    document = DomainDocument.model_validate(raw)
    body = encoded(document.model_dump(mode='json'))
    if len(body) > MAX_JSON_BYTES:
        raise OperationError('EXPORT_LIMIT')
    return document


def import_document(session, farm_id, actor_id, document):
    if len(encoded(document.model_dump(mode='json'))) > MAX_JSON_BYTES:
        raise OperationError('IMPORT_LIMIT')
    lock_farm(session, farm_id)
    def mapped(kind, value):
        if value is None:
            return None
        return value if farm_id == document.source_farm_id else uuid5(farm_id, str(document.source_farm_id)+':'+kind+':'+str(value))
    created, skipped = 0, 0
    refs = {'pasture_id': 'pastures', 'water_point_id': 'water_points', 'inspection_id': 'inspections'}
    for kind, model in TABLES.items():
        for record in getattr(document, kind):
            values = record.model_dump()
            values['id'] = mapped(kind, record.id)
            for field, ref_kind in refs.items():
                if field in values:
                    values[field] = mapped(ref_kind, values[field])
            old = session.get(model, values['id'])
            if old is not None:
                deleted = getattr(old, 'deleted_at', None) or getattr(old, 'archived_at', None)
                if old.farm_id != farm_id or deleted or any(getattr(old, field) != value for field, value in values.items()):
                    raise OperationError('IMPORT_CONFLICT')
                skipped += 1
                continue
            if model is Issue:
                row = Issue(farm_id=farm_id, reported_by=actor_id, source='manual', **values)
                session.add(row); session.flush()
                farm = lock_farm(session, farm_id)
                record_change(session, farm, 'issue', row, actor_id)
                events = [('created', None, 'open')]
                if row.status != 'open':
                    events.append(('status_changed', 'open', row.status))
                for event_kind, old_status, new_status in events:
                    event = IssueEvent(farm_id=farm_id, issue_id=row.id, actor_id=actor_id,
                        event_kind=event_kind, old_status=old_status, new_status=new_status)
                    session.add(event); session.flush()
                    record_change(session, farm, 'issue_event', event, actor_id)
            else:
                Repository(session, model, farm_id, actor_id).create(**values)
            created += 1
    for key, setting_key in SETTING_KEYS.items():
        parameters = getattr(document.settings, key)
        if parameters is None:
            continue
        value = parameters.model_dump(mode='json')
        old = session.scalar(select(SystemSetting).where(SystemSetting.scope == 'farm', SystemSetting.farm_id == farm_id, SystemSetting.key == setting_key))
        if old and old.value != value:
            raise OperationError('IMPORT_CONFLICT')
        if not old:
            session.add(SystemSetting(scope='farm', farm_id=farm_id, key=setting_key, value=value, version=1, changed_by=actor_id))
    session.flush()
    return dict(created=created, skipped=skipped)
