"""HTML-маршрути не додають операцій до REST/OpenAPI."""
from pathlib import Path
from datetime import datetime, timezone
from typing import Annotated
from fastapi import APIRouter, Request, Form
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.exc import SQLAlchemyError
from pasture_db.api_errors import ApiError
from . import security as auth
from .dashboard import context, STATE_LABELS, PRIORITY_LABELS

ROOT = Path(__file__).parent
templates = Jinja2Templates(directory=str(ROOT / 'templates'))
from .formatting import install as install_formatting
install_formatting(templates.env)
templates.env.globals.update(state_labels=STATE_LABELS, priority_labels=PRIORITY_LABELS)
templates.env.filters['metric_text'] = lambda text: str(text).replace('water_level_pct','Рівень води').replace('soil_moisture_pct','Вологість ґрунту').replace('air_temperature_c','Температура повітря').replace('as_of','зафіксований час аналізу')
templates.env.filters['utc'] = lambda v: v.astimezone(timezone.utc).strftime('%d.%m.%Y %H:%M UTC') if v else '—'
router = APIRouter(include_in_schema=False)


def render(request, name, status=200, **values):
    return templates.TemplateResponse(request=request, name=name, context=values, status_code=status)


def login_page(request, status=200, error=None):
    challenge = auth.login_challenge(request.app.state.settings)
    response = render(request, 'login.html', status, csrf=challenge, error=error)
    auth.cookie(response, request, auth.LOGIN_COOKIE, challenge, 900, '/login')
    return response


@router.get('/login')
def login_get(request: Request):
    return login_page(request)


@router.post('/login')
def login_post(request: Request, email: Annotated[str, Form()] = '',
               password: Annotated[str, Form()] = '', csrf_token: Annotated[str, Form()] = ''):
    auth.csrf(request, csrf_token)
    if not email or not password or len(email) > 254 or not 1 <= len(password) <= 1024:
        return login_page(request, 401, 'Неправильна електронна пошта або пароль.')
    try:
        with request.app.state.database.sessions.begin() as session:
            raw = auth.create_session(session, request, email, password)
    except ApiError:
        return login_page(request, 401, 'Неправильна електронна пошта або пароль.')
    response = RedirectResponse('/', status_code=303)
    auth.cookie(response, request, auth.SESSION_COOKIE, raw, auth.SESSION_SECONDS)
    response.delete_cookie(auth.LOGIN_COOKIE, path='/login')
    return response


@router.post('/logout')
def logout(request: Request, csrf_token: Annotated[str, Form()] = ''):
    with request.app.state.database.sessions.begin() as session:
        _, row, raw = auth.authenticate(session, request)
        auth.csrf(request, csrf_token, session_token=raw)
        row.revoked_at = datetime.now(timezone.utc)
    response = RedirectResponse('/login', status_code=303)
    response.delete_cookie(auth.SESSION_COOKIE, path='/')
    return response


@router.get('/')
def overview(request: Request, farm_id: str | None = None):
    with request.app.state.database.sessions.begin() as session:
        user, _, raw = auth.authenticate(session, request)
        values = context(session, request, user, farm_id)
        return render(request, 'overview.html', csrf=auth.signed(request.app.state.settings, 'web-csrf', raw), **values)


def install(app):
    app.include_router(router)
    from .admin import router as admin_web_router
    app.include_router(admin_web_router)
    from .farm import router as farm_router
    app.include_router(farm_router)
    app.mount('/web-static', StaticFiles(directory=str(ROOT / 'static')), name='web-static')

    @app.exception_handler(auth.WebError)
    async def web_error(request, error):
        return render(request, 'error.html', error.status, message=error.message)

    @app.exception_handler(auth.LoginRequired)
    async def login_required(request, error):
        response = RedirectResponse('/login', status_code=303)
        response.delete_cookie(auth.SESSION_COOKIE, path='/')
        return response

    @app.middleware('http')
    async def web_boundary(request, call_next):
        path = request.url.path.rstrip('/') or '/'
        is_web = path in {'/', '/login', '/logout'} or path == '/admin' or path.startswith('/admin/') or path.startswith('/web-static/') or path in {'/map','/stations','/inspections'} or path.startswith('/stations/') or path.startswith('/farm-actions/')
        if not is_web:
            return await call_next(request)
        local = (request.app.state.settings.allow_insecure_http
                 and request.url.hostname in {'localhost', '127.0.0.1', '::1'}
                 and request.client is not None and request.client.host in {'127.0.0.1', '::1'})
        if request.url.scheme != 'https' and not local:
            response = render(request, 'error.html', 403, message='Для входу та роботи потрібне захищене з’єднання HTTPS.')
        else:
            try:
                response = await call_next(request)
            except ApiError as error:
                response = render(request, 'error.html', error.status, message='Господарство недоступне.' if error.status == 404 else 'Операцію не вдалося виконати.')
            except SQLAlchemyError:
                response = render(request, 'error.html', 503, message='Дані тимчасово недоступні. Спробуйте пізніше.')
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin' if path == '/map' else 'same-origin'
        if path == '/map' or path.startswith('/stations'):
            response.headers['Content-Security-Policy'] = "default-src 'none'; script-src 'self' https://cdn.jsdelivr.net; style-src 'self' https://cdn.jsdelivr.net; img-src 'self' data: https://tile.openstreetmap.org; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
        else:
            response.headers['Content-Security-Policy'] = "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
        return response
