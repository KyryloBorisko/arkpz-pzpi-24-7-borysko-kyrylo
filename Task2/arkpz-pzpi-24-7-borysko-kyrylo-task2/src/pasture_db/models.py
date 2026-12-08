"""15 ORM-моделей за специфікацією 0.2; зв'язки лише для читання.

Зміни виконуються явно через FK та репозиторії: viewonly не дозволяє
ORM неявно переписати спільний farm_id у складених зв'язках.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (BigInteger, Boolean, CHAR, CheckConstraint, DateTime,
    ForeignKeyConstraint, Index, LargeBinary, Numeric, SmallInteger,
    String, Text, UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import UUID, JSONB, ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base


class Farm(Base):
    """farms: модель узгодженої схеми."""

    __tablename__ = "farms"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) > 0", name="nonempty_name"),
        CheckConstraint("length(btrim(timezone)) > 0", name="nonempty_timezone"),
        CheckConstraint("isfinite(created_at)", name="finite_created_at"),
        CheckConstraint("sync_revision >= 0", name="revision_nonnegative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, server_default=text("'Europe/Kyiv'"))
    sync_revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    memberships: Mapped[list["FarmMembership"]] = relationship(
        "FarmMembership", primaryjoin="Farm.id == FarmMembership.farm_id", viewonly=True,
    )
    pastures: Mapped[list["Pasture"]] = relationship(
        "Pasture", primaryjoin="Farm.id == Pasture.farm_id", viewonly=True,
    )


class User(Base):
    """users: модель узгодженої схеми."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("length(btrim(email)) > 0", name="nonempty_email"),
        CheckConstraint("length(btrim(display_name)) > 0", name="nonempty_display_name"),
        CheckConstraint("length(btrim(password_hash)) > 0", name="nonempty_password_hash"),
        CheckConstraint("isfinite(created_at)", name="finite_created_at"),
        UniqueConstraint("email"),
        CheckConstraint("email = lower(btrim(email))", name="email_normalized"),
        CheckConstraint("locale IN ('uk','en')", name="locale_values"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    locale: Mapped[str] = mapped_column(String(5), nullable=False, server_default=text("'uk'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    memberships: Mapped[list["FarmMembership"]] = relationship(
        "FarmMembership", primaryjoin="User.id == FarmMembership.user_id", viewonly=True,
    )


class FarmMembership(Base):
    """farm_memberships: модель узгодженої схеми."""

    __tablename__ = "farm_memberships"
    __table_args__ = (
        ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        CheckConstraint("isfinite(joined_at)", name="finite_joined_at"),
        ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        CheckConstraint("role IN ('admin','worker')", name="role_values"),
        Index("ix_farm_memberships_user", "user_id", "farm_id"),
    )

    farm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    farm: Mapped["Farm"] = relationship(
        "Farm", primaryjoin="FarmMembership.farm_id == Farm.id", viewonly=True,
    )
    user: Mapped["User"] = relationship(
        "User", primaryjoin="FarmMembership.user_id == User.id", viewonly=True,
    )


class Pasture(Base):
    """pastures: модель узгодженої схеми."""

    __tablename__ = "pastures"
    __table_args__ = (
        ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        UniqueConstraint("farm_id", "id"),
        CheckConstraint("length(btrim(code)) > 0", name="nonempty_code"),
        CheckConstraint("length(btrim(name)) > 0", name="nonempty_name"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("isfinite(created_at)", name="finite_created_at"),
        CheckConstraint("isfinite(updated_at)", name="finite_updated_at"),
        CheckConstraint("isfinite(archived_at)", name="finite_archived_at"),
        CheckConstraint("num_nonnulls(latitude, longitude) IN (0, 2)", name="coordinate_pair"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_range"),
        UniqueConstraint("farm_id", "code"),
        CheckConstraint("area_m2 > 0 AND area_m2 < 1000000000000", name="area_range"),
        Index("ix_pastures_active", "farm_id", "id", postgresql_where=text("archived_at IS NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    farm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    area_m2: Mapped[Decimal | None] = mapped_column(Numeric(14,2), nullable=True)
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9,6), nullable=True)
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9,6), nullable=True)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    farm: Mapped["Farm"] = relationship(
        "Farm", primaryjoin="Pasture.farm_id == Farm.id", viewonly=True,
    )
    water_points: Mapped[list["WaterPoint"]] = relationship(
        "WaterPoint", primaryjoin="and_(Pasture.farm_id == WaterPoint.farm_id, Pasture.id == WaterPoint.pasture_id)", viewonly=True,
    )


class WaterPoint(Base):
    """water_points: модель узгодженої схеми."""

    __tablename__ = "water_points"
    __table_args__ = (
        ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        UniqueConstraint("farm_id", "id"),
        CheckConstraint("length(btrim(code)) > 0", name="nonempty_code"),
        CheckConstraint("length(btrim(name)) > 0", name="nonempty_name"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("isfinite(created_at)", name="finite_created_at"),
        CheckConstraint("isfinite(updated_at)", name="finite_updated_at"),
        CheckConstraint("isfinite(archived_at)", name="finite_archived_at"),
        CheckConstraint("num_nonnulls(latitude, longitude) IN (0, 2)", name="coordinate_pair"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_range"),
        ForeignKeyConstraint(["farm_id","pasture_id"], ["pastures.farm_id","pastures.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        UniqueConstraint("farm_id", "code"),
        UniqueConstraint("farm_id", "pasture_id", "id"),
        CheckConstraint("capacity_l > 0 AND capacity_l < 1000000000", name="capacity_range"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    farm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pasture_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    capacity_l: Mapped[Decimal | None] = mapped_column(Numeric(12,3), nullable=True)
    latitude: Mapped[Decimal] = mapped_column(Numeric(9,6), nullable=False)
    longitude: Mapped[Decimal] = mapped_column(Numeric(9,6), nullable=False)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    farm: Mapped["Farm"] = relationship(
        "Farm", primaryjoin="WaterPoint.farm_id == Farm.id", viewonly=True,
    )
    pasture: Mapped["Pasture"] = relationship(
        "Pasture", primaryjoin="and_(WaterPoint.farm_id == Pasture.farm_id, WaterPoint.pasture_id == Pasture.id)", viewonly=True,
    )


class Station(Base):
    """stations: модель узгодженої схеми."""

    __tablename__ = "stations"
    __table_args__ = (
        ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        UniqueConstraint("farm_id", "id"),
        CheckConstraint("length(btrim(hardware_uid)) > 0", name="nonempty_hardware_uid"),
        CheckConstraint("length(btrim(code)) > 0", name="nonempty_code"),
        CheckConstraint("length(btrim(name)) > 0", name="nonempty_name"),
        CheckConstraint("isfinite(deactivated_at)", name="finite_deactivated_at"),
        CheckConstraint("isfinite(key_revoked_at)", name="finite_key_revoked_at"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("isfinite(created_at)", name="finite_created_at"),
        CheckConstraint("isfinite(updated_at)", name="finite_updated_at"),
        CheckConstraint("isfinite(archived_at)", name="finite_archived_at"),
        UniqueConstraint("hardware_uid"),
        UniqueConstraint("public_key"),
        UniqueConstraint("farm_id", "code"),
        CheckConstraint("octet_length(public_key)=32", name="public_key_length"),
        CheckConstraint("token_digest ~ '^[0-9a-f]{64}$'", name="token_hex"),
        CheckConstraint("NOT is_active OR (token_digest IS NOT NULL AND archived_at IS NULL AND deactivated_at IS NULL AND key_revoked_at IS NULL)", name="active_state"),
        CheckConstraint("archived_at IS NULL OR (NOT is_active AND deactivated_at IS NOT NULL)", name="archived_state"),
        CheckConstraint("key_revoked_at IS NULL OR (NOT is_active AND deactivated_at IS NOT NULL)", name="revoked_state"),
        Index("ix_stations_token", "token_digest", unique=True, postgresql_where=text("token_digest IS NOT NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    farm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    hardware_uid: Mapped[str] = mapped_column(String(80), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    token_digest: Mapped[str | None] = mapped_column(CHAR(64), nullable=True)
    public_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    key_revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    farm: Mapped["Farm"] = relationship(
        "Farm", primaryjoin="Station.farm_id == Farm.id", viewonly=True,
    )
    deployments: Mapped[list["StationDeployment"]] = relationship(
        "StationDeployment", primaryjoin="and_(Station.farm_id == StationDeployment.farm_id, Station.id == StationDeployment.station_id)", viewonly=True,
    )


class StationDeployment(Base):
    """station_deployments: модель узгодженої схеми."""

    __tablename__ = "station_deployments"
    __table_args__ = (
        ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        UniqueConstraint("farm_id", "id"),
        CheckConstraint("isfinite(starts_at)", name="finite_starts_at"),
        CheckConstraint("isfinite(ends_at)", name="finite_ends_at"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("isfinite(created_at)", name="finite_created_at"),
        CheckConstraint("isfinite(updated_at)", name="finite_updated_at"),
        ForeignKeyConstraint(["farm_id","station_id"], ["stations.farm_id","stations.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        ForeignKeyConstraint(["farm_id","pasture_id"], ["pastures.farm_id","pastures.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        ForeignKeyConstraint(["farm_id","pasture_id","water_point_id"], ["water_points.farm_id","water_points.pasture_id","water_points.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        UniqueConstraint("farm_id", "station_id", "id"),
        CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name="interval_valid"),
        ExcludeConstraint(("station_id", "="), (func.tstzrange(text("starts_at"), text("ends_at"), "[)"), "&&"), name="ex_station_deployments_interval", using="gist"),
        Index("ix_station_deployments_open", "station_id", unique=True, postgresql_where=text("ends_at IS NULL")),
        Index("ix_station_deployments_pasture", "farm_id", "pasture_id", "starts_at"),
        Index("ix_station_deployments_water", "farm_id", "water_point_id", postgresql_where=text("water_point_id IS NOT NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    farm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    station_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pasture_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    water_point_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    farm: Mapped["Farm"] = relationship(
        "Farm", primaryjoin="StationDeployment.farm_id == Farm.id", viewonly=True,
    )
    station: Mapped["Station"] = relationship(
        "Station", primaryjoin="and_(StationDeployment.farm_id == Station.farm_id, StationDeployment.station_id == Station.id)", viewonly=True,
    )
    pasture: Mapped["Pasture"] = relationship(
        "Pasture", primaryjoin="and_(StationDeployment.farm_id == Pasture.farm_id, StationDeployment.pasture_id == Pasture.id)", viewonly=True,
    )
    water_point: Mapped["WaterPoint | None"] = relationship(
        "WaterPoint", primaryjoin="and_(StationDeployment.farm_id == WaterPoint.farm_id, StationDeployment.pasture_id == WaterPoint.pasture_id, StationDeployment.water_point_id == WaterPoint.id)", viewonly=True,
    )


class MeasurementType(Base):
    """measurement_types: модель узгодженої схеми."""

    __tablename__ = "measurement_types"
    __table_args__ = (
        CheckConstraint("length(btrim(code)) > 0", name="nonempty_code"),
        CheckConstraint("code IN ('water_level_pct','soil_moisture_pct','air_temperature_c')", name="metric_codes"),
        CheckConstraint("(code IN ('water_level_pct','soil_moisture_pct') AND unit='%') OR (code='air_temperature_c' AND unit='Cel')", name="unit_matches"),
        CheckConstraint("length(btrim(name_uk)) > 0 AND length(btrim(name_en)) > 0", name="names_nonempty"),
    )

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    unit: Mapped[str] = mapped_column(String(12), nullable=False)
    name_uk: Mapped[str] = mapped_column(String(80), nullable=False)
    name_en: Mapped[str] = mapped_column(String(80), nullable=False)



class Measurement(Base):
    """measurements: незмінні часові ряди."""

    __tablename__ = "measurements"
    __table_args__ = (
        ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        UniqueConstraint("farm_id", "id"),
        CheckConstraint("isfinite(measured_at)", name="finite_measured_at"),
        CheckConstraint("isfinite(received_at)", name="finite_received_at"),
        ForeignKeyConstraint(["farm_id","station_id"], ["stations.farm_id","stations.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        ForeignKeyConstraint(["farm_id","station_id","deployment_id"], ["station_deployments.farm_id","station_deployments.station_id","station_deployments.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        ForeignKeyConstraint(["metric_code"], ["measurement_types.code"], ondelete="RESTRICT", onupdate="RESTRICT"),
        ForeignKeyConstraint(["farm_id","submitted_by"], ["farm_memberships.farm_id","farm_memberships.user_id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        UniqueConstraint("station_id", "boot_id", "sample_seq", "metric_code"),
        CheckConstraint("sample_seq >= 0", name="sequence_nonnegative"),
        CheckConstraint("ingest_revision >= 1", name="ingest_positive"),
        CheckConstraint("octet_length(signature)=64", name="signature_length"),
        CheckConstraint("quality IN ('valid','suspect')", name="quality_values"),
        CheckConstraint("time_quality IN ('synced','estimated')", name="time_quality_values"),
        CheckConstraint("transport IN ('direct','ble_relay')", name="transport_values"),
        CheckConstraint("(transport='direct' AND submitted_by IS NULL) OR (transport='ble_relay' AND submitted_by IS NOT NULL)", name="transport_author"),
        CheckConstraint("(metric_code IN ('water_level_pct','soil_moisture_pct') AND value BETWEEN 0 AND 100) OR (metric_code='air_temperature_c' AND value BETWEEN -80 AND 100)", name="value_range"),
        Index("ix_measurements_history", "farm_id", "station_id", "metric_code", text("measured_at DESC"), text("id DESC")),
        Index("ix_measurements_deployment", "farm_id", "deployment_id", "measured_at"),
        Index("ix_measurements_received", "farm_id", "received_at", "id"),
        Index("ix_measurements_sync", "farm_id", "ingest_revision", "id"),
        Index("ix_measurements_metric", "metric_code"),
        Index("ix_measurements_submitter", "farm_id", "submitted_by", postgresql_where=text("submitted_by IS NOT NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    farm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    station_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    deployment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    metric_code: Mapped[str] = mapped_column(String(32), nullable=False)
    boot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    sample_seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(9,3), nullable=False)
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    ingest_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    signature: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    quality: Mapped[str] = mapped_column(String(12), nullable=False)
    time_quality: Mapped[str] = mapped_column(String(12), nullable=False)
    transport: Mapped[str] = mapped_column(String(12), nullable=False)
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    farm: Mapped["Farm"] = relationship(
        "Farm", primaryjoin="Measurement.farm_id == Farm.id", viewonly=True,
    )
    station: Mapped["Station"] = relationship(
        "Station", primaryjoin="and_(Measurement.farm_id == Station.farm_id, Measurement.station_id == Station.id)", viewonly=True,
    )
    deployment: Mapped["StationDeployment"] = relationship(
        "StationDeployment", primaryjoin="and_(Measurement.farm_id == StationDeployment.farm_id, Measurement.station_id == StationDeployment.station_id, Measurement.deployment_id == StationDeployment.id)", viewonly=True,
    )
    measurement_type: Mapped["MeasurementType"] = relationship(
        "MeasurementType", primaryjoin="Measurement.metric_code == MeasurementType.code", viewonly=True,
    )
    submitter: Mapped["FarmMembership | None"] = relationship(
        "FarmMembership", primaryjoin="and_(Measurement.farm_id == FarmMembership.farm_id, Measurement.submitted_by == FarmMembership.user_id)", viewonly=True,
    )


class Inspection(Base):
    """inspections: модель узгодженої схеми."""

    __tablename__ = "inspections"
    __table_args__ = (
        ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        UniqueConstraint("farm_id", "id"),
        CheckConstraint("isfinite(occurred_at)", name="finite_occurred_at"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("isfinite(created_at)", name="finite_created_at"),
        CheckConstraint("isfinite(updated_at)", name="finite_updated_at"),
        CheckConstraint("isfinite(deleted_at)", name="finite_deleted_at"),
        CheckConstraint("num_nonnulls(latitude, longitude) IN (0, 2)", name="coordinate_pair"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_range"),
        ForeignKeyConstraint(["farm_id","pasture_id"], ["pastures.farm_id","pastures.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        ForeignKeyConstraint(["farm_id","pasture_id","water_point_id"], ["water_points.farm_id","water_points.pasture_id","water_points.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        ForeignKeyConstraint(["farm_id","author_id"], ["farm_memberships.farm_id","farm_memberships.user_id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        CheckConstraint("result IN ('ok','attention','unavailable')", name="result_values"),
        CheckConstraint("length(comment) <= 4000", name="comment_length"),
        Index("ix_inspections_pasture", "farm_id", "pasture_id", text("occurred_at DESC"), text("id DESC")),
        Index("ix_inspections_water", "farm_id", "water_point_id", text("occurred_at DESC"), text("id DESC")),
        Index("ix_inspections_author", "farm_id", "author_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    farm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pasture_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    water_point_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    author_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    result: Mapped[str] = mapped_column(String(20), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9,6), nullable=True)
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9,6), nullable=True)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    farm: Mapped["Farm"] = relationship(
        "Farm", primaryjoin="Inspection.farm_id == Farm.id", viewonly=True,
    )
    pasture: Mapped["Pasture"] = relationship(
        "Pasture", primaryjoin="and_(Inspection.farm_id == Pasture.farm_id, Inspection.pasture_id == Pasture.id)", viewonly=True,
    )
    water_point: Mapped["WaterPoint | None"] = relationship(
        "WaterPoint", primaryjoin="and_(Inspection.farm_id == WaterPoint.farm_id, Inspection.pasture_id == WaterPoint.pasture_id, Inspection.water_point_id == WaterPoint.id)", viewonly=True,
    )
    author: Mapped["FarmMembership"] = relationship(
        "FarmMembership", primaryjoin="and_(Inspection.farm_id == FarmMembership.farm_id, Inspection.author_id == FarmMembership.user_id)", viewonly=True,
    )
    photos: Mapped[list["Photo"]] = relationship(
        "Photo", primaryjoin="and_(Inspection.farm_id == Photo.farm_id, Inspection.id == Photo.inspection_id)", viewonly=True,
    )


class Photo(Base):
    """photos: модель узгодженої схеми."""

    __tablename__ = "photos"
    __table_args__ = (
        ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        UniqueConstraint("farm_id", "id"),
        CheckConstraint("length(btrim(storage_key)) > 0", name="nonempty_storage_key"),
        CheckConstraint("isfinite(captured_at)", name="finite_captured_at"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("isfinite(created_at)", name="finite_created_at"),
        CheckConstraint("isfinite(updated_at)", name="finite_updated_at"),
        CheckConstraint("isfinite(deleted_at)", name="finite_deleted_at"),
        ForeignKeyConstraint(["farm_id","inspection_id"], ["inspections.farm_id","inspections.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        ForeignKeyConstraint(["farm_id","uploaded_by"], ["farm_memberships.farm_id","farm_memberships.user_id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        UniqueConstraint("storage_key"),
        CheckConstraint("size_bytes BETWEEN 1 AND 10485760", name="size_range"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha_hex"),
        CheckConstraint("mime_type IN ('image/jpeg','image/png')", name="mime_values"),
        CheckConstraint("upload_state IN ('pending','ready','failed')", name="upload_states"),
        Index("ix_photos_inspection", "farm_id", "inspection_id", "id"),
        Index("ix_photos_uploader", "farm_id", "uploaded_by"),
        Index("ix_photos_pending", "upload_state", "created_at", postgresql_where=text("upload_state <> 'ready' AND deleted_at IS NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    farm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    inspection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(240), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(24), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    upload_state: Mapped[str] = mapped_column(String(12), nullable=False, server_default=text("'pending'"))
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    farm: Mapped["Farm"] = relationship(
        "Farm", primaryjoin="Photo.farm_id == Farm.id", viewonly=True,
    )
    inspection: Mapped["Inspection"] = relationship(
        "Inspection", primaryjoin="and_(Photo.farm_id == Inspection.farm_id, Photo.inspection_id == Inspection.id)", viewonly=True,
    )
    uploader: Mapped["FarmMembership"] = relationship(
        "FarmMembership", primaryjoin="and_(Photo.farm_id == FarmMembership.farm_id, Photo.uploaded_by == FarmMembership.user_id)", viewonly=True,
    )


class Issue(Base):
    """issues: модель узгодженої схеми."""

    __tablename__ = "issues"
    __table_args__ = (
        ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        UniqueConstraint("farm_id", "id"),
        CheckConstraint("length(btrim(title)) > 0", name="nonempty_title"),
        CheckConstraint("isfinite(opened_at)", name="finite_opened_at"),
        CheckConstraint("isfinite(resolved_at)", name="finite_resolved_at"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("isfinite(created_at)", name="finite_created_at"),
        CheckConstraint("isfinite(updated_at)", name="finite_updated_at"),
        CheckConstraint("isfinite(archived_at)", name="finite_archived_at"),
        ForeignKeyConstraint(["farm_id","pasture_id"], ["pastures.farm_id","pastures.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        Index("ix_issues_pasture_id", "farm_id", "pasture_id"),
        ForeignKeyConstraint(["farm_id","water_point_id"], ["water_points.farm_id","water_points.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        Index("ix_issues_water_point_id", "farm_id", "water_point_id"),
        ForeignKeyConstraint(["farm_id","station_id"], ["stations.farm_id","stations.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        Index("ix_issues_station_id", "farm_id", "station_id"),
        ForeignKeyConstraint(["farm_id","inspection_id"], ["inspections.farm_id","inspections.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        Index("ix_issues_inspection_id", "farm_id", "inspection_id"),
        ForeignKeyConstraint(["farm_id","reported_by"], ["farm_memberships.farm_id","farm_memberships.user_id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        Index("ix_issues_reporter", "farm_id", "reported_by"),
        CheckConstraint("num_nonnulls(pasture_id,water_point_id,station_id)=1", name="one_target"),
        CheckConstraint("source IN ('manual','rule') AND (source <> 'manual' OR reported_by IS NOT NULL)", name="source_author"),
        CheckConstraint("status IN ('open','in_progress','resolved')", name="status_values"),
        CheckConstraint("(status='resolved' AND resolved_at IS NOT NULL AND resolved_at >= opened_at) OR (status<>'resolved' AND resolved_at IS NULL)", name="resolved_consistent"),
        CheckConstraint("length(description) <= 8000", name="description_length"),
        Index("ix_issues_active_status", "farm_id", "status", text("opened_at DESC"), text("id DESC"), postgresql_where=text("archived_at IS NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    farm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pasture_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    water_point_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    station_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    inspection_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reported_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    source: Mapped[str] = mapped_column(String(12), nullable=False, server_default=text("'manual'"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'open'"))
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    farm: Mapped["Farm"] = relationship(
        "Farm", primaryjoin="Issue.farm_id == Farm.id", viewonly=True,
    )
    pasture: Mapped["Pasture | None"] = relationship(
        "Pasture", primaryjoin="and_(Issue.farm_id == Pasture.farm_id, Issue.pasture_id == Pasture.id)", viewonly=True,
    )
    water_point: Mapped["WaterPoint | None"] = relationship(
        "WaterPoint", primaryjoin="and_(Issue.farm_id == WaterPoint.farm_id, Issue.water_point_id == WaterPoint.id)", viewonly=True,
    )
    station: Mapped["Station | None"] = relationship(
        "Station", primaryjoin="and_(Issue.farm_id == Station.farm_id, Issue.station_id == Station.id)", viewonly=True,
    )
    inspection: Mapped["Inspection | None"] = relationship(
        "Inspection", primaryjoin="and_(Issue.farm_id == Inspection.farm_id, Issue.inspection_id == Inspection.id)", viewonly=True,
    )
    reporter: Mapped["FarmMembership | None"] = relationship(
        "FarmMembership", primaryjoin="and_(Issue.farm_id == FarmMembership.farm_id, Issue.reported_by == FarmMembership.user_id)", viewonly=True,
    )
    events: Mapped[list["IssueEvent"]] = relationship(
        "IssueEvent", primaryjoin="and_(Issue.farm_id == IssueEvent.farm_id, Issue.id == IssueEvent.issue_id)", viewonly=True,
    )


class IssueEvent(Base):
    """issue_events: модель узгодженої схеми."""

    __tablename__ = "issue_events"
    __table_args__ = (
        ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        UniqueConstraint("farm_id", "id"),
        CheckConstraint("isfinite(created_at)", name="finite_created_at"),
        ForeignKeyConstraint(["farm_id","issue_id"], ["issues.farm_id","issues.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        ForeignKeyConstraint(["farm_id","actor_id"], ["farm_memberships.farm_id","farm_memberships.user_id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        CheckConstraint("old_status IS NULL OR old_status IN ('open','in_progress','resolved')", name="old_status_values"),
        CheckConstraint("new_status IN ('open','in_progress','resolved')", name="new_status_values"),
        CheckConstraint("(event_kind='created' AND old_status IS NULL AND new_status='open') OR (event_kind='status_changed' AND old_status IS NOT NULL AND old_status<>new_status) OR (event_kind='commented' AND old_status IS NOT NULL AND old_status=new_status AND note IS NOT NULL AND length(btrim(note))>0)", name="event_consistent"),
        CheckConstraint("length(note) <= 4000", name="note_length"),
        Index("ix_issue_events_issue", "farm_id", "issue_id", "created_at", "id"),
        Index("ix_issue_events_actor", "farm_id", "actor_id"),
        Index("ix_issue_events_created", "issue_id", unique=True, postgresql_where=text("event_kind='created'")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    farm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    issue_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    event_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    old_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    new_status: Mapped[str] = mapped_column(String(16), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    farm: Mapped["Farm"] = relationship(
        "Farm", primaryjoin="IssueEvent.farm_id == Farm.id", viewonly=True,
    )
    issue: Mapped["Issue"] = relationship(
        "Issue", primaryjoin="and_(IssueEvent.farm_id == Issue.farm_id, IssueEvent.issue_id == Issue.id)", viewonly=True,
    )
    actor: Mapped["FarmMembership | None"] = relationship(
        "FarmMembership", primaryjoin="and_(IssueEvent.farm_id == FarmMembership.farm_id, IssueEvent.actor_id == FarmMembership.user_id)", viewonly=True,
    )


class SyncOperation(Base):
    """sync_operations: модель узгодженої схеми."""

    __tablename__ = "sync_operations"
    __table_args__ = (
        ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        CheckConstraint("isfinite(created_at)", name="finite_created_at"),
        ForeignKeyConstraint(["farm_id","user_id"], ["farm_memberships.farm_id","farm_memberships.user_id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        CheckConstraint("resource_type IN ('inspection','issue')", name="resource_types"),
        CheckConstraint("http_status IN (200,201)", name="http_status_values"),
        CheckConstraint("payload_hash ~ '^[0-9a-f]{64}$'", name="payload_hash_hex"),
        CheckConstraint("jsonb_typeof(response_body)='object'", name="response_object"),
        Index("ix_sync_operations_created", "farm_id", "created_at"),
    )

    farm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    payload_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    http_status: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    response_body: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    farm: Mapped["Farm"] = relationship(
        "Farm", primaryjoin="SyncOperation.farm_id == Farm.id", viewonly=True,
    )
    user_membership: Mapped["FarmMembership"] = relationship(
        "FarmMembership", primaryjoin="and_(SyncOperation.farm_id == FarmMembership.farm_id, SyncOperation.user_id == FarmMembership.user_id)", viewonly=True,
    )


class FarmChange(Base):
    """farm_changes: модель узгодженої схеми."""

    __tablename__ = "farm_changes"
    __table_args__ = (
        ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        CheckConstraint("isfinite(created_at)", name="finite_created_at"),
        ForeignKeyConstraint(["farm_id","actor_user_id"], ["farm_memberships.farm_id","farm_memberships.user_id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        ForeignKeyConstraint(["farm_id","actor_station_id"], ["stations.farm_id","stations.id"], ondelete="RESTRICT", onupdate="RESTRICT"),
        CheckConstraint("revision >= 1", name="revision_positive"),
        CheckConstraint("operation IN ('upsert','delete')", name="operation_values"),
        CheckConstraint("jsonb_typeof(payload)='object'", name="payload_object"),
        CheckConstraint("num_nonnulls(actor_user_id,actor_station_id)<=1", name="one_actor"),
        CheckConstraint("resource_type IN ('pasture','water_point','station','station_deployment','inspection','photo','issue','issue_event')", name="resource_types"),
        Index("ix_farm_changes_resource", "farm_id", "resource_type", "resource_id", "revision"),
        Index("ix_farm_changes_actor_user", "farm_id", "actor_user_id"),
        Index("ix_farm_changes_actor_station", "farm_id", "actor_station_id"),
    )

    farm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(String(8), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    actor_station_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    farm: Mapped["Farm"] = relationship(
        "Farm", primaryjoin="FarmChange.farm_id == Farm.id", viewonly=True,
    )
    actor_user: Mapped["FarmMembership | None"] = relationship(
        "FarmMembership", primaryjoin="and_(FarmChange.farm_id == FarmMembership.farm_id, FarmChange.actor_user_id == FarmMembership.user_id)", viewonly=True,
    )
    actor_station: Mapped["Station | None"] = relationship(
        "Station", primaryjoin="and_(FarmChange.farm_id == Station.farm_id, FarmChange.actor_station_id == Station.id)", viewonly=True,
    )

