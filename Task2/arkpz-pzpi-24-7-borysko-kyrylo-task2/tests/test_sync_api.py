"""Offline v1 через HTTP і справжній PostgreSQL, без SQLite."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from uuid import UUID,uuid4

import pytest
from sqlalchemy import select,func
from sqlalchemy.exc import OperationalError
from test_api import api,credentials,signed,send
from pasture_db.models import Inspection,Issue,IssueEvent,SyncOperation,FarmChange,FarmMembership,Photo
from pasture_db.repositories import Repository
from pasture_db.security import CursorCodec
from pasture_db.sync_schemas import OperationsRequest
from pasture_db.sync_services import command_hash

pytestmark=pytest.mark.postgres


def create_command(api,kind="inspection",**changes):
    data={"pasture_id":str(api.pasture.id)}
    when=(datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat()
    if kind=="inspection": data.update(occurred_at=when,result="attention",comment="Офлайн-огляд")
    else: data.update(opened_at=when,title="Офлайн-проблема")
    command={"operation_id":str(uuid4()),"resource_id":str(uuid4()),"resource_type":kind,"action":"create","data":data}
    command.update(changes)
    return command


def update_command(command,**data):
    return {"operation_id":str(uuid4()),"resource_id":command["resource_id"],"resource_type":command["resource_type"],
        "action":"update","base_version":1,"data":data}


def batch(api,operations,role="worker"):
    return api.client.post(api.base+"/sync/operations",json={"operations":operations},headers=api.headers(role))


def results(api,operations,role="worker"):
    response=batch(api,operations,role)
    assert response.status_code==200,response.text
    return response.json()["results"]


def test_offline_batch_receipts_replay_original_snapshots_and_events(api):
    ins=create_command(api)
    issue=create_command(api,"issue")
    issue["data"]["inspection_id"]=ins["resource_id"]
    commands=[ins,update_command(ins,result="ok"),issue,update_command(issue,status="resolved",note="Перевірено")]
    first=results(api,commands)
    assert [x["status"] for x in first]==[201,200,201,200]
    assert not any(x["replayed"] for x in first)
    with api.factory() as session:
        revision=session.get(type(api.farm),api.farm.id).sync_revision
        count=session.scalar(select(func.count()).select_from(FarmChange).where(FarmChange.farm_id==api.farm.id))
    replay=results(api,commands)
    assert all(x["replayed"] for x in replay)
    assert [x["body"] for x in replay]==[x["body"] for x in first]
    assert replay[0]["body"]["version"]==1
    with api.factory() as session:
        assert session.get(Inspection,UUID(ins["resource_id"])).version==2
        assert session.get(Issue,UUID(issue["resource_id"])).version==2
        assert session.scalar(select(func.count()).select_from(SyncOperation).where(SyncOperation.farm_id==api.farm.id))==4
        assert session.scalar(select(func.count()).select_from(IssueEvent).where(IssueEvent.issue_id==UUID(issue["resource_id"])))==2
        assert session.get(type(api.farm),api.farm.id).sync_revision==revision
        assert session.scalar(select(func.count()).select_from(FarmChange).where(FarmChange.farm_id==api.farm.id))==count


def test_conflict_does_not_rollback_successful_neighbours(api):
    first=create_command(api)
    bad=update_command(first,result="ok")
    bad["base_version"]=9
    last=create_command(api,"issue")
    out=results(api,[first,bad,last])
    assert [x["status"] for x in out]==[201,409,201]
    assert out[1]["error"]["code"]=="VERSION_CONFLICT" and out[1]["error"]["current_version"]==1
    with api.factory() as session:
        assert session.get(Inspection,UUID(first["resource_id"])).result=="attention"
        assert session.get(Issue,UUID(last["resource_id"])) is not None
        assert session.get(SyncOperation,(api.farm.id,api.users["worker"].id,UUID(bad["operation_id"]))) is None
    replay=results(api,[first,bad,last])
    assert [x["replayed"] for x in replay]==[True,False,True]


def test_operation_reuse_and_duplicates_within_batch(api):
    command=create_command(api)
    other=deepcopy(command)
    other["data"]["comment"]="Інша команда"
    out=results(api,[command,command,other])
    assert [x["status"] for x in out]==[201,201,409]
    assert out[1]["replayed"] and out[2]["error"]["code"]=="OPERATION_REUSED"


def test_delete_tombstone_and_replay_after_deletion(api):
    command=create_command(api)
    assert results(api,[command])[0]["status"]==201
    with api.factory.begin() as session:
        photo=Repository(session,Photo,api.farm.id,api.users["worker"].id).create(inspection_id=UUID(command["resource_id"]),
            storage_key=uuid4().hex+".bin",mime_type="image/png",size_bytes=1,sha256="0"*64)
    delete={**update_command(command),"action":"delete","data":{}}
    out=results(api,[delete])[0]
    assert out["status"]==200 and out["body"]["deleted_at"] and out["body"]["version"]==2
    assert results(api,[delete])[0]["replayed"]
    assert results(api,[command])[0]["body"]["version"]==1  # Квитанція не відновлює ресурс.
    fresh=update_command(command,result="ok")
    denied=results(api,[fresh])[0]
    assert denied["status"]==409 and denied["error"]["code"]=="RESOURCE_DELETED"
    with api.factory() as session:
        assert session.get(Photo,photo.id).deleted_at is not None
        assert session.get(Inspection,UUID(command["resource_id"])).deleted_at is not None
    changes=api.client.get(api.base+"/sync/changes",headers=api.headers()).json()["items"]
    assert {x["resource_type"] for x in changes if x["operation"]=="delete"}=={"inspection","photo"}


def test_permissions_and_isolation_apply_before_replay(api):
    command=create_command(api)
    assert results(api,[command],"admin")[0]["status"]==201
    update=update_command(command,result="ok")
    assert results(api,[update])[0]["status"]==403
    assert batch(api,[command],"other").status_code==404
    foreign=create_command(api)
    foreign["data"]["pasture_id"]=str(api.other_pasture.id)
    assert results(api,[foreign])[0]["status"]==404
    with api.factory.begin() as session:
        membership=session.get(FarmMembership,(api.farm.id,api.users["admin"].id))
        membership.is_active=False
    assert batch(api,[command],"admin").status_code==404


def test_role_downgrade_blocks_admin_receipt_for_someone_elses_inspection(api):
    command=create_command(api)
    assert results(api,[command])[0]["status"]==201
    update=update_command(command,result="ok")
    assert results(api,[update],"admin")[0]["status"]==200
    with api.factory.begin() as session:
        session.get(FarmMembership,(api.farm.id,api.users["admin"].id)).role="worker"
    denied=results(api,[update],"admin")[0]
    assert denied["status"]==403 and "body" not in denied


def test_receipt_scope_includes_user(api):
    command=create_command(api)
    assert results(api,[command])[0]["status"]==201
    other=create_command(api,operation_id=command["operation_id"])
    assert results(api,[other],"admin")[0]["status"]==201
    assert results(api,[command])[0]["replayed"]


@pytest.mark.parametrize("invalid",["version","immutable","data_id","delete_issue","empty_patch","create_version"])
def test_invalid_batch_is_rejected_before_any_command(api,invalid):
    valid=create_command(api)
    bad=update_command(valid,result="ok")
    if invalid=="version": bad["base_version"]=True
    elif invalid=="immutable": bad["data"]["author_id"]=str(api.users["worker"].id)
    elif invalid=="data_id": bad={**create_command(api),"data":{**valid["data"],"id":str(uuid4())}}
    elif invalid=="delete_issue": bad.update(resource_type="issue",action="delete",data={})
    elif invalid=="empty_patch": bad["data"]={}
    else: bad={**valid,"base_version":1}
    assert batch(api,[valid,bad]).status_code==422
    with api.factory() as session:
        assert session.get(Inspection,UUID(valid["resource_id"])) is None


def test_batch_limits_and_anonymous_write(api):
    command=create_command(api)
    assert batch(api,[]).status_code==422
    assert batch(api,[command]*101).status_code==422
    assert api.client.post(api.base+"/sync/operations",json={"operations":[command]}).status_code==401
    huge=deepcopy(command)
    huge["data"]["comment"]="x"*(1024*1024)
    assert batch(api,[huge]).status_code==413
    accepted=results(api,[command]*100)
    assert len(accepted)==100 and sum(not x["replayed"] for x in accepted)==1


def test_canonical_hash_normalizes_time_decimal_uuid_and_key_order(api):
    command=create_command(api)
    command["data"].update(latitude="49.000000",longitude="36.000000",occurred_at="2026-12-01T08:00:00Z")
    equivalent=deepcopy(command)
    equivalent["data"].update(latitude="49",longitude="36.0",occurred_at="2026-12-01T10:00:00+02:00")
    equivalent["resource_id"]=equivalent["resource_id"].upper()
    equivalent["data"]=dict(reversed(list(equivalent["data"].items())))
    first=OperationsRequest.model_validate({"operations":[command]}).operations[0]
    second=OperationsRequest.model_validate({"operations":[equivalent]}).operations[0]
    assert command_hash(first)==command_hash(second)
    assert results(api,[command,equivalent])[1]["replayed"]
    absent=deepcopy(command); absent["data"].pop("comment")
    null=deepcopy(absent); null["data"]["comment"]=None
    assert command_hash(OperationsRequest.model_validate({"operations":[absent]}).operations[0])!=command_hash(OperationsRequest.model_validate({"operations":[null]}).operations[0])


def test_receipt_failure_rolls_back_resource_and_journal(api,monkeypatch):
    command=create_command(api)
    from pasture_db.sync_repositories import SyncRepository
    def fail(*args,**kwargs): raise OperationalError("synthetic",None,RuntimeError("unavailable"))
    monkeypatch.setattr(SyncRepository,"save_receipt",fail)
    assert results(api,[command])[0]["status"]==503
    with api.factory() as session:
        assert session.get(Inspection,UUID(command["resource_id"])) is None
        assert session.scalar(select(func.count()).select_from(FarmChange).where(FarmChange.resource_id==UUID(command["resource_id"])))==0


def test_changes_freeze_watermark_and_do_not_leak_secrets(api):
    headers=api.headers("worker")
    first=api.client.get(api.base+"/sync/changes",params={"after_revision":"0","limit":1},headers=headers)
    assert first.status_code==200,first.text
    page=first.json(); watermark=page["watermark"]; items=list(page["items"])
    command=create_command(api)
    assert results(api,[command])[0]["status"]==201
    while page["next_cursor"]:
        page=api.client.get(api.base+"/sync/changes",params={"cursor":page["next_cursor"],"limit":1},headers=headers).json()
        assert page["watermark"]==watermark
        items+=page["items"]
    assert page["last_revision"]==watermark
    assert len({x["revision"] for x in items})==len(items)
    assert command["resource_id"] not in {x["resource_id"] for x in items}
    assert not {"token_digest","password_hash","storage_key"}&set().union(*(set(x["payload"]) for x in items))
    next_page=api.client.get(api.base+"/sync/changes",params={"after_revision":watermark},headers=headers).json()
    assert command["resource_id"] in {x["resource_id"] for x in next_page["items"]}


def test_changes_cursor_binding_expiry_and_validation(api):
    headers=api.headers("worker")
    url=api.base+"/sync/changes"
    cursor=api.client.get(url,params={"limit":1},headers=headers).json()["next_cursor"]
    assert cursor
    for params in ({"cursor":"broken"},{"cursor":cursor,"after_revision":"0"}):
        assert api.client.get(url,params=params,headers=headers).status_code==400
    assert api.client.get(url,params={"cursor":cursor},headers=api.headers()).status_code==400
    assert api.client.get(url,params={"cursor":cursor},headers=api.headers("other")).status_code==404
    context,position=CursorCodec(api.config).decode(cursor,{})
    from dataclasses import replace
    expired=CursorCodec(replace(api.config,cursor_ttl=-1)).encode(context,position)
    assert api.client.get(url,params={"cursor":expired},headers=headers).status_code==410
    for params in ({"after_revision":"-1"},{"after_revision":"01"},{"after_revision":"9223372036854775808"},
                   {"after_revision":"99999"},{"limit":501},{"until_revision":"1"},{"cursor":"x"*8193}):
        assert api.client.get(url,params=params,headers=headers).status_code==422


def test_object_and_telemetry_streams_share_watermark_without_copying_measurements(api):
    headers=api.headers("worker")
    before=api.client.get(api.base+"/sync/changes",headers=headers).json()["watermark"]
    rows=[signed(api,metric_code=metric,value=value) for metric,value in
          (("water_level_pct",Decimal("50")),("soil_moisture_pct",Decimal("20")),("air_temperature_c",Decimal("18")))]
    assert send(api,rows).status_code==200
    objects=api.client.get(api.base+"/sync/changes",params={"after_revision":before},headers=headers).json()
    assert objects["items"]==[] and objects["last_revision"]==objects["watermark"] and int(objects["watermark"])>int(before)
    page=api.client.get(api.base+"/measurements",params={"after_ingest_revision":before,"until_revision":objects["watermark"],"limit":1},headers=headers).json()
    measurements=list(page["items"])
    assert page["completed_ingest_revision"] is None
    while page["next_cursor"]:
        page=api.client.get(api.base+"/measurements",params={"cursor":page["next_cursor"],"limit":1},headers=headers).json()
        measurements+=page["items"]
    assert len(measurements)==3 and page["completed_ingest_revision"]==objects["watermark"]
    # Ще старіший measured_at після завершення W потрапить у наступний цикл.
    later=signed(api,measured_at=api.start+timedelta(minutes=1))
    assert send(api,[later]).status_code==200
    late=api.client.get(api.base+"/measurements",params={"after_ingest_revision":objects["watermark"]},headers=headers).json()
    assert [x["id"] for x in late["items"]]==[later["id"]]


def test_changes_returns_historical_projection_instead_of_current_row(api):
    command=create_command(api)
    assert results(api,[command])[0]["status"]==201
    assert results(api,[update_command(command,result="ok")])[0]["status"]==200
    # Перший збережений стан у журналі не замінюється поточним result.
    history=api.client.get(api.base+"/sync/changes",headers=api.headers()).json()["items"]
    versions=[x["payload"] for x in history if x["resource_id"]==command["resource_id"]]
    assert [x["result"] for x in versions]==["attention","ok"]


def test_issue_status_is_shared_but_text_requires_author(api):
    command=create_command(api,"issue")
    assert results(api,[command],"admin")[0]["status"]==201
    status=update_command(command,status="in_progress")
    assert results(api,[status])[0]["status"]==200
    assert results(api,[status])[0]["replayed"]
    text=update_command(command,title="Чужа редакція")
    text["base_version"]=2
    assert results(api,[text])[0]["status"]==403


def test_same_user_receipt_and_cursor_are_scoped_to_farm(api):
    from pasture_db.repositories import UserRepository
    with api.factory.begin() as session:
        UserRepository(session).add_membership(api.other_farm.id,api.users["worker"].id,"worker")
    command=create_command(api)
    assert results(api,[command])[0]["status"]==201
    other=deepcopy(command)
    other["resource_id"]=str(uuid4()); other["data"]["pasture_id"]=str(api.other_pasture.id)
    prefix="/api/v1/farms/"+str(api.other_farm.id)
    response=api.client.post(prefix+"/sync/operations",json={"operations":[other]},headers=api.headers("worker"))
    assert response.status_code==200 and response.json()["results"][0]["status"]==201
    cursor=api.client.get(api.base+"/sync/changes",params={"limit":1},headers=api.headers("worker")).json()["next_cursor"]
    assert api.client.get(prefix+"/sync/changes",params={"cursor":cursor},headers=api.headers("worker")).status_code==400


def test_membership_rechecked_between_commands(api,monkeypatch):
    from pasture_db.sync_repositories import SyncRepository
    first,second=create_command(api),create_command(api)
    original=SyncRepository.save_receipt
    def revoke(self,user_id,command,*args):
        original(self,user_id,command,*args)
        if str(command.operation_id)==first["operation_id"]:
            self.session.get(FarmMembership,(api.farm.id,user_id)).is_active=False
            self.session.flush()
    monkeypatch.setattr(SyncRepository,"save_receipt",revoke)
    out=results(api,[first,second])
    assert [x["status"] for x in out]==[201,404]
    with api.factory() as session:
        assert session.get(Inspection,UUID(second["resource_id"])) is None
