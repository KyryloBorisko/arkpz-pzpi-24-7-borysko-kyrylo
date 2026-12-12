"""B38–B44: HTTP лише ставить дозволені завдання; restore/install виключно локальні."""
from uuid import UUID
from fastapi import APIRouter, Request, Response
from sqlalchemy import select
from pasture_db.api.dependencies import SessionDep
from pasture_db.api.routes import ERROR_RESPONSES
from pasture_db.api_errors import ApiError
from pasture_db.schemas import ErrorRead
from ..admin.access import OperatorDep, FarmAdminDep
from ..models import MaintenanceJob
from .jobs import enqueue, job_read, export_artifact, VERSION
from .schemas import OpsRequest, ImportRequest, JobRead, DomainExportRead, CertificateStatus
from .tls import current_metadata

router=APIRouter(prefix='/api/v1',tags=['Експлуатаційні функції'],responses={**ERROR_RESPONSES,
    429:{'model':ErrorRead,'description':'Черга заповнена'}})


def configured(request):
    config=request.app.state.ops_config
    if config is None:
        raise ApiError(503,'OPERATIONS_NOT_CONFIGURED','Задайте приватний OPS_ROOT поза Git.')
    return config


def get_job(session,uid,farm_id=None,global_scope=False):
    statement=select(MaintenanceJob).where(MaintenanceJob.id==uid)
    if not global_scope:
        statement=statement.where(MaintenanceJob.farm_id==farm_id)
    job=session.scalar(statement)
    if job is None or job.payload.get('ops_version')!=VERSION:
        raise ApiError(404,'NOT_FOUND','Завдання не знайдено.')
    return job


@router.post('/admin/operations/backups',response_model=JobRead,status_code=202,operation_id='B38',responses={200:{'model':JobRead}})
def backup(payload:OpsRequest,request:Request,response:Response,session:SessionDep,actor:OperatorDep):
    configured(request)
    result,created=enqueue(session,actor,'backup',payload.request_id)
    response.status_code=202 if created else 200
    return result


@router.post('/farms/{farm_id}/operations/exports',response_model=JobRead,status_code=202,operation_id='B39',responses={200:{'model':JobRead}})
def export(farm_id:UUID,payload:OpsRequest,request:Request,response:Response,session:SessionDep,actor:FarmAdminDep):
    configured(request)
    result,created=enqueue(session,actor,'export',payload.request_id,farm_id=farm_id)
    response.status_code=202 if created else 200
    return result


@router.post('/farms/{farm_id}/operations/imports',response_model=JobRead,status_code=202,operation_id='B40',responses={200:{'model':JobRead}})
def importing(farm_id:UUID,payload:ImportRequest,request:Request,response:Response,session:SessionDep,actor:FarmAdminDep):
    configured(request)
    result,created=enqueue(session,actor,'import',payload.request_id,payload.document,farm_id=farm_id)
    response.status_code=202 if created else 200
    return result


@router.get('/admin/operations/jobs/{job_id}',response_model=JobRead,operation_id='B41')
def global_job(job_id:UUID,session:SessionDep,actor:OperatorDep):
    return job_read(get_job(session,job_id,global_scope=True))


@router.get('/farms/{farm_id}/operations/jobs/{job_id}',response_model=JobRead,operation_id='B42')
def farm_job(farm_id:UUID,job_id:UUID,session:SessionDep,actor:FarmAdminDep):
    return job_read(get_job(session,job_id,farm_id))


@router.get('/farms/{farm_id}/operations/jobs/{job_id}/export',response_model=DomainExportRead,operation_id='B43')
def download(farm_id:UUID,job_id:UUID,request:Request,session:SessionDep,actor:FarmAdminDep):
    return export_artifact(get_job(session,job_id,farm_id),configured(request))


@router.get('/admin/operations/tls',response_model=CertificateStatus,operation_id='B44')
def certificate(request:Request,actor:OperatorDep):
    return current_metadata(configured(request))
