"""A27–A44: огляди, приватний контент і ручні проблеми."""
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Body, Header, Query, Request, Response

from .dependencies import SessionDep, AccessDep, VersionDep
from .routes import ERROR_RESPONSES
from .. import field_schemas as s
from ..schemas import Page, Paging
from ..models import Inspection, Photo, Issue, IssueEvent
from ..field_services import FieldService

router = APIRouter(prefix="/api/v1/farms/{farm_id}", responses=ERROR_RESPONSES)


def service(request, session, access):
    return FieldService(session, access, settings=request.app.state.settings, storage=request.app.state.photos)


def entity_response(response, row, created=None):
    response.headers["ETag"] = f'"{row.version}"'
    if created is not None:
        response.status_code = 201 if created else 200
    return row


@router.get("/inspections", response_model=Page[s.InspectionRead], operation_id="A27", tags=["Огляди"])
def inspections(request: Request, session: SessionDep, access: AccessDep, params: Annotated[s.InspectionFilter, Query()]):
    return service(request, session, access).page(Inspection, params, request.query_params.keys())


@router.post("/inspections", response_model=s.InspectionRead, status_code=201,
             responses={200: {"model": s.InspectionRead}}, operation_id="A28", tags=["Огляди"])
def create_inspection(payload: s.InspectionCreate, response: Response, request: Request, session: SessionDep, access: AccessDep):
    row, created = service(request, session, access).create_inspection(payload)
    return entity_response(response, row, created)


@router.get("/inspections/{inspection_id}", response_model=s.InspectionRead, operation_id="A29", tags=["Огляди"])
def inspection(inspection_id: UUID, response: Response, request: Request, session: SessionDep, access: AccessDep):
    row = service(request, session, access).get(Inspection, inspection_id)
    return entity_response(response, s.InspectionRead.model_validate(row))


@router.patch("/inspections/{inspection_id}", response_model=s.InspectionRead, operation_id="A30", tags=["Огляди"])
def update_inspection(inspection_id: UUID, payload: s.InspectionPatch, response: Response, request: Request,
                      session: SessionDep, access: AccessDep, version: VersionDep):
    return entity_response(response, service(request, session, access).update_inspection(inspection_id, payload, version))


@router.delete("/inspections/{inspection_id}", status_code=204, operation_id="A31", tags=["Огляди"])
def delete_inspection(inspection_id: UUID, request: Request, session: SessionDep, access: AccessDep, version: VersionDep):
    service(request, session, access).delete(Inspection, inspection_id, version)
    return Response(status_code=204)


@router.get("/inspections/{inspection_id}/photos", response_model=Page[s.PhotoRead], operation_id="A32", tags=["Фото"])
def photos(inspection_id: UUID, request: Request, session: SessionDep, access: AccessDep, params: Annotated[Paging, Query()]):
    return service(request, session, access).page(Photo, params, request.query_params.keys(), parent_id=inspection_id)


@router.post("/inspections/{inspection_id}/photos", response_model=s.PhotoRead, status_code=201,
             responses={200: {"model": s.PhotoRead}}, operation_id="A33", tags=["Фото"])
def create_photo(inspection_id: UUID, payload: s.PhotoCreate, response: Response, request: Request, session: SessionDep, access: AccessDep):
    row, created = service(request, session, access).create_photo(inspection_id, payload)
    return entity_response(response, row, created)


@router.get("/photos/{photo_id}", response_model=s.PhotoRead, operation_id="A34", tags=["Фото"])
def photo(photo_id: UUID, response: Response, request: Request, session: SessionDep, access: AccessDep):
    return entity_response(response, s.PhotoRead.model_validate(service(request, session, access).photo(photo_id)))


@router.put("/photos/{photo_id}/content", response_model=s.PhotoRead, operation_id="A35", tags=["Фото"],
            openapi_extra={"requestBody": {"required": True, "content": {
                "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
                "image/png": {"schema": {"type": "string", "format": "binary"}}}}})
