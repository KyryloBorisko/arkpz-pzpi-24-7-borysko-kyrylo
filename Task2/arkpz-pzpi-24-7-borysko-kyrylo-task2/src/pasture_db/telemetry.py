"""Канонічний підписаний запис telemetry-v1, без HTTP та аналізу ризиків."""
import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def aware_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Час повинен мати часовий пояс.")
    return value.astimezone(timezone.utc)


def canonical_measurement(farm_id: UUID, station_id: UUID, row: dict) -> bytes:
    value = Decimal(str(row["value"]))
    try:
        if not value.is_finite() or value != value.quantize(Decimal("0.001")):
            raise ValueError("Показник повинен мати не більше трьох десяткових знаків.")
    except InvalidOperation:
        raise ValueError("Некоректне значення показника.") from None
    metric = row["metric_code"]
    if metric not in {"water_level_pct", "soil_moisture_pct", "air_temperature_c"}:
        raise ValueError("Невідома величина.")
    if row["quality"] not in {"valid", "suspect"} or row["time_quality"] not in {"synced", "estimated"}:
        raise ValueError("Невідомий код якості.")
    sequence = row["sample_seq"]
    if isinstance(sequence, bool) or not isinstance(sequence, int) or not 0 <= sequence <= 9223372036854775807:
        raise ValueError("sample_seq має бути невід'ємним bigint.")
    body = {key: str(UUID(str(row[key]))) for key in ("id", "deployment_id", "boot_id")}
    body.update(
        farm_id=str(farm_id), station_id=str(station_id), sample_seq=str(sequence),
        metric_code=metric, value=format(abs(value) if value == 0 else value, ".3f"),
        measured_at=aware_utc(row["measured_at"]).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        quality=row["quality"], time_quality=row["time_quality"],
    )
    # Цей фіксований профіль JCS містить лише ASCII-ключі/рядки: жодних float.
    # Не використовувати цей serializer як універсальну заміну RFC 8785.
    return b"pasture-telemetry-v1\n" + json.dumps(
        body, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")


def verify_measurement(public_key: bytes, signature: bytes, payload: bytes) -> None:
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, payload)
    except (ValueError, InvalidSignature):
        raise ValueError("INVALID_MEASUREMENT_SIGNATURE: некоректний підпис виміру.") from None
