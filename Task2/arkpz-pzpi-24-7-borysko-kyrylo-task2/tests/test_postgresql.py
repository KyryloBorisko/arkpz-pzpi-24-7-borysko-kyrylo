"""Справжні FK/CHECK/GiST/транзакції: без SQLite та без імітації SQL."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import secrets
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import IntegrityError

from conftest import migrate
from pasture_db.models import (
    Base, Farm, User, FarmMembership, Pasture, WaterPoint, Station, StationDeployment,
    MeasurementType, Measurement, Inspection, Photo, Issue, IssueEvent, SyncOperation, FarmChange,
)
from pasture_db.repositories import (
    FarmRepository, UserRepository, Repository, DeploymentRepository, MeasurementRepository,
    ConflictError, RecordNotFound,
)
from pasture_db.telemetry import canonical_measurement
from pasture_db.base import comparison_metadata
from pasture_db.database import Database

pytestmark = pytest.mark.postgres


@pytest.fixture
def graph(session):
    private = Ed25519PrivateKey.generate()
    start = datetime.now(timezone.utc) - timedelta(days=2)
    with session.begin():
        farm = FarmRepository(session).create(name="Навчальне господарство")
        user = UserRepository(session).create(email="admin@example.invalid", display_name="Тестовий адміністратор",
            password_hash="$argon2id$synthetic-test-hash-not-for-login")
        UserRepository(session).add_membership(farm.id, user.id, "admin")
        pasture = Repository(session, Pasture, farm.id, user.id).create(code="P-01", name="Пасовище")
        water = Repository(session, WaterPoint, farm.id, user.id).create(
            pasture_id=pasture.id, code="W-01", name="Поїлка", latitude=Decimal("49.000000"), longitude=Decimal("36.000000"))
        station = Repository(session, Station, farm.id, user.id).create(
            hardware_uid="esp32-test", code="S-01", name="Станція", public_key=private.public_key().public_bytes_raw())
        # Контрольоване тестове provision, не адміністративний HTTP endpoint.
        station.token_digest = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
        station.is_active = True
        deployment = DeploymentRepository(session, farm.id, user.id).create(
            station_id=station.id, pasture_id=pasture.id, water_point_id=water.id, starts_at=start)
    return SimpleNamespace(farm=farm, user=user, pasture=pasture, water=water,
                           station=station, deployment=deployment, private=private, start=start)


def signed(graph, **overrides):
    row = dict(id=uuid4(), deployment_id=graph.deployment.id, boot_id=uuid4(), sample_seq=1,
        metric_code="water_level_pct", value=Decimal("52.300"), measured_at=graph.start+timedelta(hours=1),
        quality="valid", time_quality="synced")
    row.update(overrides)
    row["signature"] = graph.private.sign(canonical_measurement(graph.farm.id, graph.station.id, row))
    return row


def assert_sqlstate(session, state, action):
    with pytest.raises(IntegrityError) as caught:
        with session.begin_nested():
            action()
            session.flush()
    assert caught.value.orig.sqlstate == state


def test_migration_roundtrip_and_catalogs(pg_engine):
    with pg_engine.begin() as connection:
        migrate(connection, "base", downgrade=True)
        assert not ({t.name for t in Base.metadata.tables.values()} & set(inspect(connection).get_table_names(schema="public")))
        assert connection.scalar(text("SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='btree_gist')"))
        migrate(connection, "head")
        assert connection.scalar(text("SELECT version_num FROM public.alembic_version")) == "0001_initial"
        assert connection.scalar(text("SELECT count(*) FROM public.measurement_types")) == 3
        assert connection.scalar(text("SHOW timezone")) == "UTC"
        assert connection.scalar(text("SELECT count(*) FROM pg_constraint WHERE contype='x' AND conname='ex_station_deployments_interval'")) == 1


def test_migrated_schema_has_no_orm_drift(pg_engine):
    with pg_engine.connect() as connection:
        ctx = MigrationContext.configure(connection, opts={"include_schemas": False,
            "compare_type": True, "compare_server_default": True,
            "include_object": lambda obj, name, kind, reflected, compare: name != "alembic_version"})
        assert compare_metadata(ctx, comparison_metadata()) == []


def test_create_all_fifteen_tables_and_relationships(session, graph):
    with session.begin():
        inspection = Repository(session, Inspection, graph.farm.id, graph.user.id).create(
            pasture_id=graph.pasture.id, water_point_id=graph.water.id,
            occurred_at=graph.start+timedelta(hours=2), result="attention")
        photo = Repository(session, Photo, graph.farm.id, graph.user.id).create(
            inspection_id=inspection.id, storage_key=str(uuid4()), mime_type="image/jpeg", size_bytes=50,
            sha256=hashlib.sha256(b"synthetic-metadata-only").hexdigest())
        issue = Repository(session, Issue, graph.farm.id, graph.user.id).create(
            water_point_id=graph.water.id, inspection_id=inspection.id, title="Потрібна перевірка", opened_at=graph.start)
        session.add(SyncOperation(farm_id=graph.farm.id, user_id=graph.user.id, operation_id=uuid4(),
            resource_type="inspection", resource_id=inspection.id, payload_hash="a"*64,
            http_status=201, response_body={"id": str(inspection.id)}))
        MeasurementRepository(session, graph.farm.id).insert_batch(graph.station.id, [signed(graph)], direct_station_id=graph.station.id)
        session.flush()
        assert photo.inspection.id == inspection.id
        assert graph.water.pasture.id == graph.pasture.id
        assert issue.reporter.user_id == graph.user.id
        for model in (Farm, User, FarmMembership, Pasture, WaterPoint, Station, StationDeployment,
                      MeasurementType, Measurement, Inspection, Photo, Issue, IssueEvent, SyncOperation, FarmChange):
            assert session.scalar(select(func.count()).select_from(model)) >= 1


@pytest.mark.parametrize("fields", [{"area_m2": Decimal("-1")}, {"name": " "}, {"latitude": Decimal("91"), "longitude": Decimal("36")}, {"latitude": Decimal("49"), "longitude": None}])
def test_pasture_checks(session, graph, fields):
    values = dict(farm_id=graph.farm.id, code=str(uuid4()), name="Перевірка")
    values.update(fields)
    assert_sqlstate(session, "23514", lambda: session.add(Pasture(**values)))


def test_unique_code_and_restrict_delete(session, graph):
    assert_sqlstate(session, "23505", lambda: session.add(Pasture(farm_id=graph.farm.id, code="P-01", name="Дублікат")))
    assert_sqlstate(session, "23503", lambda: session.delete(graph.pasture))


def test_foreign_farm_and_water_pasture_links(session, graph):
    other = Farm(name="Інше господарство")
    session.add(other)
    session.flush()
    assert_sqlstate(session, "23503", lambda: session.add(WaterPoint(
        farm_id=other.id, pasture_id=graph.pasture.id, code="W-02", name="Чужа поїлка", latitude=49, longitude=36)))
    another = Pasture(farm_id=graph.farm.id, code="P-02", name="Інше пасовище")
    session.add(another)
    session.flush()
    assert_sqlstate(session, "23503", lambda: session.add(Inspection(
        farm_id=graph.farm.id, pasture_id=another.id, water_point_id=graph.water.id,
        author_id=graph.user.id, occurred_at=graph.start, result="ok")))


def test_exclusion_rejects_closed_interval_overlap(session, graph):
    # Обидва інтервали закриті: це перевіряє саме GiST, не partial UNIQUE open.
    graph.deployment.ends_at = graph.start+timedelta(hours=3)
    session.flush()
    assert_sqlstate(session, "23P01", lambda: session.add(StationDeployment(
        farm_id=graph.farm.id, station_id=graph.station.id, pasture_id=graph.pasture.id,
        starts_at=graph.start+timedelta(hours=1), ends_at=graph.start+timedelta(hours=2))))


def test_replay_is_idempotent_and_telemetry_not_in_journal(session, graph):
    row = signed(graph)
    before = session.scalar(select(func.count()).select_from(FarmChange))
    repository = MeasurementRepository(session, graph.farm.id)
    first = repository.insert_batch(graph.station.id, [row, row], direct_station_id=graph.station.id)
    repeated = repository.insert_batch(graph.station.id, [row], user_id=graph.user.id)
    assert first["accepted"] == 1 and first["duplicates"] == 1
    assert repeated == {"accepted": 0, "duplicates": 1, "ingest_revision": None}
    assert session.scalar(select(func.count()).select_from(Measurement)) == 1
    assert session.scalar(select(func.count()).select_from(FarmChange)) == before
    assert graph.farm.sync_revision == first["ingest_revision"]


def test_measurement_unique_key_guards_raw_sql(session, graph):
    row = signed(graph)
    repository = MeasurementRepository(session, graph.farm.id)
    repository.insert_batch(graph.station.id, [row], direct_station_id=graph.station.id)
    assert_sqlstate(session, "23505", lambda: session.add(Measurement(
        **{**row, "id": uuid4()}, farm_id=graph.farm.id, station_id=graph.station.id,
        ingest_revision=999, transport="direct")))


@pytest.mark.parametrize("patch", [{"value": Decimal("100.001")}, {"signature": b"short"}, {"sample_seq": -1}, {"quality": "unknown"}])
def test_measurement_checks_even_without_repository(session, graph, patch):
    row = {**signed(graph), **patch}
    assert_sqlstate(session, "23514", lambda: session.add(Measurement(
        **row, farm_id=graph.farm.id, station_id=graph.station.id, ingest_revision=999, transport="direct")))


def test_conflict_and_fake_signature_do_not_insert(session, graph):
    original = signed(graph)
    repository = MeasurementRepository(session, graph.farm.id)
    repository.insert_batch(graph.station.id, [original], direct_station_id=graph.station.id)
    changed = signed(graph, **{**{k:v for k,v in original.items() if k != "signature"}, "value": Decimal("33.000")})
    with pytest.raises(ConflictError):
        repository.insert_batch(graph.station.id, [changed], direct_station_id=graph.station.id)
    with pytest.raises(ValueError, match="INVALID_MEASUREMENT_SIGNATURE"):
        repository.insert_batch(graph.station.id, [{**original, "value": Decimal("1")}], direct_station_id=graph.station.id)
    assert session.scalar(select(func.count()).select_from(Measurement)) == 1


def test_version_isolation_and_logical_delete(session, graph):
    repository = Repository(session, Pasture, graph.farm.id, graph.user.id)
    updated = repository.update(graph.pasture.id, expected_version=1, name="Оновлено")
    assert updated.version == 2
    with pytest.raises(ConflictError):
        repository.update(updated.id, expected_version=1, name="Втрачена зміна")
    empty = repository.create(code="P-EMPTY", name="Порожнє")
    repository.archive(empty.id, expected_version=1)
    with pytest.raises(RecordNotFound):
        repository.get(empty.id)
    assert repository.get(empty.id, include_archived=True).archived_at is not None
    with pytest.raises(RecordNotFound):
        Repository(session, Pasture, uuid4()).get(graph.pasture.id)


def test_transaction_rollback_does_not_commit_partial_data(session, graph):
    before = graph.farm.sync_revision
    with pytest.raises(RuntimeError):
        with session.begin_nested():
            Repository(session, Pasture, graph.farm.id, graph.user.id).create(code="ROLLBACK", name="Відкат")
            raise RuntimeError("Імітація збою перед commit")
    session.refresh(graph.farm)
    assert graph.farm.sync_revision == before
    assert session.scalar(select(Pasture.id).where(Pasture.code == "ROLLBACK")) is None


def test_sync_pagination_with_one_batch_and_late_timestamp(session, graph):
    repository = MeasurementRepository(session, graph.farm.id)
    rows = [signed(graph, sample_seq=i) for i in range(5)]
    first = repository.insert_batch(graph.station.id, rows, direct_station_id=graph.station.id)
    watermark = first["ingest_revision"]
    items, position = repository.sync_page(after_revision=0, until_revision=watermark, limit=2)
    delivered = [m.id for m in items]
    while position is not None:
        items, position = repository.sync_page(after_revision=0, until_revision=watermark, after_position=position, limit=2)
        delivered.extend(m.id for m in items)
    assert set(delivered) == {r["id"] for r in rows} and len(delivered) == 5
    later = repository.insert_batch(graph.station.id, [signed(graph, measured_at=graph.start+timedelta(minutes=1))], direct_station_id=graph.station.id)
    items, position = repository.sync_page(after_revision=watermark, until_revision=later["ingest_revision"])
    assert len(items) == 1 and items[0].measured_at < rows[0]["measured_at"]


def test_disabled_recovery_and_revoked_key(session, graph):
    repository = MeasurementRepository(session, graph.farm.id)
    row = signed(graph)
    graph.station.is_active = False
    graph.station.deactivated_at = graph.start+timedelta(hours=2)
    graph.deployment.ends_at = graph.station.deactivated_at
    session.flush()
    with pytest.raises(PermissionError, match="STATION_DISABLED"):
        repository.insert_batch(graph.station.id, [row], direct_station_id=graph.station.id)
    result = repository.insert_batch(graph.station.id, [row], user_id=graph.user.id, recovery_mode=True)
    assert result["accepted"] == 1
    graph.station.key_revoked_at = datetime.now(timezone.utc)
    session.flush()
    with pytest.raises(PermissionError, match="STATION_KEY_REVOKED"):
        repository.insert_batch(graph.station.id, [row], user_id=graph.user.id, recovery_mode=True)


def test_issue_target_and_photo_limits(session, graph):
    assert_sqlstate(session, "23514", lambda: session.add(Issue(
        farm_id=graph.farm.id, pasture_id=graph.pasture.id, water_point_id=graph.water.id,
        reported_by=graph.user.id, title="Дві цілі", opened_at=graph.start)))
    inspection = Inspection(farm_id=graph.farm.id, pasture_id=graph.pasture.id,
        author_id=graph.user.id, occurred_at=graph.start, result="ok")
    session.add(inspection)
    session.flush()
    assert_sqlstate(session, "23514", lambda: session.add(Photo(
        farm_id=graph.farm.id, inspection_id=inspection.id, uploaded_by=graph.user.id,
        storage_key=str(uuid4()), mime_type="image/jpeg", size_bytes=10485761, sha256="a"*64)))


def test_database_context_commit_rollback_and_close(pg_engine):
    name = "transaction-" + str(uuid4())
    with Database(pg_engine.url) as db:
        with pytest.raises(RuntimeError):
            with db.transaction() as connection_session:
                FarmRepository(connection_session).create(name=name)
                raise RuntimeError("Перевірка rollback")
        with db.transaction() as connection_session:
            assert connection_session.scalar(select(Farm.id).where(Farm.name == name)) is None
            row = FarmRepository(connection_session).create(name=name)
            row_id = row.id
        with db.transaction() as connection_session:
            row = connection_session.get(Farm, row_id)
            assert row.name == name
            connection_session.delete(row)  # Лише власний ізольований тестовий рядок.
        assert db.engine.pool.checkedout() == 0


def test_finite_timestamp_check(session, graph):
    assert_sqlstate(session, "23514", lambda: session.execute(text(
        "INSERT INTO public.pastures(id,farm_id,code,name,created_at) "
        "VALUES(:id,:farm,'INF','Некінцевий час','infinity')"
    ), {"id": uuid4(), "farm": graph.farm.id}))


def test_issue_status_event_and_photo_tombstones(session, graph):
    inspections = Repository(session, Inspection, graph.farm.id, graph.user.id)
    inspection = inspections.create(pasture_id=graph.pasture.id, occurred_at=graph.start, result="ok")
    photo = Repository(session, Photo, graph.farm.id, graph.user.id).create(
        inspection_id=inspection.id, storage_key=str(uuid4()), mime_type="image/png", size_bytes=1, sha256="a"*64)
    issues = Repository(session, Issue, graph.farm.id, graph.user.id)
    issue = issues.create(pasture_id=graph.pasture.id, opened_at=graph.start, title="Тестова проблема")
    issues.update(issue.id, expected_version=1, status="resolved")
    resolved_at = issue.resolved_at
    issues.update(issue.id, expected_version=2, status="resolved", title="Уточнення")
    assert issue.resolved_at == resolved_at
    events = list(session.scalars(select(IssueEvent).where(IssueEvent.issue_id == issue.id)))
    assert len(events) == 2 and {e.event_kind for e in events} == {"created", "status_changed"}
    inspections.archive(inspection.id, expected_version=1)
    assert photo.deleted_at is not None
    tombstones = list(session.scalars(select(FarmChange).where(FarmChange.operation == "delete")))
    assert {e.resource_id for e in tombstones} >= {inspection.id, photo.id}
