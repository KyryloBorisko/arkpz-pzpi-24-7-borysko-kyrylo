"""Конфігурація без вбудованих паролів та побічного підключення до БД."""
import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


class ConfigurationError(ValueError):
    """Безпечне для виведення повідомлення конфігурації."""


def database_url(variable: str = "DATABASE_URL", *, load_env: bool = True) -> URL:
    if load_env:
        load_dotenv(Path.cwd() / ".env", override=False)
    raw = os.environ.get(variable)
    if not raw and variable == "MIGRATION_DATABASE_URL":
        raw = os.environ.get("DATABASE_URL")
    if not raw:
        raise ConfigurationError(f"Задайте {variable} у змінних оточення або локальному .env.")
    try:
        url = make_url(raw)
    except (ArgumentError, ValueError):
        raise ConfigurationError(f"Некоректний формат {variable}; значення приховано.") from None
    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+psycopg")
    if url.drivername != "postgresql+psycopg" or not url.database:
        raise ConfigurationError("Потрібен URL PostgreSQL з драйвером psycopg 3 та назвою БД.")
    return url
