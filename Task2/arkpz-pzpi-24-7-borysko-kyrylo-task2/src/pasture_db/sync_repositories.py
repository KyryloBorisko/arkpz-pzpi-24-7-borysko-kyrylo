"""Квитанції та незмінні проєкції; транзакцію/авторизацію задає сервіс."""
from sqlalchemy import select
from .models import SyncOperation, FarmChange, Farm


class SyncRepository:
    def __init__(self, session, farm_id):
        self.session, self.farm_id = session, farm_id

    def receipt(self, user_id, operation_id):
        return self.session.get(SyncOperation, (self.farm_id, user_id, operation_id), populate_existing=True)

    def save_receipt(self, user_id, command, payload_hash, status, body):
        row=SyncOperation(farm_id=self.farm_id,user_id=user_id,operation_id=command.operation_id,
            resource_type=command.resource_type,resource_id=command.resource_id,payload_hash=payload_hash,
            http_status=status,response_body=body)
        self.session.add(row)
        self.session.flush()

    def watermark(self):
        return self.session.scalar(select(Farm.sync_revision).where(Farm.id==self.farm_id))

    def changes(self, after, until, limit):
        return list(self.session.scalars(select(FarmChange).where(FarmChange.farm_id==self.farm_id,
            FarmChange.revision>after,FarmChange.revision<=until).order_by(FarmChange.revision).limit(limit)))
