"""Знімок параметрів/результатів в одній транзакції; без зміни farm_changes."""
from datetime import datetime,timezone
from uuid import UUID
from sqlalchemy import select,tuple_
from pydantic import ValidationError
from pasture_db.api_errors import ApiError
from pasture_db.models import Farm
from pasture_db.services import IdentityService,require_admin
from pasture_db.security import CursorCodec
from ..models import SystemSetting,AuditEvent
from .models import AnalysisRun,AnalysisFinding
from .schemas import (AnalyticsParameters,AnalyticsSettingsRead,AnalyticsRunSummary,AnalyticsRunRead,AnalyticsFindingRead)
from .repository import AnalyticsRepository
from .calculations import ALGORITHM,calculate

SETTING_KEY='analytics.parameters.v1'


class AnalyticsService:
    def __init__(self,session,access):
        self.session,self.access=session,access
        self.repo=AnalyticsRepository(session,access.farm_id)

    def admin(self):
        # Повторна перевірка під тим самим farm lock, що й усі записи Task2.
        access=IdentityService(self.session,None).membership(self.access.farm_id,self.access.user_id,write=True)
        require_admin(access)

    def setting_row(self):
        return self.session.scalar(select(SystemSetting).where(SystemSetting.scope=='farm',
            SystemSetting.farm_id==self.access.farm_id,SystemSetting.key==SETTING_KEY))

    def settings(self):
        row=self.setting_row()
        try: params=AnalyticsParameters.model_validate(row.value) if row else AnalyticsParameters()
        except ValidationError:
            raise ApiError(503,'ANALYTICS_SETTINGS_INVALID','Параметри аналітики у БД потребують виправлення адміністратором.') from None
        return AnalyticsSettingsRead(version=row.version if row else 0,source='farm' if row else 'default',parameters=params)

    def put_settings(self,payload):
        self.admin()
        row=self.setting_row();version=row.version if row else 0
        if payload.expected_version!=version:
            raise ApiError(409,'VERSION_CONFLICT','Параметри вже змінено.',{'current_version':version})
        if row is None:
            row=SystemSetting(scope='farm',farm_id=self.access.farm_id,key=SETTING_KEY,version=1,
                              value=payload.parameters.model_dump(mode='json'),changed_by=self.access.user_id)
            self.session.add(row)
        else:
            row.value=payload.parameters.model_dump(mode='json');row.version+=1
            row.changed_by=self.access.user_id;row.updated_at=datetime.now(timezone.utc)
        self.session.flush()
        self.session.add(AuditEvent(farm_id=self.access.farm_id,actor_id=self.access.user_id,
            action='analytics.settings_update',target_type='system_setting',target_id=row.id,
            outcome='success',details={'version':row.version}))
        return self.settings()

    def create(self,payload):
        self.admin()
        if payload.as_of>datetime.now(timezone.utc):
            raise ApiError(422,'VALIDATION_ERROR','as_of не може бути у майбутньому.')
        pasture,water=self.repo.target(payload.object_type,payload.object_id)
        policy=self.settings()
        farm=self.session.get(Farm,self.access.farm_id,populate_existing=True)
        rows,latest,observed=self.repo.samples(pasture,water,payload.metric_code,payload.as_of,farm.sync_revision)
        run=AnalysisRun(farm_id=farm.id,requested_by=self.access.user_id,pasture_id=pasture,water_point_id=water,
            metric_code=payload.metric_code,as_of=payload.as_of,watermark=farm.sync_revision,
            settings_version=policy.version,parameters=policy.parameters.model_dump(mode='json'),algorithm_version=ALGORITHM)
        self.session.add(run);self.session.flush()
        for period,hours in [('daily',24),('weekly',168)]:
            values=calculate(rows,latest,observed,as_of=payload.as_of,hours=hours,
                rule=policy.parameters.thresholds[payload.metric_code],max_age_minutes=policy.parameters.max_age_minutes)
            self.session.add(AnalysisFinding(farm_id=farm.id,run_id=run.id,period=period,**values))
        self.session.add(AuditEvent(farm_id=farm.id,actor_id=self.access.user_id,action='analytics.run_create',
            target_type='analysis_run',target_id=run.id,outcome='success',details={'algorithm':ALGORITHM}))
        self.session.flush()
        return self.read(run.id)

    @staticmethod
    def summary(run):
        return AnalyticsRunSummary(id=run.id,farm_id=run.farm_id,
            object_type='water_point' if run.water_point_id else 'pasture',object_id=run.water_point_id or run.pasture_id,
            metric_code=run.metric_code,as_of=run.as_of,watermark=str(run.watermark),settings_version=run.settings_version,
            algorithm_version=run.algorithm_version,created_at=run.created_at)

    def read(self,run_id):
        run=self.session.scalar(select(AnalysisRun).where(AnalysisRun.farm_id==self.access.farm_id,AnalysisRun.id==run_id))
        if run is None: raise ApiError(404,'NOT_FOUND','Результат аналізу не знайдено.')
        findings=self.session.scalars(select(AnalysisFinding).where(AnalysisFinding.farm_id==self.access.farm_id,
            AnalysisFinding.run_id==run.id).order_by(AnalysisFinding.period)).all()
        return AnalyticsRunRead(**self.summary(run).model_dump(),parameters=run.parameters,
            findings=[AnalyticsFindingRead(**{k:getattr(row,k) for k in AnalyticsFindingRead.model_fields}) for row in findings])

    def page(self,settings,limit,cursor):
        context={'resource':'lab3.analysis_runs','farm_id':str(self.access.farm_id),'user_id':str(self.access.user_id),'limit':limit}
        statement=select(AnalysisRun).where(AnalysisRun.farm_id==self.access.farm_id)
        if cursor:
            _,position=CursorCodec(settings).decode(cursor,context)
            try:
                if len(position)!=2 or not all(isinstance(v,str) for v in position): raise ValueError()
                stamp=datetime.fromisoformat(position[0]);uid=UUID(position[1])
                if stamp.tzinfo is None: raise ValueError()
            except (ValueError,TypeError):
                raise ApiError(400,'INVALID_CURSOR','Некоректна позиція курсора.') from None
            statement=statement.where(tuple_(AnalysisRun.created_at,AnalysisRun.id)>(stamp,uid))
        rows=self.session.scalars(statement.order_by(AnalysisRun.created_at,AnalysisRun.id).limit(limit+1)).all()
        shown=rows[:limit]
        next_cursor=CursorCodec(settings).encode(context,[shown[-1].created_at.isoformat(),str(shown[-1].id)]) if len(rows)>limit else None
        return {'items':[self.summary(r) for r in shown],'next_cursor':next_cursor}
