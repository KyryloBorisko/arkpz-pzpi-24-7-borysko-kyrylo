"""Відбір за господарством і ціллю ІСТОРИЧНОГО deployment, не поточної станції."""
from datetime import timedelta
from sqlalchemy import and_,or_,select
from pasture_db.models import Measurement as M,StationDeployment as D,Pasture,WaterPoint
from pasture_db.api_errors import ApiError

MAX_ROWS=10000


class AnalyticsRepository:
    def __init__(self,session,farm_id):
        self.session,self.farm_id=session,farm_id

    def target(self,kind,object_id):
        model=Pasture if kind=='pasture' else WaterPoint
        target=self.session.scalar(select(model).where(model.farm_id==self.farm_id,model.id==object_id))
        if target is None: raise ApiError(404,'NOT_FOUND',"Об'єкт не знайдено.")
        return (target.id,None) if kind=='pasture' else (target.pasture_id,target.id)

    def samples(self,pasture_id,water_point_id,metric,as_of,watermark):
        placement=and_(M.measured_at>=D.starts_at,or_(D.ends_at.is_(None),M.measured_at<D.ends_at))
        statement=select(M.id,M.station_id,M.deployment_id,M.metric_code,M.value,M.measured_at,
                         M.received_at,M.quality,M.time_quality,placement.label('placement_valid')).join(
                         D,and_(M.farm_id==D.farm_id,M.station_id==D.station_id,M.deployment_id==D.id)).where(
                         M.farm_id==self.farm_id,D.farm_id==self.farm_id,D.pasture_id==pasture_id,
                         D.water_point_id.is_(None) if water_point_id is None else D.water_point_id==water_point_id,
                         M.metric_code==metric,M.measured_at<as_of,M.received_at<=as_of,M.ingest_revision<=watermark)
        recent=self.session.execute(statement.where(M.measured_at>=as_of-timedelta(days=7)).order_by(M.measured_at,M.id).limit(MAX_ROWS+1)).mappings().all()
        if len(recent)>MAX_ROWS:
            raise ApiError(413,'ANALYTICS_LIMIT_EXCEEDED','Для одного аналізу дозволено до 10000 точок; дані не обрізаються мовчки.')
        latest=self.session.execute(statement.where(placement,M.quality=='valid',M.time_quality=='synced').order_by(M.measured_at.desc(),M.id.desc()).limit(1)).mappings().first()
        observed=self.session.execute(statement.order_by(M.measured_at.desc(),M.id.desc()).limit(1)).first() is not None
        return [dict(r) for r in recent],dict(latest) if latest is not None else None,observed
