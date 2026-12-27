"""Перевірки окремого Compose-стенда Task5. Дані створюються лише в тестовому проєкті."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import ssl
from urllib.parse import unquote
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]
CSRF = re.compile(r'name="csrf_token" value="([^"]+)"')
FORM_ID = re.compile(r'name="id" value="([^"]+)"')
PHOTOS = re.compile(r'<img src="([^"]+photo=[^"]+)"')
TIMES = re.compile(r'<time datetime="([^"]+)">')
EMAIL = {"admin": "admin@example.invalid", "worker": "worker@example.invalid", "operator": "operator@example.invalid"}


def check(condition, name):
    if not condition:
        raise AssertionError(name)
    print("OK", name, flush=True)


def login(browser, profile, kind):
    challenge = browser.get("/login")
    assert challenge.status_code == 200
    password = (profile / "secrets" / ("demo_" + kind)).read_text("ascii").strip()
    response = browser.post("/login", data={"email": EMAIL[kind], "password": password,
                                           "csrf_token": CSRF.search(challenge.text)[1]})
    assert response.status_code == 303, "Демо-вхід відхилено"
    return password


def run(project, https_port, http_port, previous=False):
    if not re.fullmatch(r"pasture-lab5-check(?:-[a-z0-9]+)*", project):
        raise ValueError("Перевірки дозволені тільки на окремому проєкті pasture-lab5-check.")
    profile = ROOT / "deploy/.local" / project
    origin = f"https://127.0.0.1:{https_port}"
    context = ssl.create_default_context(cafile=str(profile / "local-ca.pem"))
    checkpoint = ROOT / "app/build" / (project + "-checkpoint.json")
    with httpx.Client(base_url=origin, verify=context, trust_env=False, timeout=25) as web:
        check(web.get("/_ready").status_code == 200, "HTTPS з локальним CA та готовність PostgreSQL")
        with httpx.Client(base_url=f"http://127.0.0.1:{http_port}", trust_env=False) as local:
            check(local.get("/login").status_code == 200, "локальний HTTP через gateway")
            check(local.get("/login", headers={"Host": "unexpected.invalid"}).status_code == 421,
                  "сторонній Host відхилено")
        schema = web.get("/openapi.json").raise_for_status().json()
        operations = sum(1 for methods in schema["paths"].values() for item in methods.values()
                         if isinstance(item, dict) and "operationId" in item)
        check(operations == 91, "91 наявна REST-операція")
        password = login(web, profile, "worker")
        token = web.post("/api/v1/auth/token", data={"username": EMAIL["worker"], "password": password}).raise_for_status().json()["access_token"]
        headers = {"Authorization": "Bearer " + token}
        farm = web.get("/api/v1/farms", headers=headers).raise_for_status().json()["items"][0]["id"]
        pastures = web.get(f"/api/v1/farms/{farm}/pastures", headers=headers).raise_for_status().json()["items"]
        target = "pasture:" + pastures[0]["id"]
        params = {"farm_id": farm}
        check(web.get("/stations", params=params).status_code == 200, "наявний вебклієнт")
        plans = web.get("/inspections", params=params)
        check(plans.status_code == 200 and "Історія планів" in plans.text and "Виконані огляди" in plans.text,
              "вкладка планів та навігація")
        list_params = params | {"tab": "completed"}
        listing = web.get("/inspections", params=list_params)
        times = [datetime.fromisoformat(value) for value in TIMES.findall(listing.text)]
        check(listing.status_code == 200 and len(times) >= 3 and times == sorted(times, reverse=True), "картки від нових до старих")
        check("Широта" in listing.text and "Працівник" in listing.text, "координати та виконавець")
        photo = PHOTOS.search(listing.text)[1].replace("&amp;", "&")
        image = web.get(photo)
        check(image.status_code == 200 and image.headers["Content-Type"] == "image/png"
              and "no-store" in image.headers["Cache-Control"], "приватне фото")
        photo_hash = hashlib.sha256(image.content).hexdigest()
        with httpx.Client(base_url=origin, verify=context, trust_env=False) as anon:
            check(anon.get(photo).status_code == 303, "анонімний доступ до фото заборонено")
            login(anon, profile, "operator")
            check(anon.get(photo).status_code in {403, 404}, "оператор без членства не бачить фото")
        if previous:
            expected = json.loads(checkpoint.read_text("utf8"))
            check(expected["comment"] in listing.text and expected["photo_sha256"] == photo_hash,
                  "огляд та незмінне фото збережено після зупинки й запуску")
            return

        marker = "Task5 перевірка " + uuid4().hex[:12]
        form = web.get("/inspections", params=list_params | {"new": 1})
        fields = {"farm_id": farm, "target": target, "id": FORM_ID.search(form.text)[1],
                  "occurred_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M"),
                  "result": "unavailable", "comment": marker, "latitude": "49.123456", "longitude": "36.123456"}
        check(web.post("/farm-actions/inspection-create", data=fields | {"csrf_token": "bad"}).status_code == 403,
              "CSRF блокує створення")
        response = web.post("/farm-actions/inspection-create", data=fields | {"csrf_token": CSRF.search(form.text)[1]})
        check(response.status_code == 303 and "tab=completed" in response.headers["location"], "створення огляду працівником")
        filtered = web.get("/inspections", params=list_params | {"target": target, "result": "unavailable"})
        check(filtered.status_code == 200 and marker in filtered.text and len(TIMES.findall(filtered.text)) == 1,
              "комбінована фільтрація об’єкта й результату")
        other = web.get("/inspections", params=list_params | {"result": "ok"})
        check(marker not in other.text, "інший результат виключає тестову картку")

        issue_form = web.get("/inspections", params=params | {"tab": "issues", "new": 1})
        issue_id = FORM_ID.search(issue_form.text)[1]
        response = web.post("/farm-actions/issue-create", data={"farm_id": farm, "id": issue_id, "target": target,
                            "title": marker, "opened_at": fields["occurred_at"], "csrf_token": CSRF.search(issue_form.text)[1]})
        check(response.status_code == 303 and "tab=issues" in response.headers["location"], "окрема форма проблеми")
        issue = web.get(f"/api/v1/farms/{farm}/issues/{issue_id}", headers=headers).raise_for_status().json()
        response = web.post("/farm-actions/issue-update", data={"farm_id": farm, "record_id": issue_id, "status": "in_progress",
                            "expected_version": issue["version"], "note": "Перевірено на Task5",
                            "csrf_token": CSRF.search(issue_form.text)[1]})
        history = web.get("/inspections", params=params | {"tab": "issues"})
        check(response.status_code == 303 and marker in history.text and "Перевірено на Task5" in history.text,
              "зміна стану і історія проблеми")

        with httpx.Client(base_url=origin, verify=context, trust_env=False, timeout=25) as admin:
            login(admin, profile, "admin")
            plan = admin.get("/inspections", params=params)
            plan_id = re.search(r'name="plan_id" value="([^"]+)"', plan.text)[1]
            reply = admin.post("/farm-actions/llm", data={"farm_id": farm, "plan_id": plan_id,
                               "id": str(uuid4()), "csrf_token": CSRF.search(plan.text)[1]})
            displayed = admin.get("/inspections", params=params | {"plan": plan_id})
            check(reply.status_code == 303 and "Резервний режим за правилами" in displayed.text, "збережений LLM fallback")
        checkpoint.write_text(json.dumps({"comment": marker, "photo_sha256": photo_hash}), "utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="pasture-lab5-check")
    parser.add_argument("--https-port", type=int, default=18445)
    parser.add_argument("--http-port", type=int, default=18085)
    parser.add_argument("--previous", action="store_true")
    args = parser.parse_args()
    run(args.project, args.https_port, args.http_port, args.previous)

