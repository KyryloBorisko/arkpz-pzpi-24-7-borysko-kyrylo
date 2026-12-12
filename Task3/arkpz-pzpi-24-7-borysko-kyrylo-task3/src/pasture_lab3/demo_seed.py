"""Довірений локальний B0: стабільні UUID, справжні підписи й сервісні результати.

Не HTTP-реєстрація: потрібні приватний доступ до Task3 PostgreSQL та чинний оператор.
Паролі не повертаються, приватні ключі симулятора живуть лише поза Git.
"""
import argparse
import base64
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
import getpass
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid5, NAMESPACE_URL

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, NoEncryption
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from pasture_db.database import Database
from pasture_db.models import Farm, User, FarmMembership, Pasture, WaterPoint, Station, StationDeployment, Inspection, Issue
from pasture_db.repositories import FarmRepository, lock_farm
from pasture_db.services import IdentityService, CatalogService, TelemetryService
from pasture_db.field_services import FieldService
from pasture_db.security import issue_user_token
from pasture_db.telemetry import canonical_measurement
from pasture_db import schemas as core, field_schemas as field
from pasture_db.api_errors import ApiError
from pasture_db.web_config import WebSettings
from .config import configured_url, require_lab3_url
from .core_reference import check_core
from .services import require_operator
from .models import SystemRoleAssignment
from .admin.access import Actor
from .admin.service import AdminService
from .admin.schemas import UserCreate, MembershipWrite, Versioned, StateWrite
from .analytics.service import AnalyticsService
from .analytics.schemas import AnalyticsRunRequest
from .planning.models import InspectionPlan
from .planning.service import PlanningService
from .planning.schemas import PlanRequest
from .operations.files import OpsConfig, directory, outside_repository, read_file, write_file, OperationError

class SeedError(ValueError):
    """Безпечне повідомлення конфлікту без credentials або SQL."""


NS=uuid5(NAMESPACE_URL,'pasture-lab3:green-meadow-demo:v1')
def demo_id(name): return uuid5(NS,name)
FARM_ID=demo_id('farm')
EMAILS={'admin':'admin@example.invalid','worker':'worker@example.invalid'}
METRICS=('water_level_pct','soil_moisture_pct','air_temperature_c')


def stamp(at): return at.astimezone(timezone.utc).isoformat().replace('+00:00','Z')


def state_file(session, root, anchor):
    path=directory(outside_repository(root))/'green-meadow-v1.json'
    if path.exists():
        state=json.loads(read_file(path,65536))
        if not isinstance(state,dict) or state.get('format')!='pasture-demo-v1' or state.get('farm_id')!=str(FARM_ID):
            raise SeedError('Приватний стан належить іншому сценарію.')
        if (not isinstance(state.get('keys'),list) or len(state['keys'])!=3
            or not all(isinstance(key,str) for key in state['keys']) or not isinstance(state.get('initial_at'),str)):
            raise SeedError('Структура приватного стану симулятора пошкоджена.')
        for key in state['keys']:
            Ed25519PrivateKey.from_private_bytes(base64.b64decode(key,validate=True))
        return state
    if session.scalar(select(Station.id).where(Station.id.in_([demo_id(f'station-{i}') for i in range(3)]))):
        raise SeedError('Приватний стан симулятора втрачено. Ключі наявних станцій не змінюються.')
    state=dict(format='pasture-demo-v1',farm_id=str(FARM_ID),initial_at=stamp(anchor),keys=[
        base64.b64encode(Ed25519PrivateKey.generate().private_bytes(Encoding.Raw,PrivateFormat.Raw,NoEncryption())).decode('ascii') for _ in range(3)])
    write_file(path,json.dumps(state).encode('utf-8'))
    return state


def actor(session, settings, uid):
    # Довірена локальна CLI, як існуючий bootstrap: не переданий браузером user_id.
    # Короткий токен потрібен наявному guard, не зберігається й не друкується.
    request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=settings)))
    return Actor(uid,request,issue_user_token(settings,uid))


