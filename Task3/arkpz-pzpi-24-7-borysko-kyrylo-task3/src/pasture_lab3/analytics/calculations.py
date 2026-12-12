"""Чисті обчислення: Decimal, фіксований as_of, без часу ОС та SQL."""
from collections import Counter,defaultdict
from datetime import timedelta
from decimal import Decimal,ROUND_HALF_EVEN,localcontext

ALGORITHM='hourly-median-ols-v1'


def stamp(value):
    return value.isoformat().replace('+00:00','Z')


def rejection(row):
    if not row['placement_valid']: return 'INVALID_PLACEMENT_INTERVAL'
    if row['quality']!='valid': return 'SUSPECT_QUALITY'
    if row['time_quality']!='synced': return 'ESTIMATED_TIME'
    return None


def evidence(row):
    if row is None: return None
    return {k:(str(row[k]) if k in {'id','station_id','deployment_id','value'} else stamp(row[k]) if k in {'measured_at','received_at'} else row[k])
            for k in ['id','station_id','deployment_id','value','measured_at','received_at','quality','time_quality']}


def quant(value,places=6):
    return None if value is None else value.quantize(Decimal(1).scaleb(-places),rounding=ROUND_HALF_EVEN)


def calculate(rows,latest,observed,*,as_of,hours,rule,max_age_minutes):
    start=as_of-timedelta(hours=hours)
    selected=sorted((r for r in rows if start<=r['measured_at']<as_of),key=lambda r:(r['measured_at'],r['id'].int))
    accepted=[r for r in selected if rejection(r) is None]
    excluded=Counter(rejection(r) for r in selected if rejection(r) is not None)
    with localcontext() as ctx:
        ctx.prec=40
        values=[r['value'] for r in accepted]
        minimum=min(values) if values else None
        maximum=max(values) if values else None
        mean=sum(values,Decimal(0))/len(values) if values else None
        bins=defaultdict(list)
        for row in accepted:
            dt=row['measured_at']-start
            bins[(dt.days*86400+dt.seconds)//3600].append(row['value'])
        points=[]
        for hour,group in sorted(bins.items()):
            group=sorted(group);n=len(group)
            median=group[n//2] if n%2 else (group[n//2-1]+group[n//2])/2
            points.append((Decimal(hour),median))
        slope=delta=None;direction='INSUFFICIENT_DATA'
        if len(accepted)>=3 and len(points)>=3:
            n=Decimal(len(points));sx=sum(x for x,y in points);sy=sum(y for x,y in points)
            slope=(n*sum(x*y for x,y in points)-sx*sy)/(n*sum(x*x for x,y in points)-sx*sx)
            delta=slope*(points[-1][0]-points[0][0])
            direction='UP' if delta>rule.trend_epsilon else 'DOWN' if delta < -rule.trend_epsilon else 'FLAT'
        if latest is None:
            state='NO_DATA';reason='NO_MEASUREMENTS' if not observed else 'NO_USABLE_MEASUREMENTS'
        elif as_of-latest['measured_at']>timedelta(minutes=max_age_minutes):
            state='STALE';reason='LAST_USABLE_TOO_OLD'
        elif rule.minimum is not None and latest['value']<rule.minimum:
            state='WARNING';reason='BELOW_MINIMUM'
        elif rule.maximum is not None and latest['value']>rule.maximum:
            state='WARNING';reason='ABOVE_MAXIMUM'
        else:
            state='NORMAL';reason='WITHIN_THRESHOLDS'
        reasons=[reason]
        if direction=='INSUFFICIENT_DATA': reasons.append('TREND_INSUFFICIENT_DATA')
        reasons+=sorted(excluded)
        proofs={'latest_usable':evidence(latest),'hourly_bin_count':len(points),
                'exclusion_counts':dict(sorted(excluded.items())),
                'freshness_age_seconds':None if latest is None else str(quant(Decimal((as_of-latest['measured_at']).days*86400+(as_of-latest['measured_at']).seconds)+Decimal((as_of-latest['measured_at']).microseconds)/1000000)),
                'threshold':rule.model_dump(mode='json')}
        if accepted:
            proofs.update(minimum_measurement=evidence(min(accepted,key=lambda r:(r['value'],r['id'].int))),
                          maximum_measurement=evidence(max(accepted,key=lambda r:(r['value'],r['id'].int))),
                          first_measurement=evidence(accepted[0]),last_measurement=evidence(accepted[-1]))
        return dict(window_start=start,window_end=as_of,usable_count=len(values),excluded_count=len(selected)-len(values),
                    minimum=quant(minimum),maximum=quant(maximum),mean=quant(mean),slope_per_hour=quant(slope,9),
                    trend_delta=quant(delta,9),trend=direction,state=state,reason_codes=reasons,evidence=proofs)
