"""Кожна offline-команда — окремий commit разом із квитанцією."""
from datetime import datetime
from decimal import Decimal
from uuid import UUID
import hashlib
import json

from sqlalchemy.exc import IntegrityError, DBAPIError
from .api_errors import ApiError
from .models import Inspection, Issue, IssueEvent, StationDeployment
from .repositories import RecordNotFound, ConflictError, RESOURCE_TYPES
from .field_services import FieldService
from .field_schemas import InspectionCreate, IssueCreate, InspectionRead, IssueRead
from .services import IdentityService
from .security import CursorCodec
from .sync_repositories import SyncRepository
from .sync_schemas import Tombstone

PUBLIC_MODELS = {name: model for model, name in RESOURCE_TYPES.items()} | {
    "issue_event": IssueEvent, "station_deployment": StationDeployment,
}


def canonical_value(value):
    if isinstance(value, datetime):
        from .telemetry import aware_utc
        return aware_utc(value).isoformat(timespec="microseconds").replace("+00:00","Z")
    if isinstance(value, Decimal):
        if value == 0:
            return "0"
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {k:canonical_value(v) for k,v in value.items()}
    if isinstance(value, list):
        return [canonical_value(v) for v in value]
    return value


def command_hash(command):
    values={"resource_type":command.resource_type,"resource_id":command.resource_id,"action":command.action,
        "base_version":getattr(command,"base_version",None),"data":command.data.model_dump(exclude_unset=True)}
    encoded=json.dumps(canonical_value(values),sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False)
    return hashlib.sha256(("pasture-offline-v1\n"+encoded).encode("utf-8")).hexdigest()


def operation_error(exc):
    if isinstance(exc, ApiError):
        status=409 if exc.status==412 else exc.status
        result={"code":exc.code,"message":exc.message}
        if "current_version" in exc.details:
            result["current_version"]=exc.details["current_version"]
        return status,result
    if isinstance(exc, RecordNotFound):
        return 404,{"code":"NOT_FOUND","message":"Об'єкт не знайдено у господарстві."}
    if isinstance(exc, ConflictError):
        return 409,{"code":"RESOURCE_CONFLICT","message":"Конфлікт поточного стану."}
    if isinstance(exc, IntegrityError):
        status=409 if getattr(exc.orig,"sqlstate",None) in {"23505","23P01"} else 422
        return status,{"code":"RESOURCE_CONFLICT" if status==409 else "VALIDATION_ERROR","message":"Порушено обмеження даних."}
    if isinstance(exc, DBAPIError):
        return 503,{"code":"STORAGE_UNAVAILABLE","message":"База даних тимчасово недоступна; повторіть ту саму команду."}
    return 422,{"code":"VALIDATION_ERROR","message":"Команда несумісна з поточним станом."}


