"""Огляди, фото й проблеми через FastAPI на справжньому PostgreSQL."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import UUID, uuid4
import hashlib
import secrets

import pytest
from PIL import Image
from sqlalchemy import select, func
from sqlalchemy.exc import OperationalError

from test_api import api, credentials  # Спільні синтетичні користувачі/ізольовані savepoint.
from pasture_db.models import Inspection, Photo, Issue, IssueEvent, FarmChange
from pasture_db.photo_storage import LocalPhotoStore

pytestmark = pytest.mark.postgres


@pytest.fixture
def field(api, tmp_path):
    api.app.state.photos = LocalPhotoStore(tmp_path / "private")
    return api


def image_bytes(format="PNG", gps=False):
    target = BytesIO()
    kwargs = {}
    if gps:
        exif = Image.Exif()
        exif[34853] = {1: "N", 2: (49.0, 0.0, 0.0)}
        kwargs["exif"] = exif
    Image.new("RGB", (4, 4), (0, 90, 40)).save(target, format=format, **kwargs)
    return target.getvalue()


def inspection(field, role="worker", **changes):
    body = dict(id=str(uuid4()), pasture_id=str(field.pasture.id), water_point_id=str(field.water.id),
        occurred_at=(datetime.now(timezone.utc)-timedelta(minutes=3)).isoformat(), result="attention",
        comment="Перевірка кріплення", latitude="49.000000", longitude="36.000000")
    body.update(changes)
    response = field.client.post(field.base+"/inspections", json=body, headers=field.headers(role))
    assert response.status_code == 201, response.text
    return body, response.json()


def photo(field, inspection_id, body=None, mime="image/png", role="worker"):
    body = image_bytes() if body is None else body
    metadata = dict(id=str(uuid4()), mime_type=mime, size_bytes=len(body), sha256=hashlib.sha256(body).hexdigest(), captured_at=None)
    response = field.client.post(field.base+f"/inspections/{inspection_id}/photos", json=metadata, headers=field.headers(role))
    assert response.status_code == 201, response.text
    return metadata, body, response.json()


def upload(field, metadata, body, role="worker", mime=None):
    return field.client.put(field.base+f'/photos/{metadata["id"]}/content', content=body,
        headers={**field.headers(role), "Content-Type": mime or metadata["mime_type"]})


def problem(field, role="worker", **changes):
    body = dict(id=str(uuid4()), water_point_id=str(field.water.id), title="Пошкоджене кріплення",
        opened_at=(datetime.now(timezone.utc)-timedelta(minutes=3)).isoformat())
    body.update(changes)
    response = field.client.post(field.base+"/issues", json=body, headers=field.headers(role))
    assert response.status_code == 201, response.text
    return body, response.json()


def test_inspection_crud_replay_versions_and_coordinates(field):
    body, row = inspection(field)
    url = field.base+"/inspections/"+row["id"]
    worker = field.headers("worker")
    assert row["author_id"] == str(field.users["worker"].id)
    assert field.client.get(url, headers=worker).headers["etag"] == '"1"'
    assert field.client.post(field.base+"/inspections", headers=worker, json=body).status_code == 200
    assert field.client.post(field.base+"/inspections", headers=worker, json={**body,"result":"ok"}).status_code == 409
    assert field.client.patch(url, headers=worker, json={"result":"ok"}).status_code == 428
    headers = {**worker, "If-Match": '"1"'}
    for invalid in ({"author_id": str(field.users["admin"].id)}, {"occurred_at": body["occurred_at"]}, {"latitude": None}):
        assert field.client.patch(url, headers=headers, json=invalid).status_code == 422
    updated = field.client.patch(url, headers=headers, json={"result":"ok","comment":None})
    assert updated.status_code == 200 and updated.json()["version"] == 2
    assert field.client.patch(url, headers=headers, json={"result":"ok"}).status_code == 412
    assert field.client.delete(url, headers={**worker,"If-Match":'"2"'}).status_code == 204
    assert field.client.delete(url, headers=headers).status_code == 204
    assert field.client.get(url, headers=worker).status_code == 404


def test_inspection_roles_foreign_links_and_forged_author(field):
    body, row = inspection(field, role="admin")
    url = field.base+"/inspections/"+row["id"]
    worker = {**field.headers("worker"), "If-Match": '"1"'}
    assert field.client.patch(url, headers=worker, json={"result":"ok"}).status_code == 403
    assert field.client.delete(url, headers=worker).status_code == 403
    assert field.client.get(url, headers=field.headers("other")).status_code == 404
    assert field.client.get(url).status_code == 401
    for changes, status in (({"pasture_id":str(field.other_pasture.id)},404), ({"author_id":str(field.users["admin"].id)},422),
                             ({"occurred_at":(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()},422)):
        result = field.client.post(field.base+"/inspections", headers=field.headers("worker"), json={**body,"id":str(uuid4()),**changes})
        assert result.status_code == status


@pytest.mark.parametrize("format,mime", [("PNG","image/png"),("JPEG","image/jpeg")])
def test_private_photo_lifecycle_and_idempotent_upload(field, format, mime):
    _, row = inspection(field)
    metadata, body, _ = photo(field, row["id"], image_bytes(format), mime)
    url = field.base+"/photos/"+metadata["id"]
    worker = field.headers("worker")
    assert field.client.get(url+"/content", headers=worker).status_code == 409
    assert field.client.post(field.base+f'/inspections/{row["id"]}/photos', json=metadata, headers=worker).status_code == 200
    accepted = upload(field, metadata, body)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["upload_state"] == "ready" and accepted.json()["version"] == 2
    assert "storage_key" not in accepted.json()
    assert upload(field, metadata, body).json()["version"] == 2
    read = field.client.get(url+"/content", headers=field.headers("admin"))
    assert read.status_code == 200 and read.content == body
    assert read.headers["content-type"] == mime and "private" in read.headers["cache-control"]
    assert read.headers["x-content-type-options"] == "nosniff"
    assert field.client.get(url+"/content").status_code == 401
    assert field.client.get(url+"/content", headers=field.headers("other")).status_code == 404
    assert field.client.get(url, headers=worker).json()["size_bytes"] == len(body)
    assert len(field.client.get(field.base+f'/inspections/{row["id"]}/photos', headers=worker).json()["items"]) == 1
    assert field.client.delete(url, headers={**worker,"If-Match":'"1"'}).status_code == 412
    assert field.client.delete(url, headers={**worker,"If-Match":'"2"'}).status_code == 204
    assert field.client.delete(url, headers={**worker,"If-Match":'"1"'}).status_code == 204
    assert field.client.get(url+"/content", headers=worker).status_code == 404
    assert upload(field, metadata, body).status_code == 409
    assert len(list(field.app.state.photos.root.glob("*.bin"))) == 1  # Приватне збереження до ретенції.


@pytest.mark.parametrize("case,expected", [("mime",415),("hash",409),("invalid",422),("format",415),("gps",422)])
def test_photo_rejects_invalid_payload_and_remains_pending(field, case, expected):
    _, row = inspection(field)
    content = image_bytes("JPEG", gps=case=="gps") if case in {"format","gps"} else b"not an image" if case=="invalid" else image_bytes()
    mime = "image/jpeg" if case=="gps" else "image/png"
    metadata, body, _ = photo(field, row["id"], content, mime)
    response = upload(field, metadata, body+b"x" if case=="hash" else body, mime="image/jpeg" if case=="mime" else mime)
    assert response.status_code == expected, response.text
    if case=="gps":
        assert response.json()["error"]["code"] == "PHOTO_GPS_METADATA"
    with field.factory() as session:
        assert session.get(Photo, UUID(metadata["id"])).upload_state == "pending"
    assert not field.app.state.photos.root.exists()


def test_photo_limits_metadata_roles_and_path_input(field):
    _, row = inspection(field, role="admin")
    metadata = dict(id=str(uuid4()),mime_type="image/png",size_bytes=11*1024*1024,sha256="0"*64)
    path = field.base+f'/inspections/{row["id"]}/photos'
    assert field.client.post(path, json=metadata, headers=field.headers("worker")).status_code == 403
    assert field.client.post(path, json=metadata, headers=field.headers()).status_code == 413
    assert field.client.post(path, json={**metadata,"size_bytes":1,"storage_key":"../../secret"}, headers=field.headers()).status_code == 422
    assert field.client.post(path, json={**metadata,"size_bytes":1,"sha256":"X"*64}, headers=field.headers()).status_code == 422
    metadata, body, _ = photo(field, row["id"], role="admin")
    assert upload(field, metadata, body, role="worker").status_code == 403
    assert field.client.delete(field.base+f'/photos/{metadata["id"]}',headers={**field.headers("worker"),"If-Match":'"1"'}).status_code == 403
    too_large = field.client.put(field.base+f'/photos/{metadata["id"]}/content', content=b"x"*(10*1024*1024+1),
        headers={**field.headers(),"Content-Type":"image/png"})
    assert too_large.status_code == 413


def test_inspection_delete_cascades_photo_tombstones(field):
    _, row = inspection(field)
    metadata, body, _ = photo(field,row["id"])
    assert upload(field,metadata,body).status_code == 200
    assert field.client.delete(field.base+f'/inspections/{row["id"]}',headers={**field.headers("worker"),"If-Match":'"1"'}).status_code == 204
    assert field.client.get(field.base+f'/photos/{metadata["id"]}/content',headers=field.headers("worker")).status_code == 404
    assert upload(field,metadata,body).status_code == 409
    with field.factory() as session:
        assert session.get(Photo,UUID(metadata["id"])).deleted_at is not None
        tombstones = session.scalars(select(FarmChange.resource_type).where(FarmChange.farm_id==field.farm.id,FarmChange.operation=="delete")).all()
        assert set(tombstones)=={"inspection","photo"}


def test_photo_storage_failure_rolls_back_and_retry_succeeds(field, monkeypatch):
    _, row = inspection(field)
    metadata, body, _ = photo(field,row["id"])
    import pasture_db.photo_storage as module
    original = module.os.replace
    def fail(*args):
        raise OSError("synthetic disk failure")
    monkeypatch.setattr(module.os,"replace",fail)
    assert upload(field,metadata,body).status_code == 503
    assert list(field.app.state.photos.root.iterdir()) == []
    assert field.client.get(field.base+f'/photos/{metadata["id"]}',headers=field.headers("worker")).json()["upload_state"] == "pending"
    monkeypatch.setattr(module.os,"replace",original)
    assert upload(field,metadata,body).status_code == 200


def test_database_commit_failure_leaves_private_file_for_safe_retry(field, monkeypatch):
    _, row = inspection(field)
    metadata, body, _ = photo(field,row["id"])
    from sqlalchemy import event
    session_class = field.factory.class_
    def fail_commit(session):
        if session.info.get("simulate_commit_failure"):
            raise OperationalError("synthetic",None,RuntimeError("commit failed"))
    def mark(session, flush_context, instances):
        if any(isinstance(item,Photo) and item.upload_state=="ready" for item in session.dirty):
            session.info["simulate_commit_failure"]=True
    event.listen(session_class,"before_flush",mark)
    event.listen(session_class,"before_commit",fail_commit)
    try:
        result=upload(field,metadata,body)
        assert result.status_code == 503, result.text
    finally:
        event.remove(session_class,"before_flush",mark)
        event.remove(session_class,"before_commit",fail_commit)
    assert len(list(field.app.state.photos.root.glob("*.bin"))) == 1
    assert field.client.get(field.base+f'/photos/{metadata["id"]}/content',headers=field.headers("worker")).status_code == 409
    assert upload(field,metadata,body).json()["version"] == 2


def test_ready_file_corruption_missing_and_unsafe_storage_key_are_not_served(field):
    _, row=inspection(field)
    metadata,body,_=photo(field,row["id"])
    assert upload(field,metadata,body).status_code == 200
    with field.factory() as session:
        key=session.get(Photo,UUID(metadata["id"])).storage_key
    path=field.app.state.photos.root/key
    path.write_bytes(b"corrupt")
    url=field.base+f'/photos/{metadata["id"]}/content'
    assert field.client.get(url,headers=field.headers()).status_code == 503
    path.unlink()  # Тільки власний файл у tmp_path цього тесту.
    assert field.client.get(url,headers=field.headers()).status_code == 503
    with field.factory.begin() as session:
        session.get(Photo,UUID(metadata["id"])).storage_key="../outside"
    assert field.client.get(url,headers=field.headers()).status_code == 503


def test_issue_lifecycle_events_and_comment_replay(field):
    _, ins=inspection(field)
    body,row=problem(field,inspection_id=ins["id"])
    url=field.base+"/issues/"+row["id"]
    worker=field.headers("worker")
    assert row["source"]=="manual" and row["reported_by"]==str(field.users["worker"].id)
    assert field.client.post(field.base+"/issues",json=body,headers=worker).status_code==200
    assert field.client.get(url,headers=worker).status_code==200
    events=field.client.get(url+"/events",headers=worker).json()["items"]
    assert len(events)==1 and events[0]["event_kind"]=="created"
    changed=field.client.patch(url,json={"status":"resolved","note":"Відремонтовано"},headers={**worker,"If-Match":'"1"'})
    assert changed.status_code==200 and changed.json()["resolved_at"] is not None
    assert field.client.patch(url,json={"status":"open"},headers={**worker,"If-Match":'"1"'}).status_code==412
    changed=field.client.patch(url,json={"status":"open"},headers={**worker,"If-Match":'"2"'})
    assert changed.status_code==200 and changed.json()["resolved_at"] is None
    command={"id":str(uuid4()),"note":"Матеріали доставлено"}
    headers={**worker,"If-Match":'"3"'}
    assert field.client.post(url+"/events",json=command,headers=headers).status_code==201
    assert field.client.post(url+"/events",json=command,headers=headers).status_code==200
    assert field.client.post(url+"/events",json={**command,"note":"Інший текст"},headers=headers).status_code==409
    events=field.client.get(url+"/events",headers=worker).json()["items"]
    assert [e["event_kind"] for e in events]==["created","status_changed","status_changed","commented"]
    assert events[1]["note"]=="Відремонтовано"
    assert field.client.get(url,headers=worker).json()["version"]==4
    assert field.client.delete(url,headers={**worker,"If-Match":'"4"'}).status_code==204
    assert field.client.delete(url,headers=headers).status_code==204
    assert field.client.get(url,headers=worker).status_code==404


def test_issue_role_checks_transitions_targets_and_isolation(field):
    body,row=problem(field,role="admin")
    worker={**field.headers("worker"),"If-Match":'"1"'}
    url=field.base+"/issues/"+row["id"]
    assert field.client.patch(url,json={"title":"Підміна"},headers=worker).status_code==403
    assert field.client.delete(url,headers=worker).status_code==403
    assert field.client.patch(url,json={"status":"in_progress"},headers=worker).status_code==200
    assert field.client.get(url,headers=field.headers("other")).status_code==404
    for changes,expected in (({"source":"rule"},422),({"pasture_id":str(field.pasture.id)},422),
                              ({"water_point_id":None},422),({"water_point_id":None,"pasture_id":str(field.other_pasture.id)},404)):
        response=field.client.post(field.base+"/issues",json={**body,"id":str(uuid4()),**changes},headers=field.headers("worker"))
        assert response.status_code==expected
    assert field.client.patch(url,json={"status":"in_progress","note":"same"},headers={**worker,"If-Match":'"2"'}).status_code==422
    _,ins=inspection(field)
    response=field.client.post(field.base+"/issues",json={**body,"id":str(uuid4()),"water_point_id":None,
        "station_id":str(field.station.id),"inspection_id":ins["id"]},headers=field.headers("worker"))
    assert response.status_code==422


def test_field_pagination_filters_and_parent_bound_cursors(field):
    worker=field.headers("worker")
    for _ in range(3):
        inspection(field)
        problem(field)
    for resource,filters in (("inspections",{"water_point_id":str(field.water.id)}),("issues",{"status":"open"})):
        response=field.client.get(field.base+"/"+resource,params={**filters,"limit":1},headers=worker)
        assert response.status_code==200, response.text
        items=response.json()["items"]
        cursor=response.json()["next_cursor"]
        while cursor:
            response=field.client.get(field.base+"/"+resource,params={"cursor":cursor,"limit":1},headers=worker)
            assert response.status_code==200,response.text
            items+=response.json()["items"]
            cursor=response.json()["next_cursor"]
        assert len({x["id"] for x in items})==3
    _,i=inspection(field)
    _,j=inspection(field)
    for _ in range(2): photo(field,i["id"])
    url=field.base+f'/inspections/{i["id"]}/photos'
    cursor=field.client.get(url,params={"limit":1},headers=worker).json()["next_cursor"]
    assert field.client.get(field.base+f'/inspections/{j["id"]}/photos',params={"cursor":cursor},headers=worker).status_code==400
    assert field.client.get(url,params={"cursor":cursor,"limit":1},headers=worker).status_code==200


def test_issue_and_event_rollback_when_event_creation_fails(field,monkeypatch):
    _,row=problem(field)
    from pasture_db.repositories import Repository
    def fail(*args,**kwargs):
        raise ValueError("synthetic event failure")
    monkeypatch.setattr(Repository,"_event",fail)
    response=field.client.patch(field.base+"/issues/"+row["id"],json={"status":"resolved"},
        headers={**field.headers("worker"),"If-Match":'"1"'})
    assert response.status_code==422
    with field.factory() as session:
        issue=session.get(Issue,UUID(row["id"]))
        assert issue.status=="open" and issue.version==1 and issue.resolved_at is None
        assert session.scalar(select(func.count()).select_from(IssueEvent).where(IssueEvent.issue_id==issue.id))==1


def test_valid_photo_larger_than_json_limit(field):
    _,row=inspection(field)
    buffer=BytesIO()
    Image.frombytes("RGB",(700,700),secrets.token_bytes(700*700*3)).save(buffer,format="PNG")
    assert 1024*1024<len(buffer.getvalue())<10*1024*1024
    metadata,body,_=photo(field,row["id"],buffer.getvalue())
    assert upload(field,metadata,body).status_code==200
    assert field.client.get(field.base+f'/photos/{metadata["id"]}/content',headers=field.headers()).content==body


def test_inspection_delete_rolls_back_photo_tombstones_on_error(field,monkeypatch):
    _,row=inspection(field)
    metadata,body,_=photo(field,row["id"])
    from pasture_db import repositories
    original=repositories.record_change
    def fail_after_photo(session,farm,resource,*args,**kwargs):
        if resource=="inspection" and kwargs.get("deleted"):
            raise ValueError("synthetic failure after photo tombstone")
        return original(session,farm,resource,*args,**kwargs)
    monkeypatch.setattr(repositories,"record_change",fail_after_photo)
    result=field.client.delete(field.base+f'/inspections/{row["id"]}',headers={**field.headers("worker"),"If-Match":'"1"'})
    assert result.status_code==422
    with field.factory() as session:
        assert session.get(Inspection,UUID(row["id"])).deleted_at is None
        assert session.get(Photo,UUID(metadata["id"])).deleted_at is None
        assert session.scalar(select(func.count()).select_from(FarmChange).where(FarmChange.farm_id==field.farm.id,FarmChange.operation=="delete"))==0


def test_invalid_issue_transition_does_not_create_event(field):
    _,row=problem(field)
    url=field.base+"/issues/"+row["id"]
    worker=field.headers("worker")
    assert field.client.patch(url,json={"status":"resolved"},headers={**worker,"If-Match":'"1"'}).status_code==200
    assert field.client.patch(url,json={"status":"in_progress"},headers={**worker,"If-Match":'"2"'}).status_code==422
    assert field.client.post(url+"/events",json={"id":str(uuid4()),"note":"Стара версія"},headers={**worker,"If-Match":'"1"'}).status_code==412
    assert field.client.get(url,headers=worker).json()["version"]==2
    assert len(field.client.get(url+"/events",headers=worker).json()["items"])==2
