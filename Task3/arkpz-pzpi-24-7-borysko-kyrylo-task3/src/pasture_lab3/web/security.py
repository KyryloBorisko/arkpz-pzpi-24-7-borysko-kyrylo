"""Непрозорі серверні сесії та CSRF без збереження секретів у БД."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
import time
from urllib.parse import urlsplit

from sqlalchemy import select
from pasture_db.models import User
from pasture_db.services import IdentityService
from ..models import AdminWebSession, UserSecurityState

SESSION_COOKIE = 'pasture_web_session'
LOGIN_COOKIE = 'pasture_login_csrf'
SESSION_SECONDS = 8 * 3600


class WebError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


class LoginRequired(Exception):
    pass


def digest(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def signed(settings, purpose, raw):
    return hmac.new(settings.secret_key.encode(), (purpose + ':' + raw).encode(), hashlib.sha256).hexdigest()


def equal(left, right):
    return hmac.compare_digest(left.encode('utf-8'), right.encode('utf-8'))


def login_challenge(settings):
    raw = f'{int(time.time())}.{secrets.token_urlsafe(32)}'
    return raw + '.' + signed(settings, 'web-login', raw)


def csrf(request, supplied, *, session_token=None):
    if not isinstance(supplied, str) or len(supplied) > 256:
        raise WebError(403, 'Захисний код форми недійсний. Оновіть сторінку.')
    origin = request.headers.get('origin')
    if origin:
        try:
            parsed = urlsplit(origin)
        except ValueError:
            raise WebError(403, 'Запит з іншого сайту заборонено.') from None
        if (parsed.scheme, parsed.netloc) != (request.url.scheme, request.url.netloc):
            raise WebError(403, 'Запит з іншого сайту заборонено.')
    settings = request.app.state.settings
    if session_token:
        valid = equal(supplied, signed(settings, 'web-csrf', session_token))
    else:
        cookie = request.cookies.get(LOGIN_COOKIE, '')
        valid = False
        try:
            at, nonce, signature = cookie.split('.')
            valid = (0 <= time.time() - int(at) <= 900 and len(nonce) >= 32
                     and equal(signature, signed(settings, 'web-login', at + '.' + nonce))
                     and equal(supplied, cookie))
        except (ValueError, TypeError):
            pass
    if not valid:
        raise WebError(403, 'Захисний код форми недійсний. Оновіть сторінку.')


def authenticate(session, request):
    raw = request.cookies.get(SESSION_COOKIE, '')
    if not 40 <= len(raw) <= 128:
        raise LoginRequired()
    row = session.scalar(select(AdminWebSession).where(AdminWebSession.token_digest == digest(raw)).execution_options(populate_existing=True))
    now = datetime.now(timezone.utc)
    if row is None or row.revoked_at is not None or row.expires_at <= now:
        raise LoginRequired()
    user = session.get(User, row.user_id, populate_existing=True)
    state = session.get(UserSecurityState, row.user_id, populate_existing=True)
    if user is None or not user.is_active or row.security_version != (state.security_version if state else 0):
        raise LoginRequired()
    return user, row, raw


def create_session(session, request, email, password):
    # Той самий lock, що у відкликанні токенів/адміністративній зміні користувача.
    # Перевірка Argon2id залишається в IdentityService Task2; JWT не віддається браузеру.
    session.scalar(select(User).where(User.email == email.strip().lower()).with_for_update())
    identity = IdentityService(session, request.app.state.settings)
    user = identity.user(identity.login(email, password)['access_token'])
    state = session.get(UserSecurityState, user.id)
    now = datetime.now(timezone.utc)
    old = request.cookies.get(SESSION_COOKIE, '')
    if old:
        previous = session.scalar(select(AdminWebSession).where(AdminWebSession.token_digest == digest(old)))
        if previous and previous.revoked_at is None:
            previous.revoked_at = now
    raw = secrets.token_urlsafe(48)
    session.add(AdminWebSession(user_id=user.id, token_digest=digest(raw),
        security_version=state.security_version if state else 0,
        created_at=now, expires_at=now + timedelta(seconds=SESSION_SECONDS)))
    session.flush()
    return raw


def cookie(response, request, name, value, max_age, path='/'):
    response.set_cookie(name, value, max_age=max_age, path=path, httponly=True,
                        secure=request.url.scheme == 'https', samesite='lax')
