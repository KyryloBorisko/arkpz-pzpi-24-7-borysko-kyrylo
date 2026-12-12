"""Allowlist контексту й точна перевірка grounding; користувацькі тексти не передаються."""
import json
from uuid import UUID
from .schemas import LLMReply
from ..planning.calculations import ACTIONS

VERSION = 'plan-evidence-catalog-v1'
EN_ACTIONS = {
    'BELOW_MINIMUM': 'Check the reading below the configured limit on site.',
    'ABOVE_MAXIMUM': 'Check the reading above the configured limit on site.',
    'STALE': 'Check station connectivity, power and the actual object condition.',
    'NO_DATA': 'Inspect manually; check telemetry availability, time and quality.',
    'ADVERSE_TREND': 'Investigate the confirmed adverse trend.',
    'UNRESOLVED_ISSUE': 'Check unresolved issues and record the inspection outcome.',
    'QUALITY_EXCLUSIONS': 'Check sensor quality, station clock and placement.',
}
REGULAR = 'Продовжувати регулярний моніторинг об’єкта.'
STATE_TEXT = {
    'uk': {'NO_DATA': 'придатні дані відсутні', 'STALE': 'дані застарілі',
           'WARNING': 'свіже порогове відхилення', 'NORMAL': 'свіжі дані в межах порогів'},
    'en': {'NO_DATA': 'no usable data', 'STALE': 'data are stale',
           'WARNING': 'fresh threshold deviation', 'NORMAL': 'fresh data within thresholds'},
}


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def build_context(plan, items, language):
    context = dict(context_version=VERSION, plan_id=str(plan.id), language=language,
                   as_of=plan.as_of.isoformat(), issues_as_of=plan.issues_as_of.isoformat(), items=[])
    for item in items:
        proofs, metrics, warnings, phrases = set(), [], [], []
        for metric, source in sorted(item.evidence['analysis'].items()):
            proofs.add(source['id'])
            periods = source['findings']
            daily = periods['daily']
            latest = daily['evidence']['latest_usable']
            for period in periods.values():
                proofs.add(period['id'])
            measurement = None
            if latest:
                # Навмисно без station hardware UID, координат, підпису або transport token.
                measurement = {k: latest[k] for k in ('id', 'value', 'measured_at', 'received_at', 'quality', 'time_quality')}
                proofs.add(latest['id'])
            metrics.append(dict(metric_code=metric, state=daily['state'], latest_usable=measurement,
                daily_trend=daily['trend'], weekly_trend=periods['weekly']['trend'],
                usable_count=daily['usable_count'], excluded_count=daily['excluded_count']))
            phrases.append(metric + ': ' + STATE_TEXT[language][daily['state']])
            if daily['state'] in {'NO_DATA', 'STALE'}:
                warnings.append(metric + ': ' + STATE_TEXT[language][daily['state']])
            if any(p['trend'] == 'INSUFFICIENT_DATA' for p in periods.values()):
                warnings.append(metric + (': недостатньо даних для тенденції' if language == 'uk' else ': insufficient trend data'))
            if any(p['excluded_count'] for p in periods.values()):
                warnings.append(metric + (': непридатні точки виключено' if language == 'uk' else ': unusable samples excluded'))
        # Кількість усіх проблем збережена; для доказу бонусу достатньо перших 16 справжніх UUID.
        issues = sorted(item.evidence['issues'], key=lambda row: row['id'])
        proofs.update(issue['id'] for issue in issues[:16])
        prefix = 'Підстави перевірки: ' if language == 'uk' else 'Inspection evidence: '
        explanation = prefix + '; '.join(phrases) + '.'
        if issues:
            explanation += ' Є нерозв’язані проблеми.' if language == 'uk' else ' Unresolved issues exist.'
        warnings.append('Оцінка телеметрії є знімком на as_of.' if language == 'uk' else 'Telemetry assessment is a snapshot at as_of.')
        if language == 'uk':
            actions = list(item.recommended_actions)
            permitted = set(ACTIONS.values()) | {REGULAR}
            if not set(actions) <= permitted:
                raise ValueError('Невідома рекомендація у вихідному плані')
            extras = ['Задокументувати результати ручної перевірки.', 'Порівняти показники з ручним вимірюванням.']
        else:
            translations = {value: EN_ACTIONS[key] for key, value in ACTIONS.items()}
            translations[REGULAR] = 'Continue regular monitoring of the object.'
            actions = [translations[value] for value in item.recommended_actions]
            extras = ['Document the manual inspection results.', 'Compare the readings with a manual measurement.']
        reference = dict(item_id=str(item.id), object_id=str(item.water_point_id or item.pasture_id),
                         object_type='water_point' if item.water_point_id else 'pasture', rank=item.rank,
                         score=item.score, priority=item.priority)
        context['items'].append(dict(reference=reference, metrics=metrics, unresolved_issue_count=len(issues),
            evidence_ids=sorted(proofs), allowed_explanations=[explanation], required_actions=sorted(actions),
            allowed_actions=sorted(set(actions + extras)), required_warnings=sorted(warnings)))
    return context


def fallback(context):
    return LLMReply(language=context['language'], items=[dict(item_id=item['reference']['item_id'],
        explanation=item['allowed_explanations'][0], recommended_actions=item['required_actions'],
        evidence_ids=item['evidence_ids'], warnings=item['required_warnings']) for item in context['items']])


def validate_reply(raw, context):
    reply = LLMReply.model_validate(raw)
    if reply.language != context['language'] or len(reply.items) != len(context['items']):
        raise ValueError('LANGUAGE_OR_COVERAGE')
    for output, source in zip(reply.items, context['items']):
        if str(output.item_id) != source['reference']['item_id']:
            raise ValueError('ITEM_ORDER_OR_ID')
        ids = [str(uid) for uid in output.evidence_ids]
        if len(ids) != len(set(ids)) or set(ids) != set(source['evidence_ids']):
            raise ValueError('EVIDENCE_MISMATCH')
        if output.explanation not in source['allowed_explanations']:
            raise ValueError('UNSUPPORTED_CLAIM')
        actions = output.recommended_actions
        if (len(actions) != len(set(actions)) or not set(source['required_actions']) <= set(actions)
                or not set(actions) <= set(source['allowed_actions'])):
            raise ValueError('UNSUPPORTED_ACTION')
        if len(output.warnings) != len(set(output.warnings)) or set(output.warnings) != set(source['required_warnings']):
            raise ValueError('WARNINGS_MISMATCH')
    return reply