class OperationsService:
    def __init__(self, sessions, settings, farm_id, user_id):
        self.sessions,self.settings,self.farm_id,self.user_id=sessions,settings,farm_id,user_id

    @staticmethod
    def authorize(service, command):
        model=Inspection if command.resource_type=="inspection" else Issue
        if command.action=="create":
            row=service.read.global_id(model,command.resource_id)
            if row is None:
                return None
            if row.farm_id!=service.access.farm_id:
                raise RecordNotFound()
        else:
            row=service.get(model,command.resource_id,deleted=True)
        if model is Inspection or command.action=="create" or {"title","description"}&command.data.model_fields_set:
            service.owner(row)
        return row

    def execute(self, command):
        digest=command_hash(command)
        # Повернення з with відбувається лише після реального commit; помилка
        # commit не може видати успішний results до клієнта.
        with self.sessions.begin() as session:
            access=IdentityService(session,self.settings).membership(self.farm_id,self.user_id,write=True)
            service=FieldService(session,access)
            repo=SyncRepository(session,self.farm_id)
            receipt=repo.receipt(self.user_id,command.operation_id)
            if receipt is not None and receipt.payload_hash!=digest:
                raise ApiError(409,"OPERATION_REUSED","operation_id уже використаний для іншої команди.")
            row=self.authorize(service,command)
            if receipt is not None:
                if row is None:
                    raise RecordNotFound()
                read_type=Tombstone if command.action=="delete" else InspectionRead if command.resource_type=="inspection" else IssueRead
                body=read_type.model_validate(receipt.response_body).model_dump(mode="json")
                return {"operation_id":command.operation_id,"status":receipt.http_status,"replayed":True,"body":body}
            if row is not None and service.repo(type(row))._is_deleted(row):
                raise ApiError(409,"RESOURCE_DELETED","Об'єкт уже логічно вилучено або архівовано.",{"current_version":row.version})
            if command.action=="create":
                dto_type=InspectionCreate if command.resource_type=="inspection" else IssueCreate
                dto=dto_type(id=command.resource_id,**command.data.model_dump(mode="json",exclude_unset=True))
                result,created=(service.create_inspection(dto) if command.resource_type=="inspection" else service.create_issue(dto))
                status,body=(201 if created else 200),result.model_dump(mode="json")
            elif command.action=="update":
                result=(service.update_inspection(command.resource_id,command.data,command.base_version)
                    if command.resource_type=="inspection" else service.update_issue(command.resource_id,command.data,command.base_version))
                status,body=200,result.model_dump(mode="json")
            else:
                service.delete(Inspection,command.resource_id,command.base_version)
                deleted=service.get(Inspection,command.resource_id,deleted=True)
                status,body=200,Tombstone.model_validate(deleted).model_dump(mode="json")
            repo.save_receipt(self.user_id,command,digest,status,body)
            return {"operation_id":command.operation_id,"status":status,"replayed":False,"body":body}

    def batch(self, payload):
        results=[]
        for command in payload.operations:
            try:
                result=self.execute(command)
            except (ApiError,RecordNotFound,ConflictError,ValueError,DBAPIError) as exc:
                status,error=operation_error(exc)
                result={"operation_id":command.operation_id,"status":status,"replayed":False,"error":error}
            results.append(result)
        return {"results":results}


class ChangesService:
    def __init__(self, session, settings, access):
        self.repo=SyncRepository(session,access.farm_id)
        self.codec=CursorCodec(settings)
        self.context={"kind":"farm-changes","contract":"farm-changes-v1","farm":str(access.farm_id),"user":str(access.user_id)}

    @staticmethod
    def public_payload(row):
        # Додатковий allowlist на межі API; не видавати секрети навіть якщо
        # помилковий старий producer записав їх до JSONB.
        if row.operation=="delete":
            allowed={"id","version","deleted_at"}
        else:
            model = PUBLIC_MODELS[row.resource_type]
            allowed=set(model.__table__.columns.keys())-{"password_hash","token_digest","storage_key"}
        return {key:value for key,value in row.payload.items() if key in allowed}

    def page(self, params, keys):
        current=self.repo.watermark()
        if params.cursor:
            if set(keys)-{"cursor","limit"}:
                raise ApiError(400,"INVALID_CURSOR","Із cursor дозволено лише limit.")
            context,position=self.codec.decode(params.cursor,self.context)
            try:
                from .schemas import counter_string
                after=counter_string(context["after"])
                until=counter_string(context["until"])
                last=counter_string(position[0])
                if len(position)!=1 or not after<=last<=until:
                    raise ValueError()
            except (ValueError,KeyError,IndexError,TypeError):
                raise ApiError(400,"INVALID_CURSOR","Некоректна позиція курсора.") from None
        else:
            after,last,until=params.after_revision,params.after_revision,current
            context={**self.context,"after":str(after),"until":str(until)}
        if not 0<=after<=last<=until<=current:
            raise ApiError(422,"VALIDATION_ERROR","Ревізія виходить за поточні межі господарства.")
        rows=self.repo.changes(last,until,params.limit+1)
        more,rows=len(rows)>params.limit,rows[:params.limit]
        final_position=rows[-1].revision if more else until
        return {"items":[{"revision":r.revision,"resource_type":r.resource_type,"resource_id":r.resource_id,
            "operation":r.operation,"payload":self.public_payload(r)} for r in rows],"watermark":until,
            "last_revision":final_position,"next_cursor":self.codec.encode(context,[str(final_position)]) if more else None}
