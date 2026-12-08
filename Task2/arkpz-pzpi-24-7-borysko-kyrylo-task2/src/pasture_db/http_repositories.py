"""Запити читання для HTTP-сервісів; кожен предметний запит має farm_id."""
from datetime import datetime, timezone
from sqlalchemy import select, tuple_

from .models import (Farm, User, FarmMembership, Pasture, WaterPoint, Station,
    StationDeployment, Measurement, MeasurementType)


class IdentityRepository:
    def __init__(self, session):
        self.session = session

    def user_by_email(self, email):
        return self.session.scalar(select(User).where(User.email == email).execution_options(populate_existing=True))

    def active_user(self, user_id):
        return self.session.scalar(select(User).where(User.id == user_id, User.is_active.is_(True))
                                   .execution_options(populate_existing=True))

    def membership(self, farm_id, user_id):
        return self.session.scalar(select(FarmMembership).where(
            FarmMembership.farm_id == farm_id, FarmMembership.user_id == user_id,
            FarmMembership.is_active.is_(True),
        ).execution_options(populate_existing=True))

    def station_by_digest(self, digest):
        return self.session.scalar(select(Station).where(Station.token_digest == digest)
                                   .execution_options(populate_existing=True))


class ReadRepository:
    def __init__(self, session):
        self.session = session

    def global_id(self, model, record_id):
        # Лише для визначення 404/409 у сервісі; чужий рядок ніколи не серіалізується.
        return self.session.scalar(select(model).where(model.id == record_id)
                                   .execution_options(populate_existing=True))

    def farms(self, user_id, *, after=None, limit=50):
        query = select(Farm, FarmMembership.role).join(FarmMembership).where(
            FarmMembership.user_id == user_id, FarmMembership.is_active.is_(True))
        if after is not None:
            query = query.where(Farm.id > after)
        return list(self.session.execute(query.order_by(Farm.id).limit(limit)))

    def farm(self, farm_id):
        return self.session.get(Farm, farm_id)

    def metrics(self):
        return list(self.session.scalars(select(MeasurementType).order_by(MeasurementType.code)))

    def resources(self, model, farm_id, filters, *, after=None, limit=50):
        query = select(model).where(model.farm_id == farm_id, model.archived_at.is_(None))
        if after is not None:
            query = query.where(model.id > after)
        if filters.get("pasture_id"):
            if model is WaterPoint:
                query = query.where(WaterPoint.pasture_id == filters["pasture_id"])
            elif model is Station:
                query = query.where(select(StationDeployment.id).where(
                    StationDeployment.farm_id == farm_id, StationDeployment.station_id == Station.id,
                    StationDeployment.pasture_id == filters["pasture_id"], StationDeployment.ends_at.is_(None),
                    StationDeployment.starts_at <= datetime.now(timezone.utc),
                ).exists())
        return list(self.session.scalars(query.order_by(model.id).limit(limit)))

    def current_deployment(self, farm_id, station_id):
        return self.session.scalar(select(StationDeployment.id).where(
            StationDeployment.farm_id == farm_id, StationDeployment.station_id == station_id,
            StationDeployment.ends_at.is_(None), StationDeployment.starts_at <= datetime.now(timezone.utc)))

    def deployments(self, farm_id, station_id, *, after=None, limit=50):
        query = select(StationDeployment).where(
            StationDeployment.farm_id == farm_id, StationDeployment.station_id == station_id)
        if after is not None:
            query = query.where(StationDeployment.id > after)
        return list(self.session.scalars(query.order_by(StationDeployment.id).limit(limit)))

    def deployment(self, farm_id, deployment_id):
        return self.session.scalar(select(StationDeployment).where(
            StationDeployment.farm_id == farm_id, StationDeployment.id == deployment_id)
            .execution_options(populate_existing=True))

    def measurements(self, farm_id, filters, *, after=None, limit=100):
        query = select(Measurement).where(Measurement.farm_id == farm_id,
            Measurement.measured_at >= filters["from"], Measurement.measured_at < filters["to"])
        for name in ("station_id", "deployment_id", "metric_code"):
            if filters.get(name) is not None:
                query = query.where(getattr(Measurement, name) == filters[name])
        if after is not None:
            query = query.where(tuple_(Measurement.measured_at, Measurement.id) > after)
        return list(self.session.scalars(query.order_by(Measurement.measured_at, Measurement.id).limit(limit)))

    def latest(self, farm_id, station_id):
        return list(self.session.scalars(select(Measurement).where(
            Measurement.farm_id == farm_id, Measurement.station_id == station_id)
            .distinct(Measurement.metric_code)
            .order_by(Measurement.metric_code, Measurement.measured_at.desc(), Measurement.id.desc())))

    def newly_accepted_ids(self, farm_id, revision):
        if revision is None:
            return set()
        return set(self.session.scalars(select(Measurement.id).where(
            Measurement.farm_id == farm_id, Measurement.ingest_revision == revision)))

    def watermark(self, farm_id):
        return self.session.scalar(select(Farm.sync_revision).where(Farm.id == farm_id))
