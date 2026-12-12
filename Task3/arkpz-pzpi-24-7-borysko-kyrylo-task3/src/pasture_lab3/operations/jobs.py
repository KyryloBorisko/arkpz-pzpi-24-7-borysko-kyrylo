"""Одна керована CLI-черга на БД; без автоповтору зовнішніх/файлових ефектів."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4
from sqlalchemy import select, text, func
from sqlalchemy.exc import IntegrityError
from pasture_db.models import User
from pasture_db.services import IdentityService, require_admin
from pasture_db.api_errors import ApiError
from ..admin.service import AdminService
from ..models import MaintenanceJob, AuditEvent, UserSecurityState
from ..services import require_operator
from .files import encoded, digest, read_file, write_file, OperationError
from .schemas import JobRead, DomainDocument, MAX_JSON_BYTES
from .domain import export_document, import_document
from .backup import create_backup

VERSION='ops-v1'


def authorize_job(session,job):
    user=session.get(User,job.requested_by,populate_existing=True)
    security=session.get(UserSecurityState,job.requested_by,populate_existing=True)
    if not user or not user.is_active or (security.security_version if security else 0)!=job.payload['security_version']:
        raise OperationError('AUTH_CHANGED')
    try:
        if job.farm_id:
            require_admin(IdentityService(session,None).membership(job.farm_id,user.id))
        else:
            require_operator(session,user.id)
    except ApiError:
        raise OperationError('AUTH_CHANGED') from None


def audit(session,job,status,code='OK'):
    session.add(AuditEvent(farm_id=job.farm_id,actor_id=job.requested_by,action='operations.'+job.job_type+'.'+status,
        target_type='maintenance_job',target_id=job.id,outcome='failure' if status=='failed' else 'success',
        details={'status':status,'code':code}))


def job_read(job):
    return JobRead(**{key:getattr(job,key) for key in JobRead.model_fields})


def enqueue(session,actor,kind,request_id,document=None,farm_id=None):
    service=AdminService(session,actor)
    service.guard(farm_id=farm_id,global_scope=farm_id is None)
    data=document.model_dump(mode='json') if document else None
    if data and len(encoded(data))>MAX_JSON_BYTES:
        raise ApiError(413,'IMPORT_LIMIT','Предметний JSON перевищує 512 KiB.')
    request_hash=digest(encoded({'kind':kind,'document':data}))
    existing=session.scalar(select(MaintenanceJob).where(MaintenanceJob.job_type==kind,
        MaintenanceJob.farm_id.is_(None) if farm_id is None else MaintenanceJob.farm_id==farm_id,
        MaintenanceJob.requested_by==actor.id,MaintenanceJob.idempotency_key==str(request_id)))
    if existing:
        if existing.payload.get('request_hash')!=request_hash:
            raise ApiError(409,'IDEMPOTENCY_CONFLICT','UUID запиту вже використано з іншим змістом.')
        return job_read(existing),False
    count=session.scalar(select(func.count()).select_from(MaintenanceJob).where(
        MaintenanceJob.state.in_(['pending','running']),MaintenanceJob.payload['ops_version'].astext==VERSION))
    if count>=20:
        raise ApiError(429,'OPERATIONS_QUEUE_FULL','До 20 незавершених експлуатаційних завдань.')
    job=MaintenanceJob(id=uuid4(),farm_id=farm_id,requested_by=actor.id,job_type=kind,max_attempts=1,
        idempotency_key=str(request_id),payload={'ops_version':VERSION,'security_version':service.version(actor.id),
        'request_hash':request_hash,'document':data})
    session.add(job);session.flush()
    audit(session,job,'queued')
    return job_read(job),True


@contextmanager
def worker_lock(engine):
    # Session advisory lock живе поза транзакцією та зникає при завершенні процесу.
    with engine.connect().execution_options(isolation_level='AUTOCOMMIT') as connection:
        if not connection.scalar(text('SELECT pg_try_advisory_lock(73100601)')):
            raise OperationError('WORKER_BUSY')
        try:
            yield
        finally:
            connection.execute(text('SELECT pg_advisory_unlock(73100601)'))


class Worker:
    def __init__(self,database,web_settings,config):
        self.database,self.web,self.config=database,web_settings,config

    def begin(self,session,job):
        now=datetime.now(timezone.utc)
        job.state,job.attempts,job.started_at='running',1,now
        job.lease_owner=uuid4().hex
        job.lease_expires_at=now+timedelta(minutes=30)
        session.flush()

    def finish(self,uid,result=None,error=None):
        with self.database.sessions.begin() as session:
            job=session.get(MaintenanceJob,uid)
            job.state='failed' if error else 'succeeded'
            job.result=result
            job.error_code=error
            job.completed_at=datetime.now(timezone.utc)
            job.lease_owner=job.lease_expires_at=None
            audit(session,job,job.state,error or 'OK')
            session.flush()
            return job_read(job)

    def perform(self,job):
        if job.job_type=='backup':
            with self.database.sessions.begin() as session:
                authorize_job(session,job)
            return create_backup(self.database,self.web.photo_storage_root,self.config,job.id)
        with self.database.sessions.begin() as session:
            from pasture_db.repositories import lock_farm
            lock_farm(session,job.farm_id)
            authorize_job(session,job)
            if job.job_type=='import':
                return import_document(session,job.farm_id,job.requested_by,DomainDocument.model_validate(job.payload['document']))
            document=export_document(session,job.farm_id)
            body=encoded(document.model_dump(mode='json'))
            write_file(self.config.folder('exports')/(str(job.id)+'.json'),body)
            return dict(artifact_id=str(job.id),sha256=digest(body),bytes=len(body),format='pasture-domain-v1')

    def execute(self,job,callback=None):
        try:
            result=callback() if callback else self.perform(job)
            return self.finish(job.id,result=result)
        except (KeyboardInterrupt,SystemExit):
            self.finish(job.id,error='WORKER_INTERRUPTED')
            raise
        except OperationError as error:
            # OperationError створюється лише з машинними кодами цього модуля, не stderr/секретами.
            return self.finish(job.id,error=str(error))
        except IntegrityError:
            return self.finish(job.id,error='IMPORT_CONFLICT' if job.job_type=='import' else 'OPERATION_FAILED')
        except Exception:
            return self.finish(job.id,error='OPERATION_FAILED')

    def run_next(self):
        with worker_lock(self.database.engine):
            with self.database.sessions.begin() as session:
                interrupted=session.scalars(select(MaintenanceJob).where(MaintenanceJob.state=='running',
                    MaintenanceJob.payload['ops_version'].astext==VERSION)).all()
                for job in interrupted:
                    job.state,job.completed_at,job.error_code='failed',datetime.now(timezone.utc),'WORKER_INTERRUPTED'
                    job.lease_owner=job.lease_expires_at=None
                    audit(session,job,'failed','WORKER_INTERRUPTED')
                job=session.scalar(select(MaintenanceJob).where(MaintenanceJob.state=='pending',
                    MaintenanceJob.job_type.in_(['backup','export','import']),MaintenanceJob.payload['ops_version'].astext==VERSION,
                    MaintenanceJob.available_at<=datetime.now(timezone.utc)).order_by(MaintenanceJob.created_at,MaintenanceJob.id).with_for_update(skip_locked=True).limit(1))
                if job is None:
                    return None
                self.begin(session,job)
            return self.execute(job)

    def local(self,actor_id,kind,callback):
        with worker_lock(self.database.engine):
            with self.database.sessions.begin() as session:
                require_operator(session,actor_id)
                job=MaintenanceJob(id=uuid4(),requested_by=actor_id,job_type=kind,max_attempts=1,payload={'ops_version':VERSION})
                session.add(job)
                self.begin(session,job)
                audit(session,job,'started')
            return self.execute(job,callback)


def export_artifact(job,config):
    if job.job_type!='export' or job.state!='succeeded' or job.result is None:
        raise ApiError(409,'ARTIFACT_NOT_READY','JSON-експорт ще не готовий.')
    body=read_file(config.folder('exports')/(str(job.id)+'.json'),MAX_JSON_BYTES)
    if digest(body)!=job.result.get('sha256'):
        raise ApiError(503,'ARTIFACT_CORRUPT','Контрольна сума артефакту не збігається.')
    DomainDocument.model_validate_json(body)
    return json.loads(body)
