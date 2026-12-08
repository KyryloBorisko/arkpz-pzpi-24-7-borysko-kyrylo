"""Читання предметних журналів і транзакційне додавання коментаря."""
from datetime import datetime, timezone
from sqlalchemy import select, tuple_
from .models import Inspection, Photo, Issue, IssueEvent
from .repositories import lock_farm, record_change


class FieldRepository:
    def __init__(self, session, farm_id):
        self.session, self.farm_id = session, farm_id

    def page(self, model, filters, *, limit, position=None):
        query = select(model).where(model.farm_id == self.farm_id)
        deleted = getattr(model, "deleted_at", None)
        if deleted is None:
            deleted = getattr(model, "archived_at", None)
        if deleted is not None:
            query = query.where(deleted.is_(None))
        for name, value in filters.items():
            if value is not None:
                query = query.where(getattr(model, name) == value)
        time_column = {Inspection: "occurred_at", Issue: "opened_at", IssueEvent: "created_at"}.get(model)
        from uuid import UUID
        if time_column:
            column = getattr(model, time_column)
            if position:
                query = query.where(tuple_(column, model.id) > (datetime.fromisoformat(position[0]), UUID(position[1])))
            query = query.order_by(column, model.id)
        else:
            if position:
                query = query.where(model.id > UUID(position[0]))
            query = query.order_by(model.id)
        return list(self.session.scalars(query.limit(limit)))

    def comment(self, issue, actor_id, *, id, note):
        farm = lock_farm(self.session, self.farm_id)
        issue.version += 1
        issue.updated_at = datetime.now(timezone.utc)
        event = IssueEvent(id=id, farm_id=self.farm_id, issue_id=issue.id, actor_id=actor_id,
            event_kind="commented", old_status=issue.status, new_status=issue.status, note=note,
            created_at=datetime.now(timezone.utc))
        self.session.add(event)
        self.session.flush()
        record_change(self.session, farm, "issue", issue, actor_id)
        record_change(self.session, farm, "issue_event", event, actor_id)
        self.session.flush()
        return event
