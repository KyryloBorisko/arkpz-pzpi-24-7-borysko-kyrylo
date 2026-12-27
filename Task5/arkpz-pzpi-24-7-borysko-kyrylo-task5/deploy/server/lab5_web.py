"""Веброзширення ЛБ №5. Запис делеговано наявному процесору форм Task3."""
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID

from fastapi import Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from jinja2 import ChoiceLoader, DictLoader, FileSystemLoader
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData
from starlette.exceptions import HTTPException

from pasture_db.api_errors import ApiError
from pasture_db.field_services import FieldService
from pasture_db.models import Inspection, Issue, IssueEvent, Pasture, Photo, Station, User, WaterPoint
from pasture_db.repositories import RecordNotFound
from pasture_lab3.llm.models import LLMGeneration
from pasture_lab3.planning.models import InspectionPlan
from pasture_lab3.planning.service import PlanningService
from pasture_lab3.web import farm as original, security as auth
from pasture_lab3.web.routes import templates

ROOT = Path(__file__).parent
TABS = {"plans": "Плани", "completed": "Виконані огляди", "issues": "Проблеми"}
FIELD_ACTIONS = {"inspection-create": "completed", "issue-create": "issues", "issue-update": "issues"}
PAGE_SIZE = 24
TRANSITIONS = {"open": ("in_progress", "resolved"), "in_progress": ("open", "resolved"), "resolved": ("open",)}


def overlay():
    # Зберігаємо наявне представлення планів, прибираючи лише старі польові секції.
    native, _, _ = templates.env.loader.get_source(templates.env, "farm.html")
    legacy = '<section class="panel form-panel"><h2>Виконані польові огляди</h2>'
    header = "{{ farm.name }}</p></div></header>"
    if native.count(legacy) != 1 or native.count(header) != 1:
        raise RuntimeError("Шаблон оглядів Task3 змінився. Перевірте сумісність розширення.")
    source = native.split(legacy, 1)[0] + "{% endif %}{% endblock %}"
    source = source.replace(header, header + "{% include 'lab5_tabs.html' %}", 1)
    source = source.replace("{% block assets %}", '{% block assets %}<link rel="stylesheet" href="/inspections?asset=styles">', 1)
    loader = ChoiceLoader([DictLoader({"lab5_plans.html": source}),
                           FileSystemLoader(ROOT / "templates"), templates.env.loader])
    return Jinja2Templates(env=templates.env.overlay(loader=loader))


def location(fid, tab, **filters):
    return "/inspections?" + urlencode({"farm_id": str(fid), "tab": tab} |
                                       {key: value for key, value in filters.items() if value})


def lookups(session, fid):
    names = {}
    active = {}
    for tag, model in (("pasture", Pasture), ("water", WaterPoint), ("station", Station)):
        rows = session.scalars(select(model).where(model.farm_id == fid).order_by(model.name, model.id)).all()
        names.update({row.id: row.name for row in rows})
        active[tag] = [row for row in rows if row.archived_at is None]
    return names, active


def plan_data(session, request, access):
    fid = access.farm_id
    plans = session.scalars(select(InspectionPlan).where(InspectionPlan.farm_id == fid)
                           .order_by(InspectionPlan.created_at.desc(), InspectionPlan.id.desc()).limit(50)).all()
    selected = request.query_params.get("plan")
    plan_id = UUID(selected) if selected else plans[0].id if plans else None
    service = PlanningService(session, access)
    plan = service.read(plan_id) if plan_id else None
    llm = session.scalar(select(LLMGeneration).where(LLMGeneration.farm_id == fid,
                         LLMGeneration.plan_id == plan_id, LLMGeneration.language == "uk")
                         .order_by(LLMGeneration.created_at.desc()).limit(1)) if plan else None
    llm_settings = request.app.state.llm_settings
    return dict(plans=plans, plan=plan, llm=llm, planning_version=service.settings().version,
                external_llm_enabled=llm_settings.allow_external and llm_settings.provider == "openai-compatible")


def split_target(value, *, stations=False):
    parts = value.split(":")
    tag = parts[0]
    if tag == "water" and len(parts) == 3:
        return tag, UUID(parts[1]), UUID(parts[2])
    if len(parts) == 2 and (tag == "pasture" or (stations and tag == "station")):
        return tag, UUID(parts[1]), None
    raise ValueError("target")


def completed(session, request, fid, page):
    outcome = request.query_params.get("result", "")
    target = request.query_params.get("target", "")
    query = select(Inspection, User.display_name).outerjoin(User, User.id == Inspection.author_id).where(
        Inspection.farm_id == fid, Inspection.deleted_at.is_(None))
    if outcome:
        if outcome not in original.CHOICES["result"]:
            raise ValueError("result")
        query = query.where(Inspection.result == outcome)
    if target:
        kind, identifier, parent = split_target(target)
        if kind == "water":
            query = query.where(Inspection.water_point_id == identifier, Inspection.pasture_id == parent)
        else:
            query = query.where(Inspection.pasture_id == identifier)
    fetched = session.execute(query.order_by(Inspection.occurred_at.desc(), Inspection.id.desc())
                              .limit(PAGE_SIZE + 1).offset((page - 1) * PAGE_SIZE)).all()
    rows = fetched[:PAGE_SIZE]
    photos = {}
    if rows:
        statement = select(Photo.id, Photo.inspection_id).where(
            Photo.farm_id == fid, Photo.inspection_id.in_([row.id for row, _ in rows]),
            Photo.deleted_at.is_(None), Photo.upload_state == "ready").order_by(Photo.created_at, Photo.id)
        for photo, inspection in session.execute(statement):
            photos.setdefault(inspection, []).append(location(fid, "completed", photo=photo))
    return dict(completed_rows=rows, photos=photos, more=len(fetched) > PAGE_SIZE,
                filters=dict(result=outcome, target=target))


