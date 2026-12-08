"""Негативні випадки без PostgreSQL: конфігурація, підписи, діагностика."""
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy.exc import DBAPIError

from pasture_db.config import database_url, ConfigurationError
from pasture_db.extensions import ensure_btree_gist, ExtensionSetupError, extension_error
from pasture_db.telemetry import canonical_measurement, verify_measurement, aware_utc


def test_configuration_hides_invalid_secret(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "not-a-url:local-secret-placeholder")
    with pytest.raises(ConfigurationError) as error:
        database_url(load_env=False)
    assert "placeholder" not in str(error.value)


@pytest.mark.parametrize("raw", ["sqlite:///memory", "postgresql+psycopg://localhost", "mysql://localhost/example"])
def test_only_postgresql_with_database(monkeypatch, raw):
    monkeypatch.setenv("DATABASE_URL", raw)
    with pytest.raises(ConfigurationError):
        database_url(load_env=False)


def test_normalizes_driver_and_migration_fallback(monkeypatch):
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/pasture")
    assert database_url("MIGRATION_DATABASE_URL", load_env=False).drivername == "postgresql+psycopg"


def sample():
    return dict(id=uuid4(), deployment_id=uuid4(), boot_id=uuid4(), sample_seq=1,
                metric_code="water_level_pct", value=Decimal("12.3"),
                measured_at=datetime(2026, 12, 1, 8, tzinfo=timezone.utc), quality="valid", time_quality="synced")


def test_signature_binds_identity_value_and_deployment():
    farm, station = uuid4(), uuid4()
    row = sample()
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes_raw()
    payload = canonical_measurement(farm, station, row)
    signature = private.sign(payload)
    verify_measurement(public, signature, payload)
    for field, value in [("id", uuid4()), ("deployment_id", uuid4()), ("value", Decimal("12.301"))]:
        altered = canonical_measurement(farm, station, {**row, field: value})
        with pytest.raises(ValueError, match="INVALID_MEASUREMENT_SIGNATURE"):
            verify_measurement(public, signature, altered)
    equivalent = {**row, "measured_at": row["measured_at"].astimezone(timezone(timedelta(hours=2))), "value": Decimal("12.300")}
    assert canonical_measurement(farm, station, equivalent) == payload


@pytest.mark.parametrize("value", ["NaN", "Infinity", "1.0001"])
def test_bad_decimal_does_not_get_rounded(value):
    with pytest.raises(ValueError):
        canonical_measurement(uuid4(), uuid4(), {**sample(), "value": Decimal(value)})


def test_naive_time_is_rejected():
    with pytest.raises(ValueError):
        aware_utc(datetime(2026, 12, 1))


@pytest.mark.parametrize("state,code", [("42501", "EXTENSION_PERMISSION_DENIED"), ("58P01", "EXTENSION_UNAVAILABLE"), ("0A000", "EXTENSION_UNAVAILABLE"), (None, "EXTENSION_SETUP_FAILED")])
def test_extension_diagnostic_codes(state, code):
    assert code in extension_error(state)


def test_real_permission_error_path_is_translated():
    conn = MagicMock()
    conn.dialect.name = "postgresql"
    conn.execute.side_effect = [
        SimpleNamespace(scalar_one_or_none=lambda: None),
        SimpleNamespace(scalar_one=lambda: True),
        DBAPIError("CREATE EXTENSION", {}, SimpleNamespace(sqlstate="42501")),
    ]
    with pytest.raises(ExtensionSetupError, match="EXTENSION_PERMISSION_DENIED"):
        ensure_btree_gist(conn)


@pytest.mark.parametrize("schema,exists,code", [("other", True, "EXTENSION_SCHEMA_MISMATCH"), (None, False, "EXTENSION_UNAVAILABLE")])
def test_extension_missing_or_wrong_schema(schema, exists, code):
    conn = MagicMock()
    conn.dialect.name = "postgresql"
    conn.execute.side_effect = [SimpleNamespace(scalar_one_or_none=lambda: schema), SimpleNamespace(scalar_one=lambda: exists)]
    with pytest.raises(ExtensionSetupError, match=code):
        ensure_btree_gist(conn)
