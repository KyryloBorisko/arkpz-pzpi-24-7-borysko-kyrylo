"""Farm lock, валідація аналізів, ідемпотентність, знімки та одна транзакція."""
from datetime import datetime, timezone
import hashlib
import json
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select, tuple_
from pasture_db.api_errors import ApiError
from pasture_db.models import Farm, Pasture, WaterPoint
from pasture_db.security import CursorCodec
from ..models import SystemSetting, AuditEvent
from ..analytics.service import AnalyticsService
from ..analytics.models import AnalysisRun, AnalysisFinding
from ..analytics.calculations import ALGORITHM as ANALYSIS_ALGORITHM
from ..analytics.schemas import METRICS, AnalyticsFindingRead
from .models import InspectionPlan, InspectionPlanItem
from .schemas import PlanningParameters, PlanningSettingsRead, PlanSummary, PlanRead, PlanItemRead
from .calculations import ALGORITHM, score_object
from .repository import unresolved_issues

SETTING_KEY = 'planning.parameters.v1'
RUN_COLUMNS = {'water_level_pct': 'water_analysis_run_id', 'soil_moisture_pct': 'soil_analysis_run_id',
               'air_temperature_c': 'temperature_analysis_run_id'}


class PlanningService:
    def __init__(self, session, access):
        self.session, self.access = session, access
        self.analytics = AnalyticsService(session, access)

    def setting_row(self):
        return self.session.scalar(select(SystemSetting).where(SystemSetting.scope == 'farm',
            SystemSetting.farm_id == self.access.farm_id, SystemSetting.key == SETTING_KEY))

    def settings(self):
        row = self.setting_row()
        try:
            parameters = PlanningParameters.model_validate(row.value) if row else PlanningParameters()
        except ValidationError:
            raise ApiError(503, 'PLANNING_SETTINGS_INVALID', 'Параметри балів у БД потребують виправлення.') from None
        return PlanningSettingsRead(version=row.version if row else 0, source='farm' if row else 'default', parameters=parameters)

    def put_settings(self, payload):
        self.analytics.admin()
        row = self.setting_row()
        version = row.version if row else 0
        if payload.expected_version != version:
            raise ApiError(409, 'VERSION_CONFLICT', 'Параметри балів уже змінено.', {'current_version': version})
        if row is None:
            row = SystemSetting(scope='farm', farm_id=self.access.farm_id, key=SETTING_KEY, version=1,
                                value=payload.parameters.model_dump(mode='json'), changed_by=self.access.user_id)
            self.session.add(row)
        else:
            row.value = payload.parameters.model_dump(mode='json')
            row.version += 1
            row.changed_by = self.access.user_id
            row.updated_at = datetime.now(timezone.utc)
        self.session.flush()
        self.audit('planning.settings_update', 'system_setting', row.id, {'version': row.version})
        return self.settings()

    def audit(self, action, kind, target_id, details):
        self.session.add(AuditEvent(farm_id=self.access.farm_id, actor_id=self.access.user_id,
            action=action, target_type=kind, target_id=target_id, outcome='success', details=details))

    def sources(self, payload, watermark):
        runs = self.session.scalars(select(AnalysisRun).where(AnalysisRun.farm_id == self.access.farm_id,
            AnalysisRun.id.in_(payload.analysis_run_ids))).all()
        if len(runs) != len(payload.analysis_run_ids):
            raise ApiError(404, 'NOT_FOUND', 'Один або кілька аналізів недоступні.')
        current = self.analytics.settings()
        grouped = {}
        for run in runs:
            if (run.as_of != payload.as_of or run.watermark != watermark or
                    run.settings_version != current.version or run.parameters != current.parameters.model_dump(mode='json') or
                    run.algorithm_version != ANALYSIS_ALGORITHM):
                raise ApiError(409, 'ANALYSIS_OUTDATED', 'Потрібні аналізи з однаковим as_of, поточною ревізією й параметрами.')
            key = run.pasture_id, run.water_point_id
            metrics = grouped.setdefault(key, {})
            if run.metric_code in metrics:
                raise ApiError(409, 'AMBIGUOUS_ANALYSIS', 'Для об’єкта потрібен рівно один аналіз кожної величини.')
            metrics[run.metric_code] = run
        if not grouped or len(grouped) > 50 or any(set(metrics) != METRICS for metrics in grouped.values()):
            raise ApiError(409, 'ANALYSIS_INCOMPLETE', 'Потрібні три аналізи кожного з не більш ніж 50 об’єктів.')
        findings = self.session.scalars(select(AnalysisFinding).where(AnalysisFinding.farm_id == self.access.farm_id,
            AnalysisFinding.run_id.in_(payload.analysis_run_ids))).all()
        by_run = {}
        for finding in findings:
            data = AnalyticsFindingRead(**{field: getattr(finding, field)
                for field in AnalyticsFindingRead.model_fields}).model_dump(mode='json')
            data['id'] = str(finding.id)
            by_run.setdefault(finding.run_id, {})[finding.period] = data
        result = {}
        for key, metrics in grouped.items():
            result[key] = {}
            for metric, run in metrics.items():
                periods = by_run.get(run.id, {})
                if set(periods) != {'daily', 'weekly'} or periods['daily']['state'] != periods['weekly']['state']:
                    raise ApiError(409, 'ANALYSIS_INCOMPLETE', 'Аналіз не містить узгоджених добового й тижневого результатів.')
                result[key][metric] = dict(id=str(run.id), findings=periods, parameters=run.parameters,
                                           settings_version=run.settings_version, algorithm_version=run.algorithm_version)
        return result

    def create(self, payload):
        self.analytics.admin()  # Серіалізація повторів, конфігурації та штатних записів Task2.
        digest = hashlib.sha256(json.dumps(payload.model_dump(mode='json'), sort_keys=True,
                                separators=(',', ':')).encode()).hexdigest()
        existing = self.session.get(InspectionPlan, (self.access.farm_id, payload.id))
        if existing:
            if existing.request_hash != digest or existing.requested_by != self.access.user_id:
                raise ApiError(409, 'IDEMPOTENCY_CONFLICT', 'UUID плану вже використано для іншого запиту.')
            return self.read(existing.id), False
        if payload.as_of > datetime.now(timezone.utc):
            raise ApiError(422, 'VALIDATION_ERROR', 'as_of не може бути у майбутньому.')
        policy = self.settings()
        if payload.expected_settings_version != policy.version:
            raise ApiError(409, 'VERSION_CONFLICT', 'Параметри балів уже змінено.', {'current_version': policy.version})
        farm = self.session.get(Farm, self.access.farm_id, populate_existing=True)
        sources = self.sources(payload, farm.sync_revision)
        issues_as_of = datetime.now(timezone.utc)
        problems = unresolved_issues(self.session, farm.id, sources, issues_as_of)
        candidates = []
        for (pasture, water), metrics in sources.items():
            model, target_id = (WaterPoint, water) if water else (Pasture, pasture)
            target = self.session.scalar(select(model).where(model.farm_id == farm.id, model.id == target_id))
            if target is None or target.archived_at is not None:
                raise ApiError(409, 'OBJECT_UNAVAILABLE', 'Об’єкт плану видалено або архівовано.')
            # Архівування батьківського пасовища також забороняє нові плани поїлки.
            parent = self.session.get(Pasture, pasture)
            if parent.archived_at is not None:
                raise ApiError(409, 'OBJECT_UNAVAILABLE', 'Батьківське пасовище архівовано.')
            try:
                score = score_object(metrics, problems[pasture, water], policy.parameters)
            except ValueError:
                raise ApiError(409, 'ANALYSIS_INCOMPLETE', 'Причина WARNING відсутня.') from None
            values = dict(pasture_id=pasture, water_point_id=water,
                object_snapshot={'id': str(target_id), 'type': 'water_point' if water else 'pasture',
                                 'name': target.name, 'code': target.code},
                evidence={'analysis': metrics, 'issues': problems[pasture, water]},
                **{RUN_COLUMNS[metric]: UUID(source['id']) for metric, source in metrics.items()}, **score)
            candidates.append(values)
        candidates.sort(key=lambda row: (-row['score'], row['object_snapshot']['type'],
                                        UUID(row['object_snapshot']['id']).int))
        plan = InspectionPlan(farm_id=farm.id, id=payload.id, requested_by=self.access.user_id,
            request_hash=digest, as_of=payload.as_of, issues_as_of=issues_as_of, watermark=farm.sync_revision,
            settings_version=policy.version, parameters=policy.parameters.model_dump(mode='json'), algorithm_version=ALGORITHM)
        self.session.add(plan)
        self.session.flush()
        for rank, values in enumerate(candidates, 1):
            self.session.add(InspectionPlanItem(farm_id=farm.id, plan_id=plan.id, rank=rank, **values))
        self.audit('planning.plan_create', 'inspection_plan', plan.id, {'algorithm': ALGORITHM, 'objects': len(candidates)})
        self.session.flush()
        return self.read(plan.id), True

    @staticmethod
    def summary(plan):
        return PlanSummary(**{k: getattr(plan, k) for k in PlanSummary.model_fields if k != 'watermark'},
                           watermark=str(plan.watermark))

    def read(self, plan_id):
        plan = self.session.get(InspectionPlan, (self.access.farm_id, plan_id))
        if plan is None:
            raise ApiError(404, 'NOT_FOUND', 'План не знайдено.')
        items = self.session.scalars(select(InspectionPlanItem).where(InspectionPlanItem.farm_id == self.access.farm_id,
            InspectionPlanItem.plan_id == plan.id).order_by(InspectionPlanItem.rank)).all()
        result = []
        for item in items:
            values = {k: getattr(item, k) for k in PlanItemRead.model_fields if k not in {'object_type', 'object_id'}}
            result.append(PlanItemRead(**values, object_type='water_point' if item.water_point_id else 'pasture',
                                      object_id=item.water_point_id or item.pasture_id))
        return PlanRead(**self.summary(plan).model_dump(), parameters=plan.parameters, items=result)

    def page(self, settings, limit, cursor):
        context = dict(resource='lab3.inspection_plans', farm_id=str(self.access.farm_id),
                       user_id=str(self.access.user_id), limit=limit)
        statement = select(InspectionPlan).where(InspectionPlan.farm_id == self.access.farm_id)
        if cursor:
            _, position = CursorCodec(settings).decode(cursor, context)
            try:
                if len(position) != 2 or not all(isinstance(v, str) for v in position):
                    raise ValueError()
                stamp, uid = datetime.fromisoformat(position[0]), UUID(position[1])
                if stamp.tzinfo is None:
                    raise ValueError()
            except (ValueError, TypeError):
                raise ApiError(400, 'INVALID_CURSOR', 'Некоректна позиція курсора.') from None
            statement = statement.where(tuple_(InspectionPlan.created_at, InspectionPlan.id) > (stamp, uid))
        rows = self.session.scalars(statement.order_by(InspectionPlan.created_at, InspectionPlan.id).limit(limit + 1)).all()
        shown = rows[:limit]
        token = CursorCodec(settings).encode(context, [shown[-1].created_at.isoformat(), str(shown[-1].id)]) if len(rows) > limit else None
        return dict(items=[self.summary(row) for row in shown], next_cursor=token)
