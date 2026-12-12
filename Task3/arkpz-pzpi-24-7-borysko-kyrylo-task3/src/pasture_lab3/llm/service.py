"""Коротка reservation → провайдер БЕЗ Session → коротка finalization/read."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
from types import SimpleNamespace

from pydantic import ValidationError
from sqlalchemy import select, func
from pasture_db.api_errors import ApiError
from pasture_db.repositories import lock_farm
from pasture_db.services import IdentityService, require_admin
from ..dependencies import current_user
from ..models import AuditEvent
from ..planning.models import InspectionPlan, InspectionPlanItem
from .models import LLMGeneration
from .context import VERSION, build_context, encoded, fallback, validate_reply
from .providers import ProviderFailure, ProviderReply, MAX_RESPONSE_BYTES
from .schemas import GenerationRead


def authorize(session, settings, token, farm_id, *, write=False):
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=settings)))
    user = current_user(request, session, token)
    access = IdentityService(session, settings).membership(farm_id, user.id, write=write)
    if write:
        require_admin(access)
    return access


def terminal(row, context, code, reply=None):
    row.status = 'succeeded' if code == 'OK' else 'fallback'
    row.result = (reply if reply is not None else fallback(context)).model_dump(mode='json')
    row.validation = {'passed': code == 'OK', 'code': code}
    row.completed_at = datetime.now(timezone.utc)


class LLMService:
    def __init__(self, database, settings, config, provider, *, authorizer=None):
        self.database, self.settings, self.config, self.provider = database, settings, config, provider
        self.authorizer = authorizer or authorize

    @staticmethod
    def output(row):
        return GenerationRead(**{field: getattr(row, field) for field in GenerationRead.model_fields})

    def expire(self, session, farm_id, plan_id, now):
        pending = session.scalar(select(LLMGeneration).where(LLMGeneration.farm_id == farm_id,
            LLMGeneration.plan_id == plan_id, LLMGeneration.status == 'pending'))
        if pending is not None and pending.expires_at <= now:
            terminal(pending, pending.context, 'LEASE_EXPIRED')
            self.audit(session, pending)
            session.flush()  # Звільнити partial UNIQUE до наступної reservation.

    @staticmethod
    def audit(session, row):
        session.add(AuditEvent(farm_id=row.farm_id, actor_id=row.requested_by, action='llm.generation_complete',
            target_type='llm_generation', target_id=row.id, outcome='success',
            details={'status': row.status, 'code': row.validation['code'], 'provider': row.provider}))

    def reserve(self, farm_id, plan_id, payload, token):
        with self.database.sessions.begin() as session:
            access = self.authorizer(session, self.settings, token, farm_id, write=True)
            plan = session.get(InspectionPlan, (farm_id, plan_id))
            if plan is None:
                raise ApiError(404, 'NOT_FOUND', 'План не знайдено.')
            digest = hashlib.sha256(encoded(payload.model_dump(mode='json'))).hexdigest()
            now = datetime.now(timezone.utc)
            self.expire(session, farm_id, plan_id, now)
            row = session.get(LLMGeneration, (farm_id, payload.id))
            if row is not None:
                if row.plan_id != plan_id or row.request_hash != digest or row.requested_by != access.user_id:
                    raise ApiError(409, 'IDEMPOTENCY_CONFLICT', 'UUID генерації вже використано для іншого запиту.')
                return self.output(row), None, False
            active = session.scalar(select(LLMGeneration.id).where(LLMGeneration.farm_id == farm_id,
                LLMGeneration.plan_id == plan_id, LLMGeneration.status == 'pending'))
            if active:
                raise ApiError(409, 'GENERATION_IN_PROGRESS', 'Для плану вже виконується генерація.')
            recent = select(LLMGeneration).where(LLMGeneration.farm_id == farm_id,
                LLMGeneration.created_at >= now-timedelta(hours=1))
            farm_count = session.scalar(select(func.count()).select_from(recent.subquery()))
            plan_count = session.scalar(select(func.count()).select_from(recent.where(LLMGeneration.plan_id == plan_id).subquery()))
            latest = session.scalar(select(func.max(LLMGeneration.created_at)).where(
                LLMGeneration.farm_id == farm_id, LLMGeneration.plan_id == plan_id))
            config = self.config
            if (farm_count >= config.farm_hourly_limit or plan_count >= config.plan_hourly_limit or
                    (latest is not None and now-latest < timedelta(seconds=config.min_interval_seconds))):
                raise ApiError(429, 'LLM_RATE_LIMIT', 'Ліміт генерацій вичерпано; повторіть пізніше з тим самим UUID для читання результату.')
            items = session.scalars(select(InspectionPlanItem).where(InspectionPlanItem.farm_id == farm_id,
                InspectionPlanItem.plan_id == plan_id).order_by(InspectionPlanItem.rank)).all()
            try:
                context = build_context(plan, items, payload.language)
                fallback(context)  # Перевірити можливість безпечного fallback ДО мережі.
            except (ValueError, KeyError, TypeError):
                raise ApiError(409, 'SOURCE_PLAN_INVALID', 'Збережений план потребує перевірки.') from None
            content = encoded(context)
            provider = self.provider
            row = LLMGeneration(farm_id=farm_id, id=payload.id, plan_id=plan_id, requested_by=access.user_id,
                request_hash=digest, language=payload.language,
                provider=provider.name if provider else 'disabled', model=provider.model if provider else 'not-used',
                status='pending', context_version=VERSION, context_hash=hashlib.sha256(content).hexdigest(),
                context=context if len(content) <= config.context_bytes else None,
                reference_items=[item['reference'] for item in context['items']],
                validation={'passed': False, 'code': 'PENDING'}, created_at=now,
                expires_at=now+timedelta(seconds=3*config.timeout_seconds+30))
            code = None
            if len(content) > config.context_bytes:
                code = 'CONTEXT_TOO_LARGE'
            elif config.provider == 'disabled' or provider is None:
                code = 'LLM_DISABLED'
            elif provider.external and not config.api_key.get_secret_value():
                code = 'MISSING_KEY'
            elif provider.external and (not config.allow_external or not payload.allow_external):
                code = 'EXTERNAL_NOT_AUTHORIZED'
            if code:
                terminal(row, context, code)
                self.audit(session, row)
            session.add(row)
            session.flush()
            return self.output(row), context if row.status == 'pending' else None, True

    def generate(self, farm_id, plan_id, payload, token):
        reserved, context, created = self.reserve(farm_id, plan_id, payload, token)
        if context is None:
            return reserved, 202 if reserved.status == 'pending' else 201 if created else 200
        # reserve() вже закрила й закомітила Session. Провайдер отримує лише копію JSON.
        response_model = None
        diagnostics = {}
        try:
            raw = self.provider.generate(deepcopy(context))
            if isinstance(raw, ProviderReply):
                response_model = raw.response_model
                diagnostics = raw.diagnostics
            if len(encoded(raw)) > MAX_RESPONSE_BYTES:
                raise ProviderFailure('PROVIDER_RESPONSE_TOO_LARGE')
            reply, code = validate_reply(raw, context), 'OK'
        except ProviderFailure as error:
            diagnostics = error.diagnostics
            response_model = error.response_model
            safe = {'PROVIDER_ERROR', 'PROVIDER_TIMEOUT', 'PROVIDER_RESPONSE_TOO_LARGE',
                    'PROVIDER_INVALID_RESPONSE', 'EXTERNAL_DISABLED'}
            code, reply = error.code if error.code in safe else 'PROVIDER_ERROR', None
        except ValidationError:
            code, reply = 'SCHEMA_INVALID', None
        except ValueError as error:
            allowed = {'LANGUAGE_OR_COVERAGE', 'ITEM_ORDER_OR_ID', 'EVIDENCE_MISMATCH',
                       'UNSUPPORTED_CLAIM', 'UNSUPPORTED_ACTION', 'WARNINGS_MISMATCH'}
            code, reply = str(error) if str(error) in allowed else 'INVALID_RESPONSE', None
        except Exception:
            code, reply = 'PROVIDER_ERROR', None
        # Внутрішнє завершення власної reservation; не нова користувацька команда.
        with self.database.sessions.begin() as session:
            lock_farm(session, farm_id)
            row = session.get(LLMGeneration, (farm_id, payload.id))
            if row.status == 'pending':
                if row.expires_at <= datetime.now(timezone.utc):
                    code, reply = 'LEASE_EXPIRED', None
                terminal(row, context, code, reply)
                if diagnostics:
                    row.validation = {**row.validation, 'provider_diagnostics': diagnostics}
                if response_model:
                    row.validation = {**row.validation, 'requested_model': row.model, 'response_model': response_model}
                    row.model = response_model
                self.audit(session, row)
        # Повторна авторизація: відкликаний під час очікування токен не отримає результату.
        return self.read(farm_id, plan_id, payload.id, token), 201

    def read(self, farm_id, plan_id, generation_id, token):
        with self.database.sessions.begin() as session:
            self.authorizer(session, self.settings, token, farm_id)
            row = session.get(LLMGeneration, (farm_id, generation_id))
            if row is None or row.plan_id != plan_id:
                raise ApiError(404, 'NOT_FOUND', 'Доповнення не знайдено.')
            if row.status == 'pending' and row.expires_at <= datetime.now(timezone.utc):
                lock_farm(session, farm_id)
                session.refresh(row)
                self.expire(session, farm_id, plan_id, datetime.now(timezone.utc))
            return self.output(row)
