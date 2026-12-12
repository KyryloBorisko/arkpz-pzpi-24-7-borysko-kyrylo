"""Чисті правила; лише надані справжні findings/проблеми, без SQL або часу ОС."""

ALGORITHM = 'max-base-confirmed-trend-v1'
METRIC_FIELDS = {
    'water_level_pct': 'water_level_score',
    'soil_moisture_pct': 'soil_moisture_score',
    'air_temperature_c': 'air_temperature_score',
}
ACTIONS = {
    'BELOW_MINIMUM': 'Перевірити показник нижче налаштованої межі на місці.',
    'ABOVE_MAXIMUM': 'Перевірити показник вище налаштованої межі на місці.',
    'STALE': 'Перевірити зв’язок, живлення станції та актуальний стан об’єкта.',
    'NO_DATA': 'Виконати ручний огляд; перевірити наявність, час і якість телеметрії.',
    'ADVERSE_TREND': 'Перевірити причину підтвердженої несприятливої тенденції.',
    'UNRESOLVED_ISSUE': 'Перевірити нерозв’язані проблеми та зафіксувати результат огляду.',
    'QUALITY_EXCLUSIONS': 'Перевірити якість датчика, годинник і розміщення станції.',
}


def priority(score):
    if score == 0:
        return 'NONE'
    if score < 30:
        return 'LOW'
    if score < 60:
        return 'MEDIUM'
    if score < 80:
        return 'HIGH'
    return 'CRITICAL'


def score_object(sources, issues, parameters):
    """sources[metric] = знімок run із daily/weekly та справжніми ID findings."""
    reasons, actions, candidates, adverse = [], set(), [], []
    for metric, source in sorted(sources.items()):
        periods = source['findings']
        daily, weekly = periods['daily'], periods['weekly']
        state = daily['state']
        code, weight = None, 0
        if state in {'STALE', 'NO_DATA'}:
            code = state
            weight = parameters.stale_score if state == 'STALE' else parameters.no_data_score
        elif state == 'WARNING':
            code = next((c for c in daily['reason_codes'] if c in {'BELOW_MINIMUM', 'ABOVE_MAXIMUM'}), None)
            if code is None:
                raise ValueError('WARNING без порогової причини')
            weight = getattr(parameters, METRIC_FIELDS[metric])
        if code:
            candidates.append(weight)
            reasons.append({'factor': 'base', 'code': code, 'candidate_score': weight,
                            'metric_code': metric, 'analysis_run_id': source['id'],
                            'finding_id': daily['id']})
            actions.add(ACTIONS[code])
        # STALE/NO_DATA ніколи не отримують пороговий бал чи бонус тенденції.
        rule = source['parameters']['thresholds'][metric]
        adverse_directions = set()
        if rule['minimum'] is not None:
            adverse_directions.add('DOWN')
        if rule['maximum'] is not None:
            adverse_directions.add('UP')
        if (state in {'NORMAL', 'WARNING'} and daily['trend'] == weekly['trend'] and
                daily['trend'] in adverse_directions and
                all(p['usable_count'] >= 3 for p in (daily, weekly))):
            adverse.append({'metric_code': metric, 'analysis_run_id': source['id'],
                            'finding_ids': [daily['id'], weekly['id']]})
        if any(p['excluded_count'] for p in periods.values()):
            actions.add(ACTIONS['QUALITY_EXCLUSIONS'])
    base = max(candidates, default=0)
    trend = parameters.trend_bonus if adverse else 0
    issue = parameters.issue_bonus if issues else 0
    if adverse:
        reasons.append({'factor': 'bonus', 'code': 'ADVERSE_TREND', 'score': trend, 'sources': adverse})
        actions.add(ACTIONS['ADVERSE_TREND'])
    if issues:
        reasons.append({'factor': 'bonus', 'code': 'UNRESOLVED_ISSUE', 'score': issue,
                        'issue_ids': sorted(i['id'] for i in issues)})
        actions.add(ACTIONS['UNRESOLVED_ISSUE'])
    score = min(100, max(0, base + trend + issue))
    return dict(base_score=base, trend_bonus=trend, issue_bonus=issue, score=score,
                priority=priority(score), reasons=reasons,
                recommended_actions=sorted(actions) or ['Продовжувати регулярний моніторинг об’єкта.'])