def add_account(session, settings, operator, kind, passwords):
    user=session.scalar(select(User).where(User.email==EMAILS[kind]))
    if user is None:
        password=passwords.get(kind)
        if not password: raise SeedError('Для нового демонстраційного користувача потрібен локально введений пароль.')
        dto,_=AdminService(session,operator).create_user(UserCreate(id=demo_id('user-'+kind),email=EMAILS[kind],
            display_name='Адміністратор «Зелений луг»' if kind=='admin' else 'Працівник «Зелений луг»',password=password))
        user=session.get(User,dto.id)
    if not user.is_active: raise SeedError('Демонстраційна адреса вже має неактивний обліковий запис; його стан не змінено.')
    if user.id==operator.id: raise SeedError('Чинний оператор має збіг із демонстраційною адресою; самопідвищення членства заборонено.')
    system_role=session.get(SystemRoleAssignment,(user.id,'operator'))
    if system_role is not None and system_role.is_active:
        raise SeedError('Демонстраційна адреса вже має системні повноваження; сценарій не змінює та не маскує їх.')
    membership=session.get(FarmMembership,(FARM_ID,user.id))
    if membership is None:
        AdminService(session,operator).membership(FARM_ID,user.id,
            MembershipWrite(expected_version=0,role=kind if kind=='admin' else 'worker',is_active=True),global_scope=True)
    elif not membership.is_active or membership.role!=kind:
        raise SeedError('Демонстраційне членство вже змінене вручну; сценарій не переписує його.')
    return user


def existing_or_create(session, service, kind, spec):
    model={'pastures':Pasture,'water-points':WaterPoint,'stations':Station}[kind]
    row=session.get(model,spec.id)
    if row is not None:
        if row.farm_id!=FARM_ID or row.archived_at is not None:
            raise SeedError('Демонстраційний UUID зайнятий або об’єкт архівовано; зміни не застосовані.')
        return row
    service.create(kind,spec)
    return session.get(model,spec.id)


