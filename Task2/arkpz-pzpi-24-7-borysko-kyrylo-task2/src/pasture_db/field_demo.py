"""Відтворюваний локальний HTTP-приклад огляду, фото й ручної проблеми."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import uuid4
import argparse
import hashlib
import json
import os
import ssl
from urllib.parse import urlparse

import httpx
from PIL import Image
from .database import Database
from .demo import prepare_identity, run_scenario


def run_field_scenario(base_url, database, *, identity=None, registry=None, ca_file=None):
    url = urlparse(base_url)
    if url.hostname not in {"127.0.0.1", "localhost", "::1"} or url.scheme not in {"http", "https"} or url.username or url.password:
        raise ValueError("Демонстрація дозволена лише на локальному навчальному сервері.")
    identity = identity or prepare_identity(database)
    registry = registry or run_scenario(base_url, database, identity=identity, ca_file=ca_file)
    verify = ssl.create_default_context(cafile=ca_file) if ca_file else True
    with httpx.Client(base_url=base_url.rstrip("/")+"/api/v1/", verify=verify, timeout=30) as client:
        def request(method, path, expected=200, **kwargs):
            response = client.request(method, path, **kwargs)
            if response.status_code != expected:
                raise RuntimeError(f"Польовий HTTP-сценарій: {method} повернув {response.status_code} замість {expected}.")
            return response
        token = request("POST", "auth/token", data={"username":identity.email,"password":identity.password}).json()["access_token"]
        headers = {"Authorization":"Bearer "+token}
        prefix = f"farms/{identity.farm_id}/"
        inspected = request("POST",prefix+"inspections",201,headers=headers,json={"id":str(uuid4()),
            "pasture_id":registry["pasture_id"],"occurred_at":(datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat(),
            "result":"attention","comment":"Навчальний огляд", "latitude":"49.000000","longitude":"36.000000"}).json()
        buffer = BytesIO()
        Image.new("RGB",(16,16),(30,140,60)).save(buffer,format="PNG")
        body = buffer.getvalue()
        photo = request("POST",prefix+f'inspections/{inspected["id"]}/photos',201,headers=headers,json={
            "id":str(uuid4()),"mime_type":"image/png","size_bytes":len(body),"sha256":hashlib.sha256(body).hexdigest()}).json()
        photo_path = prefix+f'photos/{photo["id"]}/content'
        ready = request("PUT",photo_path,headers={**headers,"Content-Type":"image/png"},content=body).json()
        replay = request("PUT",photo_path,headers={**headers,"Content-Type":"image/png"},content=body).json()
        downloaded = request("GET",photo_path,headers=headers).content
        assert downloaded == body and replay["version"] == ready["version"]
        issue = request("POST",prefix+"issues",201,headers=headers,json={"id":str(uuid4()),
            "pasture_id":registry["pasture_id"],"inspection_id":inspected["id"],"title":"Навчальна ручна проблема",
            "opened_at":(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat()}).json()
        issue_path = prefix+f'issues/{issue["id"]}'
        resolved = request("PATCH",issue_path,headers={**headers,"If-Match":'"1"'},
            json={"status":"resolved","note":"Виправлено під час навчального огляду"}).json()
        request("POST",issue_path+"/events",201,headers={**headers,"If-Match":f'"{resolved["version"]}"'},
            json={"id":str(uuid4()),"note":"Результат перевірено"})
        events = request("GET",issue_path+"/events",headers=headers).json()["items"]
        return {"farm_id":str(identity.farm_id),"inspection_id":inspected["id"],"photo_id":photo["id"],
            "photo_state":ready["upload_state"],"download_matches":downloaded==body,"photo_replay_version":replay["version"],
            "issue_id":issue["id"],"issue_status":resolved["status"],"event_kinds":[e["event_kind"] for e in events]}


def main():
    parser=argparse.ArgumentParser(description="Локальний приклад огляду, фото й проблеми")
    parser.add_argument("--base-url",default="http://127.0.0.1:8000")
    parser.add_argument("--ca-file")
    args=parser.parse_args()
    if os.environ.get("ENABLE_DEMO_BOOTSTRAP")!="1":
        parser.error("Потрібен ENABLE_DEMO_BOOTSTRAP=1 для локальної навчальної БД.")
    with Database() as database:
        result=run_field_scenario(args.base_url,database,ca_file=args.ca_file)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
