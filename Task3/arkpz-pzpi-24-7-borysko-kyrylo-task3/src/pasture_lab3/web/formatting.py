"""Лише представлення: без SQL, зміни DTO, часових міток або бізнес-оцінок."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from jinja2 import pass_context, Undefined

UNITS={'water_level_pct':'%', 'soil_moisture_pct':'%', 'air_temperature_c':'°C'}
REASONS={'STALE':'Застарілі дані','NO_DATA':'Немає придатних даних','BELOW_MINIMUM':'Значення нижче мінімуму',
         'ABOVE_MAXIMUM':'Значення вище максимуму','ADVERSE_TREND':'Підтверджена несприятлива тенденція',
         'UNRESOLVED_ISSUE':'Невирішені проблеми'}
TRENDS={'UP':'Зростання','DOWN':'Спадання','FLAT':'Без істотних змін','INSUFFICIENT_DATA':'Недостатньо даних'}


def number(value, places=2):
    if value is None or isinstance(value,(Undefined,bool)): return '—'
    try:
        original=Decimal(str(value))
        if not original.is_finite(): return '—'
        with localcontext() as ctx:
            ctx.prec=max(28,len(original.as_tuple().digits)+abs(original.adjusted())+places+4)
            rounded=original.quantize(Decimal(1).scaleb(-places),rounding=ROUND_HALF_UP)
        if rounded==0: rounded=abs(rounded)
        return f'{rounded:,.{places}f}'.replace(',','\u00a0').replace('.',',')
    except (ValueError,InvalidOperation,TypeError): return '—'


def measurement(value, metric):
    shown=number(value)
    return shown+' '+UNITS.get(metric,'') if shown!='—' else 'Немає даних'


def field(value,key,default=None):
    return value.get(key,default) if isinstance(value,dict) else getattr(value,key,default)


def farm_zone(context):
    name=field(context.get('farm'),'timezone','UTC') or 'UTC'
    try: return ZoneInfo(name)
    except (ZoneInfoNotFoundError,ValueError,TypeError): return timezone.utc


@pass_context
def localtime(context,value):
    if value is None or isinstance(value,Undefined) or value=='': return '—'
    try:
        at=datetime.fromisoformat(value.strip().replace('Z','+00:00')) if isinstance(value,str) else value
        if not isinstance(at,datetime): return '—'
        if at.tzinfo is None: at=at.replace(tzinfo=timezone.utc)
        at=at.astimezone(farm_zone(context))
        offset=at.strftime('%z'); offset='UTC'+offset[:3]+':'+offset[3:]
        return at.strftime('%d.%m.%Y, %H:%M')+' ('+offset+')'
    except (ValueError,TypeError,OverflowError): return '—'


def known_names(context):
    result={}
    rows=[context.get('farm'),context.get('user')]
    for key in ['pastures','water','stations','issues','inspections','items']:
        values=context.get(key)
        if isinstance(values,(list,tuple)): rows.extend(values)
    plan=context.get('plan')
    if plan:
        for item in field(plan,'items',[]):
            snapshot=field(item,'object_snapshot',{})
            if snapshot.get('id'): result[str(snapshot['id'])]=snapshot.get('name') or 'Об’єкт плану'
    for row in rows:
        if row is None: continue
        nested=field(row,'station')
        if nested is not None: row=nested
        uid=field(row,'id') or field(row,'user_id')
        name=field(row,'name') or field(row,'display_name') or field(row,'title') or field(row,'code')
        if uid and name: result[str(uid)]=name
    return result


@pass_context
def object_label(context,value,fallback='Об’єкт'):
    return known_names(context).get(str(value),fallback) if value is not None else '—'


@pass_context
def supplement_label(context,item,llm):
    for ref in field(llm,'reference_items',[]):
        if str(field(ref,'item_id'))==str(field(item,'item_id')):
            return known_names(context).get(str(field(ref,'object_id')),'Об’єкт плану')
    return 'Об’єкт плану'


def plan_warnings(item):
    labels=[]
    for reason in field(item,'reasons',[]):
        if reason.get('code') in {'STALE','NO_DATA'}:
            label=REASONS[reason['code']]
            if label not in labels: labels.append(label)
    for source in field(item,'evidence',{}).get('analysis',{}).values():
        for finding in source.get('findings',{}).values():
            if finding.get('trend')=='INSUFFICIENT_DATA' and 'Недостатньо даних для тенденції' not in labels:
                labels.append('Недостатньо даних для тенденції')
            if finding.get('excluded_count',0) and 'Є відхилені вимірювання' not in labels:
                labels.append('Є відхилені вимірювання')
    return labels


def map_markers(rows):
    """Копія view-даних: координати/імена/групування не змінюються."""
    pattern=re.compile(r'(Рівень води|Вологість ґрунту|Температура повітря), (%|°C): (-?\d+(?:\.\d+)?|немає даних)')
    def replace(match):
        return match[1]+': '+(number(match[3])+' '+match[2] if match[3]!='немає даних' else 'Немає даних')
    return [{**row,'info':pattern.sub(replace,row['info']) if row['kind']=='Станція' else row['info']} for row in rows]


def install(env):
    env.filters.update(uk_number=number,measurement=measurement,localtime=localtime,map_presentation=map_markers)
    env.globals.update(object_label=object_label,supplement_label=supplement_label,plan_warnings=plan_warnings,
                       reason_labels=REASONS,trend_labels=TRENDS,metric_units=UNITS)