def issues(session, fid, page):
    fetched = session.scalars(select(Issue).where(Issue.farm_id == fid, Issue.archived_at.is_(None))
                              .order_by(Issue.opened_at.desc(), Issue.id.desc())
                              .limit(PAGE_SIZE + 1).offset((page - 1) * PAGE_SIZE)).all()
    rows = fetched[:PAGE_SIZE]
    history = {}
    if rows:
        entries = session.scalars(select(IssueEvent).where(IssueEvent.farm_id == fid,
                                  IssueEvent.issue_id.in_([row.id for row in rows]))
                                  .order_by(IssueEvent.created_at, IssueEvent.id)).all()
        for event in entries:
            history.setdefault(event.issue_id, []).append(event)
    return dict(issues=rows, history=history, more=len(fetched) > PAGE_SIZE, filters={}, transitions=TRANSITIONS)


def install(app):
    views = overlay()
    first_new_route = len(app.router.routes)

    @app.get("/inspections", include_in_schema=False)
    def inspections(request: Request):
        try:
            tab = request.query_params.get("tab", "plans")
            if tab not in TABS:
                raise ValueError("tab")
            if request.query_params.get("asset") == "styles":
                return FileResponse(ROOT / "inspections.css", media_type="text/css")
            with request.app.state.database.sessions.begin() as session:
                access, context = original.navigation(session, request)
                fid = access.farm_id
                if request.query_params.get("photo"):
                    photo = UUID(request.query_params["photo"])
                    service = FieldService(session, access, settings=request.app.state.settings, storage=request.app.state.photos)
                    body, mime, _ = service.content(photo)
                    return Response(body, media_type=mime, headers={"Cache-Control": "private, no-store",
                                    "Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"})
                links = {key: location(fid, key) for key in TABS}
                context.update(section="inspections", tab=tab, tabs=TABS, links=links)
                names, active = lookups(session, fid)
                context.update(names=names, pastures=active["pasture"], water=active["water"], stations=active["station"],
                               choices=original.CHOICES)
                if tab == "plans":
                    context.update(plan_data(session, request, access))
                    return views.TemplateResponse(request=request, name="lab5_plans.html", context=context)
                number = int(request.query_params.get("page", "1"))
                if not 1 <= number <= 1000:
                    raise ValueError("page")
                data = completed(session, request, fid, number) if tab == "completed" else issues(session, fid, number)
                context.update(data, form=request.query_params.get("new") == "1",
                               utc_now=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M"),
                               new_url=location(fid, tab, new="1"),
                               previous=location(fid, tab, page=number-1, **data["filters"]) if number > 1 else None,
                               following=location(fid, tab, page=number+1, **data["filters"]) if data["more"] and number < 1000 else None)
                return views.TemplateResponse(request=request, name="lab5_field.html", context=context)
        except (ApiError, RecordNotFound) as error:
            raise auth.WebError(getattr(error, "status", 404), getattr(error, "message", "Запис недоступний.")) from None
        except (ValueError, TypeError):
            raise auth.WebError(400, "Некоректні параметри оглядів.") from None

    @app.post("/farm-actions/{action}", include_in_schema=False)
    async def field_action(request: Request, action: str):
        if action not in FIELD_ACTIONS:
            return await original.farm_action(request, action)
        try:
            form = await request.form(max_fields=64, max_files=0)
            if len(form) > 64 or any(len(form.getlist(k)) != 1 for k in form):
                raise ValueError("form")
            values = dict(form)
            if action.endswith("-create") and "target" in values:
                inspection = action == "inspection-create"
                tag, identifier, parent = split_target(values.pop("target"), stations=not inspection)
                for key in ("pasture_id", "water_point_id", "station_id"):
                    values.pop(key, None)
                values[{"pasture": "pasture_id", "water": "water_point_id", "station": "station_id"}[tag]] = str(identifier)
                if inspection and tag == "water":
                    values["pasture_id"] = str(parent)
                time = "occurred_at" if inspection else "opened_at"
                raw = values[time]
                values[time] = datetime.strptime(raw, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc).isoformat()
        except (ValueError, TypeError, KeyError, HTTPException):
            raise auth.WebError(400, "Перевірте об’єкт, час UTC і поля форми.") from None
        response = await run_in_threadpool(original.process, request, action, FormData(values))
        fid = parse_qs(urlsplit(response.headers["location"]).query)["farm_id"][0]
        return RedirectResponse(location(fid, FIELD_ACTIONS[action]), status_code=303)


    # Маршрутизатор FastAPI може зберігати попередні APIRouter як вкладені вузли.
    app.router.routes[:] = app.router.routes[first_new_route:] + app.router.routes[:first_new_route]
