"""Перевірка незмінної локальної залежності без копіювання її коду."""
import hashlib
import json
from pathlib import Path
import pasture_db
from pasture_db.config import ConfigurationError


def check_core():
    project = Path(__file__).resolve().parents[2]
    core = Path(pasture_db.__file__).resolve().parents[2]
    reference = json.loads((project / "core-reference.json").read_text(encoding="utf-8"))
    expected = project.parents[1] / "Task2/arkpz-pzpi-24-7-borysko-kyrylo-task2"
    if core != expected.resolve():
        raise ConfigurationError("pasture-db має бути встановлений із локального Task2, без копії або підміни пакета.")
    files = [core / "pyproject.toml", core / "alembic/versions/0001_initial.py", *core.glob("src/**/*.py")]
    if {p.relative_to(core).as_posix() for p in files} != set(reference["sha256"]):
        raise ConfigurationError("Склад вихідних файлів локального Task2 змінився; перевірте зафіксовану основу.")
    for name, digest in reference["sha256"].items():
        file = core / name
        if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != digest:
            raise ConfigurationError(f"Локальна залежність Task2 змінилася: {name}; потрібне явне узгодження нової основи.")
    return core
