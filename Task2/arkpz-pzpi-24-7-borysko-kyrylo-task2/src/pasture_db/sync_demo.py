"""Локальна мережева демонстрація offline-v1 та двох завершених курсорів."""
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import argparse
import json
import os
import ssl
from urllib.parse import urlparse
import httpx

from .database import Database
from .demo import prepare_identity,run_scenario


def run_sync_scenario(base_url,database,*,identity=None,registry=None,ca_file=None):
    url=urlparse(base_url)
    if url.hostname not in {"127.0.0.1","localhost","::1"} or url.scheme not in {"http","https"} or url.username or url.password:
        raise ValueError("Демонстрація дозволена лише на локальному навчальному сервері.")
    identity=identity or prepare_identity(database)
    registry=registry or run_scenario(base_url,database,identity=identity,ca_file=ca_file)
    verify=ssl.create_default_context(cafile=ca_file) if ca_file else True
    with httpx.Client(base_url=base_url.rstrip("/")+"/api/v1/",verify=verify,timeout=30) as client:
        def request(method,path,**kwargs):
            response=client.request(method,path,**kwargs)
            if response.status_code!=200:
                raise RuntimeError(f"Offline-сценарій: HTTP {response.status_code} для {method}.")
            return response.json()
        token=request("POST","auth/token",data={"username":identity.email,"password":identity.password})["access_token"]
        headers={"Authorization":"Bearer "+token}
        prefix=f"farms/{identity.farm_id}/"
        inspected,issue=str(uuid4()),str(uuid4())
        when=(datetime.now(timezone.utc)-timedelta(minutes=3)).isoformat()
        commands=[{"operation_id":str(uuid4()),"resource_type":"inspection","action":"create","resource_id":inspected,
            "data":{"pasture_id":registry["pasture_id"],"occurred_at":when,"result":"attention"}},
            {"operation_id":str(uuid4()),"resource_type":"inspection","action":"update","resource_id":inspected,
             "base_version":1,"data":{"result":"ok"}},
            {"operation_id":str(uuid4()),"resource_type":"issue","action":"create","resource_id":issue,
             "data":{"pasture_id":registry["pasture_id"],"inspection_id":inspected,"opened_at":when,"title":"Офлайн-проблема"}},
            {"operation_id":str(uuid4()),"resource_type":"issue","action":"update","resource_id":issue,
             "base_version":1,"data":{"status":"resolved","note":"Виправлено"}}]
        first=request("POST",prefix+"sync/operations",json={"operations":commands},headers=headers)["results"]
        replay=request("POST",prefix+"sync/operations",json={"operations":commands},headers=headers)["results"]
        assert [x["status"] for x in first]==[201,200,201,200]
        assert all(x["replayed"] for x in replay) and [x["body"] for x in first]==[x["body"] for x in replay]
        conflict={**commands[1],"operation_id":str(uuid4()),"data":{"comment":"Конфлікт старої версії"}}
        denied=request("POST",prefix+"sync/operations",json={"operations":[conflict]},headers=headers)["results"][0]
        assert denied["status"]==409 and denied["error"]["code"]=="VERSION_CONFLICT"
        delete={"operation_id":str(uuid4()),"resource_type":"inspection","resource_id":inspected,"action":"delete","base_version":2,"data":{}}
        tombstone=request("POST",prefix+"sync/operations",json={"operations":[delete]},headers=headers)["results"][0]
        assert tombstone["status"]==200 and tombstone["body"]["deleted_at"]
        page=request("GET",prefix+"sync/changes",params={"after_revision":"0","limit":2},headers=headers)
        watermark=page["watermark"]; objects=list(page["items"])
        while page["next_cursor"]:
            page=request("GET",prefix+"sync/changes",params={"cursor":page["next_cursor"],"limit":2},headers=headers)
            assert page["watermark"]==watermark
            objects+=page["items"]
        assert page["last_revision"]==watermark and not any(x["resource_type"]=="measurement" for x in objects)
        assert any(x["resource_id"]==inspected and x["operation"]=="delete" for x in objects)
        telemetry=request("GET",prefix+"measurements",params={"after_ingest_revision":"0","until_revision":watermark,"limit":1},headers=headers)
        readings=list(telemetry["items"])
        while telemetry["next_cursor"]:
            telemetry=request("GET",prefix+"measurements",params={"cursor":telemetry["next_cursor"],"limit":1},headers=headers)
            readings+=telemetry["items"]
        assert telemetry["completed_ingest_revision"]==watermark
        return {"farm_id":str(identity.farm_id),"inspection_id":inspected,"issue_id":issue,"accepted_operations":len(first),
            "replayed_operations":sum(x["replayed"] for x in replay),"conflict":denied["error"]["code"],
            "tombstone":True,"object_changes":len(objects),"telemetry_rows":len(readings),
            "objects_completed_revision":page["last_revision"],"telemetry_completed_revision":telemetry["completed_ingest_revision"]}


def main():
    parser=argparse.ArgumentParser(description="Локальна демонстрація offline sync без Android-клієнта")
    parser.add_argument("--base-url",default="http://127.0.0.1:8000")
    parser.add_argument("--ca-file")
    args=parser.parse_args()
    if os.environ.get("ENABLE_DEMO_BOOTSTRAP")!="1":
        parser.error("Потрібен ENABLE_DEMO_BOOTSTRAP=1 для локальної навчальної БД.")
    with Database() as database:
        result=run_sync_scenario(args.base_url,database,ca_file=args.ca_file)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
