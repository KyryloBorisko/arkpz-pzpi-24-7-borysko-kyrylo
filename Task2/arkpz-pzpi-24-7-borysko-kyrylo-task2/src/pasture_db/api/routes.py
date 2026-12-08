"""27 операцій A01–A26, A47. Фабрика усуває дублювання трьох реєстрів."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.security import OAuth2PasswordRequestForm

from .dependencies import SessionDep, UserDep, AccessDep, AdminDep, DeviceDep, VersionDep
from .. import schemas as s
from ..services import IdentityService, CatalogService, QueryService, TelemetryService

ERROR_RESPONSES = {code: {"model": s.ErrorRead, "description": title} for code, title in {
    400: "Некоректний курсор/транспорт", 401: "Потрібна автентифікація", 403: "Недостатні права",
    404: "Об'єкт не знайдено", 409: "Конфлікт даних", 410: "Курсор прострочено",
    412: "Застаріла версія", 413: "Завелике тіло", 415: "Непідтримуваний формат",
    422: "Помилка валідації", 428: "Потрібна версія", 500: "Внутрішня помилка", 503: "БД недоступна",
}.items()}
router = APIRouter(prefix="/api/v1", responses=ERROR_RESPONSES)


@router.post("/auth/token", response_model=s.TokenRead, operation_id="A01", tags=["Вхід"])
def login(request: Request, session: SessionDep, form: Annotated[OAuth2PasswordRequestForm, Depends()]):
    return IdentityService(session, request.app.state.settings).login(form.username, form.password)


@router.get("/users/me", response_model=s.UserRead, operation_id="A02", tags=["Вхід"])
def me(user: UserDep):
    return s.UserRead.model_validate(user)


@router.get("/farms", response_model=s.Page[s.FarmListItem], operation_id="A03", tags=["Господарства"])
def farms(request: Request, session: SessionDep, user: UserDep, params: Annotated[s.Paging, Query()]):
    return QueryService(session, request.app.state.settings, user.id).farms(params, request.query_params.keys())


@router.get("/farms/{farm_id}", response_model=s.FarmRead, operation_id="A04", tags=["Господарства"])
def farm_detail(request: Request, access: AccessDep, session: SessionDep):
    return QueryService(session, request.app.state.settings, access.user_id, access).farm()


@router.get("/measurement-types", response_model=s.Items[s.MetricRead], operation_id="A05", tags=["Виміри"])
def measurement_types(request: Request, user: UserDep, session: SessionDep):
    return QueryService(session, request.app.state.settings, user.id).metrics()


def registry_routes(kind, create_schema, patch_schema, read_schema, query_schema, first_id):
    # Типи payload/params визначаються під час реєстрації; OpenAPI має конкретні DTO.
    path = "/farms/{farm_id}/" + kind

    def listing(request: Request, session: SessionDep, access: AccessDep, params: Annotated[query_schema, Query()]):
        return QueryService(session, request.app.state.settings, access.user_id, access).resources(kind, params, request.query_params.keys())

    def creating(payload: create_schema, response: Response, session: SessionDep, access: AdminDep):
        row, created = CatalogService(session, access).create(kind, payload)
        response.status_code = 201 if created else 200
        response.headers["ETag"] = f'"{row.version}"'
        return row

    def detail(record_id: UUID, response: Response, session: SessionDep, access: AccessDep):
        row = CatalogService(session, access).get(kind, record_id)
        response.headers["ETag"] = f'"{row.version}"'
        return row

    def updating(record_id: UUID, payload: patch_schema, response: Response, session: SessionDep,
                 access: AdminDep, version: VersionDep):
        row = CatalogService(session, access).update(kind, record_id, payload, version)
        response.headers["ETag"] = f'"{row.version}"'
        return row

    def deleting(record_id: UUID, session: SessionDep, access: AdminDep, version: VersionDep):
        CatalogService(session, access).archive(kind, record_id, version)
        return Response(status_code=204)

    options = {"tags": ["Реєстр: " + kind]}
    router.add_api_route(path, listing, methods=["GET"], response_model=s.Page[read_schema], operation_id=f"A{first_id:02}", **options)
    router.add_api_route(path, creating, methods=["POST"], response_model=read_schema, status_code=201,
                         responses={200: {"model": read_schema}}, operation_id=f"A{first_id+1:02}", **options)
    router.add_api_route(path+"/{record_id}", detail, methods=["GET"], response_model=read_schema, operation_id=f"A{first_id+2:02}", **options)
    router.add_api_route(path+"/{record_id}", updating, methods=["PATCH"], response_model=read_schema, operation_id=f"A{first_id+3:02}", **options)
    router.add_api_route(path+"/{record_id}", deleting, methods=["DELETE"], status_code=204, operation_id=f"A{first_id+4:02}", **options)


registry_routes("pastures", s.PastureCreate, s.PasturePatch, s.PastureRead, s.Paging, 6)
registry_routes("water-points", s.WaterPointCreate, s.WaterPointPatch, s.WaterPointRead, s.PastureFilter, 11)
registry_routes("stations", s.StationCreate, s.StationPatch, s.StationRead, s.PastureFilter, 16)


@router.get("/farms/{farm_id}/stations/{station_id}/deployments", response_model=s.Page[s.DeploymentRead], operation_id="A21", tags=["Розміщення"])
def deployments(station_id: UUID, request: Request, session: SessionDep, access: AccessDep, params: Annotated[s.Paging, Query()]):
    return QueryService(session, request.app.state.settings, access.user_id, access).deployments(station_id, params, request.query_params.keys())


@router.post("/farms/{farm_id}/stations/{station_id}/deployments", response_model=s.DeploymentCreated, status_code=201,
             responses={200: {"model": s.DeploymentCreated}}, operation_id="A22", tags=["Розміщення"])
def create_deployment(station_id: UUID, payload: s.DeploymentCreate, response: Response, session: SessionDep, access: AdminDep):
    row, created = CatalogService(session, access).create_deployment(station_id, payload)
    response.status_code = 201 if created else 200
    response.headers["ETag"] = f'"{row.version}"'
    return row


@router.patch("/farms/{farm_id}/station-deployments/{deployment_id}", response_model=s.DeploymentRead, operation_id="A47", tags=["Розміщення"])
def close_deployment(deployment_id: UUID, payload: s.DeploymentClose, response: Response,
                     session: SessionDep, access: AdminDep, version: VersionDep):
    row = CatalogService(session, access).close_deployment(deployment_id, payload, version)
    response.headers["ETag"] = f'"{row.version}"'
    return row


@router.post("/iot/measurements:batch", response_model=s.BatchResult, operation_id="A23", tags=["IoT"])
def direct_measurements(payload: s.DirectBatch, session: SessionDep, device: DeviceDep):
    return TelemetryService(session).accept(payload, device=device)


@router.post("/farms/{farm_id}/measurements:batch", response_model=s.BatchResult, operation_id="A24", tags=["Виміри"])
def relay_measurements(payload: s.RelayBatch, session: SessionDep, access: AccessDep):
    return TelemetryService(session).accept(payload, access=access)


@router.get("/farms/{farm_id}/measurements", response_model=s.MeasurementPage, operation_id="A25", tags=["Виміри"])
def measurements(request: Request, session: SessionDep, access: AccessDep, params: Annotated[s.MeasurementQuery, Query()]):
    return QueryService(session, request.app.state.settings, access.user_id, access).measurements(params, request.query_params.keys())


@router.get("/farms/{farm_id}/stations/{station_id}/latest-measurements", response_model=s.Items[s.MeasurementRead], operation_id="A26", tags=["Виміри"])
def latest_measurements(station_id: UUID, request: Request, session: SessionDep, access: AccessDep):
    return QueryService(session, request.app.state.settings, access.user_id, access).latest(station_id)
