"""Argon2id, короткоживучі JWT користувача та окремі токени станцій."""
from functools import lru_cache
import hashlib
import hmac
import re
import secrets
import time
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
import jwt

from .api_errors import ApiError

password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    if not 12 <= len(password) <= 1024:
        raise ValueError("Пароль має містити 12..1024 символи.")
    return password_hasher.hash(password)


@lru_cache(maxsize=1)
def dummy_password_hash():
    return hash_password(secrets.token_urlsafe(32))


def verify_password(encoded_hash: str, password: str) -> bool:
    if not 1 <= len(password) <= 1024:
        return False
    try:
        return password_hasher.verify(encoded_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def issue_user_token(settings, user_id: UUID) -> str:
    now = int(time.time())
    return jwt.encode({
        "sub": str(user_id), "iat": now, "exp": now+settings.token_ttl,
        "iss": settings.issuer, "aud": settings.audience, "purpose": "user_access",
    }, settings.secret_key, algorithm="HS256")


def decode_user_token(settings, token: str) -> UUID:
    try:
        if len(token) > 4096:
            raise ValueError()
        payload = jwt.decode(token, settings.secret_key, algorithms=["HS256"],
            issuer=settings.issuer, audience=settings.audience,
            options={"require": ["sub", "iat", "exp", "iss", "aud", "purpose"]})
        if payload["purpose"] != "user_access":
            raise ValueError()
        return UUID(payload["sub"])
    except jwt.ExpiredSignatureError:
        raise ApiError(401, "TOKEN_EXPIRED", "Термін дії токена завершився.") from None
    except (jwt.InvalidTokenError, ValueError, TypeError, KeyError):
        raise ApiError(401, "INVALID_CREDENTIALS", "Некоректний токен користувача.") from None


def new_station_token() -> str:
    return "iot_" + secrets.token_urlsafe(32)


def station_token_digest(token: str) -> str:
    if not re.fullmatch(r"iot_[A-Za-z0-9_-]{43,100}", token):
        raise ApiError(401, "INVALID_CREDENTIALS", "Некоректні облікові дані станції.")
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class CursorCodec:
    def __init__(self, settings):
        self.settings = settings
        self.key = hmac.new(settings.secret_key.encode(), b"pasture-cursor-v1", hashlib.sha256).digest()

    def encode(self, context, position):
        now = int(time.time())
        return jwt.encode({"iss": self.settings.issuer, "aud": "pasture-cursor", "purpose": "cursor",
            "iat": now, "exp": now+self.settings.cursor_ttl, "context": context, "position": position},
            self.key, algorithm="HS256")

    def decode(self, token, base_context):
        try:
            if len(token) > 8192:
                raise ValueError()
            payload = jwt.decode(token, self.key, algorithms=["HS256"], issuer=self.settings.issuer,
                audience="pasture-cursor", options={"require": ["exp", "iat", "purpose", "context", "position"]})
            context = payload["context"]
            if payload["purpose"] != "cursor" or not isinstance(context, dict):
                raise ValueError()
            if any(context.get(k) != v for k, v in base_context.items()):
                raise ValueError()
            if not isinstance(payload["position"], list):
                raise ValueError()
            return context, payload["position"]
        except jwt.ExpiredSignatureError:
            raise ApiError(410, "CURSOR_EXPIRED", "Курсор прострочено; почніть із останньої завершеної позиції.") from None
        except (jwt.InvalidTokenError, ValueError, TypeError, KeyError):
            raise ApiError(400, "INVALID_CURSOR", "Некоректний курсор або його контекст.") from None
