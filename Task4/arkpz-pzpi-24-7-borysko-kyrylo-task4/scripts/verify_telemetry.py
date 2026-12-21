"""Перевірка C++ векторів справжніми DTO/верифікатором Task2, без БД чи HTTP.

Спочатку pio test -e native; виконувати Python середовища Task2 з cryptography/Pydantic.
Опублікований RFC8032 seed — виключно тестовий, не credentials пристрою.
"""
import base64
import json
import sys
from pathlib import Path
from uuid import UUID

project = Path(__file__).resolve().parents[1]
repo = project.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(repo / "Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2/src"))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pasture_db.schemas import DirectBatch, RelayBatch
from pasture_db.telemetry import canonical_measurement, verify_measurement

test_key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(
    "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
))
vectors = [json.loads(line) for line in (project / ".local/telemetry-vectors.jsonl").read_text("utf-8").splitlines()]
assert len(vectors) == 4
for vector in vectors:
    wire = vector["wire"]
    batch = DirectBatch.model_validate({"station_id": wire["station_id"], "items": [wire["item"]]})
    row = batch.items[0].model_dump()
    payload = canonical_measurement(UUID(wire["farm_id"]), batch.station_id, row)
    assert payload == vector["canonical"].encode("ascii"), "C++/Python canonical bytes differ"
    signature = base64.b64decode(wire["item"]["signature"], validate=True)
    assert signature == test_key.sign(payload), "C++/Python deterministic signature differs"
    verify_measurement(bytes.fromhex(vector["public_key"]), signature, payload)
    for field, changed in (("value", "1.001"), ("deployment_id", "ffffffff-ffff-4fff-8fff-ffffffffffff")):
        tampered = {**row, field: changed}
        try:
            verify_measurement(bytes.fromhex(vector["public_key"]), signature,
                               canonical_measurement(UUID(wire["farm_id"]), batch.station_id, tampered))
        except ValueError:
            pass
        else:
            raise AssertionError("Tampered evidence accepted")
print("4 C++ vectors: DTO, exact canonical bytes, Ed25519 signatures and 8 tamper rejections OK. No HTTP/DB used.")
page = json.loads((project / ".local/ble-vector.json").read_text("utf-8"))
relay = RelayBatch.model_validate({"station_id": page["station_id"], "items": page["items"], "recovery_mode": False})
assert len(relay.items) == 2
for row in relay.items:
    verify_measurement(bytes.fromhex(page["test_public_key"]), row.signature,
                       canonical_measurement(UUID(page["farm_id"]), relay.station_id, row.model_dump()))
assert not {"seed", "token", "password"}.intersection(page)
print("BLE MTU=23 reassembly: A24 RelayBatch DTO and 2 original Ed25519 signatures OK. No HTTP/DB used.")