def run_seed(database,settings,operator_email,passwords,*,private_root,now=None):
    require_lab3_url(database.engine.url)
    now=now or datetime.now(timezone.utc)
    if now.tzinfo is None or now>datetime.now(timezone.utc): raise SeedError('Потрібен поточний або минулий UTC-час.')
    anchor=datetime.fromtimestamp(int(now.timestamp())//600*600,tz=timezone.utc)
    with database.sessions.begin() as session:
        session.execute(text('SELECT pg_advisory_xact_lock(73100301)'))
        op=session.scalar(select(User).where(User.email==operator_email.strip().lower()))
        if op is None: raise SeedError('Чинного системного оператора не знайдено.')
        require_operator(session,op.id)
        operator=actor(session,settings,op.id)
        other=session.scalar(select(Farm.id).where(Farm.name=='Зелений луг',Farm.id!=FARM_ID))
        if other is not None: raise SeedError('Господарство «Зелений луг» уже має інший UUID; дубль не створюється.')
        farm=session.get(Farm,FARM_ID)
        if farm is None: farm=FarmRepository(session).create(id=FARM_ID,name='Зелений луг')
        lock_farm(session,FARM_ID)
        state=state_file(session,private_root,anchor)
        initial=datetime.fromisoformat(state['initial_at'].replace('Z','+00:00'))
        if initial.tzinfo is None: raise SeedError('Початковий час приватного стану має містити UTC-пояс.')
        if anchor<initial: raise SeedError('Час системи повернувся назад відносно приватного стану демо.')
        admin=add_account(session,settings,operator,'admin',passwords)
        worker=add_account(session,settings,operator,'worker',passwords)
        access=IdentityService(session,settings).membership(FARM_ID,admin.id)
        admin_actor=actor(session,settings,admin.id)
        catalog=CatalogService(session,access)
        points=[('Північне пасовище','49.995000','36.120000'),('Центральне пасовище','49.985000','36.132000'),('Південне пасовище','49.974000','36.121000')]
        pastures=[existing_or_create(session,catalog,'pastures',core.PastureCreate(id=demo_id(f'pasture-{i}'),code=f'DEMO-P{i+1}',name=name,
            area_m2='45000.00',latitude=lat,longitude=lon)) for i,(name,lat,lon) in enumerate(points)]
        water=[existing_or_create(session,catalog,'water-points',core.WaterPointCreate(id=demo_id(f'water-{i}'),pasture_id=pastures[i].id,
            code=f'DEMO-W{i+1}',name=['Північна поїлка','Поїлка біля струмка'][i],capacity_l='1500.000',latitude=lat,longitude=lon))
            for i,(lat,lon) in enumerate([('49.995300','36.120300'),('49.985300','36.132300')])]
        keys=[Ed25519PrivateKey.from_private_bytes(base64.b64decode(raw)) for raw in state['keys']]
        stations=[]
        for i,name in enumerate(['Північна','Біля поїлки','Південна']):
            public=keys[i].public_key().public_bytes_raw()
            row=existing_or_create(session,catalog,'stations',core.StationCreate(id=demo_id(f'station-{i}'),code=f'DEMO-S{i+1}',
                hardware_uid=f'lab3-green-meadow-v1-{i}',name=name,public_key=base64.b64encode(public).decode('ascii')))
            if row.public_key!=public or row.deactivated_at or row.key_revoked_at:
                raise SeedError('Стан або ключ демонстраційної станції змінено; сценарій не перевидає її credentials.')
            service=AdminService(session,admin_actor)
            if not row.token_digest: service.station_change(FARM_ID,row.id,Versioned(expected_version=row.version),'token')
            if not row.is_active: service.station_change(FARM_ID,row.id,StateWrite(expected_version=row.version,is_active=True),'state')
            stations.append(row)
        start=initial-timedelta(days=8);move=initial-timedelta(hours=4)
        specs=[(0,0,water[0].id,start,None),(1,1,water[1].id,start,None),
               (2,0,water[0].id,start,move),(2,2,None,move,None)]
        deployments=[]
        for index,(sid,pid,wid,begins,ends) in enumerate(specs):
            did=demo_id(f'deployment-{index}');dep=session.get(StationDeployment,did)
            if dep is None:
                catalog.create_deployment(stations[sid].id,core.DeploymentCreate(id=did,pasture_id=pastures[pid].id,water_point_id=wid,starts_at=stamp(begins)))
                dep=session.get(StationDeployment,did)
                if ends: catalog.close_deployment(did,core.DeploymentClose(ends_at=stamp(ends)),dep.version)
            elif (dep.farm_id!=FARM_ID or dep.station_id!=stations[sid].id or dep.starts_at!=begins or dep.ends_at!=ends
                  or dep.pasture_id!=pastures[pid].id or dep.water_point_id!=wid):
                raise SeedError('Історію демонстраційних розміщень змінено; вона не переписується.')
            deployments.append(dep)
        # Стабільна сітка UTC та id: повтор не створює другу точку з тим самим часом.
        grid=datetime.fromtimestamp(int((anchor-timedelta(minutes=1)).timestamp())//10800*10800,tz=timezone.utc)
        times=sorted({grid-timedelta(hours=3*i) for i in range(56)}|{anchor-timedelta(minutes=1)})
        accepted=duplicates=0
        for index,station in enumerate(stations):
            items=[]
            station_times=sorted(set(times)|{anchor-timedelta(hours=3)}) if index==2 else times
            for at in station_times:
                if index==2 and at>anchor-timedelta(hours=3): continue
                dep=deployments[index] if index<2 else deployments[2 if at<move else 3]
                for metric in METRICS:
                    if metric=='water_level_pct' and dep.water_point_id is None: continue
                    if index==1 and metric=='water_level_pct':
                        with localcontext() as ctx:
                            ctx.prec=40
                            elapsed=Decimal(int((at-(initial-timedelta(days=7))).total_seconds()))
                            value=(Decimal(8)+Decimal(57)*(-elapsed/Decimal(3*86400)).exp()).quantize(Decimal('.001'))
                    else:
                        value=Decimal({'water_level_pct':62,'soil_moisture_pct':42,'air_temperature_c':22}[metric]
                            if index!=1 else {'soil_moisture_pct':30,'air_temperature_c':25}[metric])
                    raw=dict(id=demo_id(f'm:{index}:{metric}:{stamp(at)}'),deployment_id=dep.id,boot_id=demo_id(f'boot-{index}'),
                        sample_seq=int(at.timestamp()),metric_code=metric,value=value,measured_at=at,quality='valid',time_quality='synced')
                    signature=keys[index].sign(canonical_measurement(FARM_ID,station.id,raw))
                    item={k:str(v) if k in {'id','deployment_id','boot_id','sample_seq','value'} else stamp(v) if k=='measured_at' else v for k,v in raw.items()}
                    item['signature']=base64.b64encode(signature).decode('ascii');items.append(item)
            result=TelemetryService(session).accept(core.RelayBatch(station_id=station.id,items=items),access=access)
            accepted+=result['accepted'];duplicates+=result['duplicates']
        fields=FieldService(session,IdentityService(session,settings).membership(FARM_ID,worker.id))
        for i in range(3):
            iid=demo_id(f'inspection-{i}')
            old_inspection=session.get(Inspection,iid)
            if old_inspection is not None and (old_inspection.farm_id!=FARM_ID or old_inspection.deleted_at is not None):
                raise SeedError('UUID демонстраційного огляду зайнятий або запис видалено.')
            if old_inspection is None:
                fields.create_inspection(field.InspectionCreate(id=iid,pasture_id=pastures[i].id,water_point_id=water[i].id if i<2 else None,
                    occurred_at=stamp(initial-timedelta(hours=24-i*5)),result='ok' if i==0 else 'attention',
                    comment='Синтетичний виконаний огляд для демонстрації ЛБ №3.',latitude=points[i][1],longitude=points[i][2]))
            issue_id=demo_id(f'issue-{i}')
            old_issue=session.get(Issue,issue_id)
            if old_issue is not None and (old_issue.farm_id!=FARM_ID or old_issue.archived_at is not None):
                raise SeedError('UUID демонстраційної проблеми зайнятий або запис архівовано.')
            if old_issue is None:
                fields.create_issue(field.IssueCreate(id=issue_id,**({'water_point_id':water[1].id} if i<2 else {'pasture_id':pastures[2].id}),
                    title=['Слабкий приплив води','Перевірити клапан поїлки','Немає свіжих даних після переміщення'][i],
                    description='Синтетична ручна проблема демонстраційного стенду.',opened_at=stamp(initial-timedelta(hours=12-i))))
        analytics=AnalyticsService(session,access);planning=PlanningService(session,access)
        av=analytics.settings().version;policy=planning.settings()
        farm=lock_farm(session,FARM_ID)
        plan_id=demo_id(f'plan:{farm.sync_revision}:{av}:{policy.version}')
        if session.get(InspectionPlan,(FARM_ID,plan_id)) is None:
            as_of=datetime.now(timezone.utc);runs=[]
            for target,kind in [(p,'pasture') for p in pastures]+[(w,'water_point') for w in water]:
                for metric in METRICS:
                    runs.append(analytics.create(AnalyticsRunRequest(object_type=kind,object_id=target.id,metric_code=metric,as_of=as_of)).id)
            planning.create(PlanRequest(id=plan_id,as_of=as_of,expected_settings_version=policy.version,analysis_run_ids=runs))
        plan=planning.read(plan_id)
        return dict(farm_id=str(FARM_ID),farm=farm.name,admin=EMAILS['admin'],worker=EMAILS['worker'],
            accepted=accepted,duplicates=duplicates,plan_id=str(plan.id),as_of=stamp(plan.as_of),
            items=[dict(name=i.object_snapshot['name'],score=i.score,priority=i.priority) for i in plan.items])


def main(argv=None):
    parser=argparse.ArgumentParser(description='Довірений локальний демонстраційний стенд «Зелений луг» без очищення БД.')
    parser.add_argument('--operator-email',required=True)
    args=parser.parse_args(argv)
    try:
        check_core()
        url=configured_url()
        if url.database!='pasture_lab3' or url.host not in {'127.0.0.1','localhost'} or (url.port or 5432)!=5434:
            raise SeedError('CLI дозволяє лише існуючу локальну pasture_lab3 на5434.')
        settings=WebSettings.from_env();ops=OpsConfig.from_env()
        if ops is None: raise SeedError('Задайте наявний приватний OPS_ROOT поза Git.')
        with Database(url) as database:
            with database.sessions() as session:
                op=session.scalar(select(User).where(User.email==args.operator_email.strip().lower()))
                if op is None: raise SeedError('Чинного оператора не знайдено.')
                require_operator(session,op.id)
                missing=[kind for kind,email in EMAILS.items() if session.scalar(select(User.id).where(User.email==email)) is None]
            passwords={}
            for kind in missing:
                password=getpass.getpass(f'Пароль нового {EMAILS[kind]} (12–1024 символи): ')
                if not 12<=len(password)<=1024 or password!=getpass.getpass('Повторіть пароль: '):
                    raise SeedError('Пароль не відповідає довжині або підтвердженню.')
                passwords[kind]=password
            result=run_seed(database,settings,args.operator_email,passwords,private_root=ops.root/'demo-simulator')
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    except SeedError as error:
        print(str(error),file=sys.stderr);return 1
    except (ValueError,ApiError,SQLAlchemyError,OperationError,OSError,KeyboardInterrupt):
        print('Демо не застосовано. Перевірте чинного оператора, приватну конфігурацію, конфлікти об’єктів і збережений стан симулятора. Паролі та ключі не змінювалися на сервері.',file=sys.stderr)
        return 1


if __name__=='__main__': raise SystemExit(main())
