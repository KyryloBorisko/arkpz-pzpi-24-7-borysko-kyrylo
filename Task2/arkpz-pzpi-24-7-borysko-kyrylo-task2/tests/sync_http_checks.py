"""Справжні одночасні HTTP-запити до Uvicorn, без спільної Session."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
from threading import Barrier
from uuid import uuid4,UUID

from sqlalchemy import select,func,event
from sqlalchemy.exc import OperationalError
from fastapi.testclient import TestClient
from pasture_db.models import SyncOperation,Inspection,FarmChange
from pasture_db.app import create_app
from pasture_db.web_config import WebSettings
import secrets


def assert_sync_http_races(client,base,headers,farm_id,pasture_id):
    prefix=base+f"/api/v1/farms/{farm_id}"
    command={"operation_id":str(uuid4()),"resource_id":str(uuid4()),"resource_type":"inspection","action":"create",
        "data":{"pasture_id":pasture_id,"occurred_at":(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat(),"result":"ok"}}
    barrier=Barrier(2)
    def submit(operation):
        barrier.wait(timeout=10)
        response=client.post(prefix+"/sync/operations",json={"operations":[operation]},headers=headers)
        assert response.status_code==200,response.text
        return response.json()["results"][0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        a,b=pool.submit(submit,command),pool.submit(submit,command)
        created=[a.result(),b.result()]
    assert [x["status"] for x in created]==[201,201]
    assert sorted(x["replayed"] for x in created)==[False,True]
    assert created[0]["body"]==created[1]["body"]
    first={"operation_id":str(uuid4()),"resource_id":command["resource_id"],"resource_type":"inspection","action":"update",
        "base_version":1,"data":{"comment":"Перша редакція"}}
    second={**first,"operation_id":str(uuid4()),"data":{"comment":"Друга редакція"}}
    barrier=Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a,b=pool.submit(submit,first),pool.submit(submit,second)
        changes=[a.result(),b.result()]
    assert sorted(x["status"] for x in changes)==[200,409]
    assert next(x for x in changes if x["status"]==409)["error"]["code"]=="VERSION_CONFLICT"
    # Один operation_id з різними payload: лише одна команда застосовується.
    first={**first,"operation_id":str(uuid4()),"base_version":2}
    second={**first,"data":{"comment":"Інша команда того самого ID"}}
    barrier=Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a,b=pool.submit(submit,first),pool.submit(submit,second)
        reused=[a.result(),b.result()]
    assert sorted(x["status"] for x in reused)==[200,409]
    assert next(x for x in reused if x["status"]==409)["error"]["code"]=="OPERATION_REUSED"
    assert client.get(prefix+"/inspections/"+command["resource_id"],headers=headers).json()["version"]==3
    # Повтор усього багатокомандного batch: транзакції можуть чергуватися,
    # але кожна operation_id застосовується лише один раз.
    new={**command,"operation_id":str(uuid4()),"resource_id":str(uuid4())}
    edit={**first,"operation_id":str(uuid4()),"resource_id":new["resource_id"],"base_version":1}
    barrier=Barrier(2)
    def submit_batch():
        barrier.wait(timeout=10)
        response=client.post(prefix+"/sync/operations",json={"operations":[new,edit]},headers=headers)
        assert response.status_code==200,response.text
        return response.json()["results"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        a,b=pool.submit(submit_batch),pool.submit(submit_batch)
        left,right=a.result(),b.result()
    assert [x["status"] for x in left]==[201,200] and [x["status"] for x in right]==[201,200]
    assert [x["body"] for x in left]==[x["body"] for x in right]
    assert sum(not x["replayed"] for x in left+right)==2
    # Offline-редагування проти онлайн DELETE тієї самої версії.
    edit={**edit,"operation_id":str(uuid4()),"base_version":2,"data":{"result":"attention"}}
    barrier=Barrier(2)
    def delete():
        barrier.wait(timeout=10)
        return client.delete(prefix+"/inspections/"+new["resource_id"],headers={**headers,"If-Match":'"2"'})
    with ThreadPoolExecutor(max_workers=2) as pool:
        changed,deleted=pool.submit(submit,edit),pool.submit(delete)
        result,removed=changed.result(),deleted.result()
    assert (result["status"],removed.status_code) in {(200,412),(409,204)}
    if removed.status_code==204:
        assert result["error"]["code"]=="RESOURCE_DELETED"
        assert client.get(prefix+"/inspections/"+new["resource_id"],headers=headers).status_code==404


def assert_independent_commits(database,identity,pasture_id):
    """Помилка commit середньої команди не зачіпає попередню/наступну."""
    app=create_app(WebSettings(secrets.token_urlsafe(48)),database)
    commands=[]
    for _ in range(3):
        commands.append({"operation_id":str(uuid4()),"resource_id":str(uuid4()),"resource_type":"inspection","action":"create",
            "data":{"pasture_id":pasture_id,"occurred_at":(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat(),"result":"ok"}})
    session_class=database.sessions.class_
    # Об'єкти receipt можуть покинути weak identity_map після flush; отримуємо
    # прапорець у after_flush, а збій викликаємо перед справжнім COMMIT.
    def mark(session,context):
        if any(isinstance(row,SyncOperation) and str(row.operation_id)==commands[1]["operation_id"] for row in session.new):
            session.info["fail_middle"]=True
    def fail(session):
        if session.info.get("fail_middle"):
            raise OperationalError("synthetic",None,RuntimeError("commit failed"))
    event.listen(session_class,"after_flush",mark)
    event.listen(session_class,"before_commit",fail)
    try:
        with TestClient(app,base_url="https://testserver") as client:
            token=client.post("/api/v1/auth/token",data={"username":identity.email,"password":identity.password}).json()["access_token"]
            headers={"Authorization":"Bearer "+token}
            response=client.post(f"/api/v1/farms/{identity.farm_id}/sync/operations",json={"operations":commands},headers=headers)
            assert response.status_code==200,response.text
            assert [x["status"] for x in response.json()["results"]]==[201,503,201]
        # Нове справжнє PostgreSQL-з'єднання бачить тільки два успішних commit.
        with database.transaction() as session:
            assert session.get(Inspection,UUID(commands[0]["resource_id"])) is not None
            assert session.get(Inspection,UUID(commands[1]["resource_id"])) is None
            assert session.get(Inspection,UUID(commands[2]["resource_id"])) is not None
            assert session.scalar(select(func.count()).select_from(FarmChange).where(FarmChange.resource_id==UUID(commands[1]["resource_id"])))==0
    finally:
        event.remove(session_class,"after_flush",mark)
        event.remove(session_class,"before_commit",fail)
