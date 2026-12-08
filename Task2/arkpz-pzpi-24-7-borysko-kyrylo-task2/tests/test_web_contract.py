"""OpenAPI, транспорт і DTO без підміни інтеграційної БД SQLite."""
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4
import secrets
import base64

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from pasture_db.app import create_app
from pasture_db.api_errors import ApiError
from pasture_db.web_config import WebSettings
from pasture_db.config import ConfigurationError
from pasture_db.schemas import MeasurementInput, PastureCreate
from pasture_db.security import issue_user_token, decode_user_token, CursorCodec


def settings():
    return WebSettings(secrets.token_urlsafe(48))


def test_openapi_exact_stage_one_operations_and_security():
    app = create_app(settings(), SimpleNamespace())
    with TestClient(app, base_url="https://testserver") as client:
        assert client.get("/docs").status_code == 200
        response = client.get("/openapi.json")
    assert response.status_code == 200
    document = response.json()
    operations = [value for item in document["paths"].values() for value in item.values() if isinstance(value, dict) and "operationId" in value]
    assert {f"A{i:02}" for i in range(1, 27)} | {"A47"} <= {o["operationId"] for o in operations}
    assert {o["operationId"] for o in operations} == {f"A{i:02}" for i in range(1, 48)}
    assert len(operations) == 47
    for operation in operations:
        if operation["operationId"] == "A01":
            assert not operation.get("security")
        else:
            assert operation["security"]
    assert document["components"]["securitySchemes"]["StationBearer"]["scheme"] == "bearer"
    assert "password" in document["components"]["securitySchemes"]["UserBearer"]["flows"]


def test_https_required_and_forwarded_header_is_not_trusted():
    with TestClient(create_app(settings(), SimpleNamespace()), base_url="http://testserver") as client:
        response = client.get("/api/v1/users/me", headers={"X-Forwarded-Proto": "https"})
    assert response.status_code == 400 and response.json()["error"]["code"] == "HTTPS_REQUIRED"
    assert response.json()["request_id"] == response.headers["x-request-id"]


def test_short_key_is_not_accepted():
    with pytest.raises(ConfigurationError):
        WebSettings("")


def test_jwt_purpose_audience_expiry_and_cursor_separation():
    config, user_id = settings(), uuid4()
    token = issue_user_token(config, user_id)
    assert decode_user_token(config, token) == user_id
    payload = jwt.decode(token, config.secret_key, algorithms=["HS256"], audience=config.audience)
    for patch in [{"purpose": "device"}, {"aud": "other"}, {"exp": 1}]:
        altered = jwt.encode({**payload, **patch}, config.secret_key, algorithm="HS256")
        with pytest.raises(ApiError) as caught:
            decode_user_token(config, altered)
        assert caught.value.status == 401
    cursor = CursorCodec(config).encode({"kind": "farms", "user": str(user_id)}, [str(uuid4())])
    with pytest.raises(ApiError):
        decode_user_token(config, cursor)


@pytest.mark.parametrize("area", [12, 12.5, "NaN", "1.001", "1.000", "Infinity"])
def test_decimal_input_is_a_precise_string(area):
    with pytest.raises(ValidationError):
        PastureCreate(id=uuid4(), code="P", name="Поле", area_m2=area)


def test_body_size_and_content_type_boundaries_without_database():
    with TestClient(create_app(settings(), SimpleNamespace()), base_url="https://testserver") as client:
        response = client.post("/api/v1/auth/token", json={"username": "example.invalid", "password": "hidden"})
        assert response.status_code == 415
        response = client.post("/api/v1/auth/token", content=b"a="+b"x"*1048576,
            headers={"Content-Type": "application/x-www-form-urlencoded"})
        assert response.status_code == 413


def test_request_dto_json_roundtrip_preserves_counter_and_signature():
    body = dict(id=str(uuid4()), deployment_id=str(uuid4()), boot_id=str(uuid4()), sample_seq="17",
        metric_code="water_level_pct", value="52.300", measured_at="2026-12-01T08:00:00Z",
        quality="valid", time_quality="synced", signature=base64.b64encode(secrets.token_bytes(64)).decode("ascii"))
    dto = MeasurementInput.model_validate(body)
    assert dto.model_dump()["sample_seq"] == 17
    assert dto.model_dump(mode="json")["sample_seq"] == "17"
    assert MeasurementInput.model_validate_json(dto.model_dump_json()).model_dump() == dto.model_dump()