def upload_photo(photo_id: UUID, request: Request, response: Response, session: SessionDep, access: AccessDep,
                 body: Annotated[bytes, Body(media_type="image/jpeg")], content_type: Annotated[str, Header()]):
    return entity_response(response, service(request, session, access).upload(photo_id, body, content_type.split(";", 1)[0].strip().lower()))


@router.get("/photos/{photo_id}/content", response_class=Response, operation_id="A36", tags=["Фото"],
            responses={200: {"content": {"image/jpeg": {}, "image/png": {}}, "description": "Приватні байти фото"}})
def download_photo(photo_id: UUID, request: Request, session: SessionDep, access: AccessDep):
    body, mime, version = service(request, session, access).content(photo_id)
    extension = "jpg" if mime == "image/jpeg" else "png"
    return Response(body, media_type=mime, headers={"ETag": f'"{version}"', "Cache-Control": "private, no-store",
        "Content-Disposition": f'inline; filename="{photo_id}.{extension}"'})


@router.delete("/photos/{photo_id}", status_code=204, operation_id="A37", tags=["Фото"])
def delete_photo(photo_id: UUID, request: Request, session: SessionDep, access: AccessDep, version: VersionDep):
    service(request, session, access).delete(Photo, photo_id, version)
    return Response(status_code=204)


@router.get("/issues", response_model=Page[s.IssueRead], operation_id="A38", tags=["Проблеми"])
def issues(request: Request, session: SessionDep, access: AccessDep, params: Annotated[s.IssueFilter, Query()]):
    return service(request, session, access).page(Issue, params, request.query_params.keys())


@router.post("/issues", response_model=s.IssueRead, status_code=201,
             responses={200: {"model": s.IssueRead}}, operation_id="A39", tags=["Проблеми"])
def create_issue(payload: s.IssueCreate, response: Response, request: Request, session: SessionDep, access: AccessDep):
    row, created = service(request, session, access).create_issue(payload)
    return entity_response(response, row, created)


@router.get("/issues/{issue_id}", response_model=s.IssueRead, operation_id="A40", tags=["Проблеми"])
def issue(issue_id: UUID, response: Response, request: Request, session: SessionDep, access: AccessDep):
    return entity_response(response, s.IssueRead.model_validate(service(request, session, access).get(Issue, issue_id)))


@router.patch("/issues/{issue_id}", response_model=s.IssueRead, operation_id="A41", tags=["Проблеми"])
def update_issue(issue_id: UUID, payload: s.IssuePatch, response: Response, request: Request,
                 session: SessionDep, access: AccessDep, version: VersionDep):
    return entity_response(response, service(request, session, access).update_issue(issue_id, payload, version))


@router.delete("/issues/{issue_id}", status_code=204, operation_id="A42", tags=["Проблеми"])
def delete_issue(issue_id: UUID, request: Request, session: SessionDep, access: AccessDep, version: VersionDep):
    service(request, session, access).delete(Issue, issue_id, version)
    return Response(status_code=204)


@router.get("/issues/{issue_id}/events", response_model=Page[s.EventRead], operation_id="A43", tags=["Проблеми"])
def events(issue_id: UUID, request: Request, session: SessionDep, access: AccessDep, params: Annotated[Paging, Query()]):
    return service(request, session, access).page(IssueEvent, params, request.query_params.keys(), parent_id=issue_id)


@router.post("/issues/{issue_id}/events", response_model=s.EventCreated, status_code=201,
             responses={200: {"model": s.EventCreated}}, operation_id="A44", tags=["Проблеми"])
def comment(issue_id: UUID, payload: s.EventCreate, response: Response, request: Request,
            session: SessionDep, access: AccessDep, version: VersionDep):
    row, created = service(request, session, access).comment(issue_id, payload, version)
    response.status_code = 201 if created else 200
    response.headers["ETag"] = f'"{row.issue_version}"'
    return row
