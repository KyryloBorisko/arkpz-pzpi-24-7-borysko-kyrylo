"""Task3 має окрему явно названу БД; конфігурація Task2 не успадковується."""
from pathlib import Path
import os
from dotenv import dotenv_values
from pasture_db.config import ConfigurationError, database_url


def require_lab3_url(url):
    if url.drivername != "postgresql+psycopg" or url.database not in {"pasture_lab3", "pasture_lab3_test"}:
        raise ConfigurationError("Task3 дозволяє лише PostgreSQL pasture_lab3 або pasture_lab3_test; pasture заборонено.")
    return url


def load_local_env():
    for key, value in dotenv_values(Path(__file__).resolve().parents[2] / '.env', interpolate=False).items():
        if value is not None and not os.environ.get(key):
            os.environ[key] = value


def configured_url(variable="DATABASE_URL"):
    load_local_env()
    return require_lab3_url(database_url(variable, load_env=False))
