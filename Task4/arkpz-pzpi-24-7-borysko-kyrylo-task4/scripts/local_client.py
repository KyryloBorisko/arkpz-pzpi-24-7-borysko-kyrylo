"""Локальний HTTPS-адаптер; телеметрія, LittleFS-формат і квитанції — спільне C++ ядро.

Секрети передаються executable через stdin, ніколи через argv/логи. Один координатор
керує каталогом черги; паралельно запускати інший процес для тієї самої черги не можна.
"""
import http.client
import json
from pathlib import Path
import ssl
import subprocess
from urllib.parse import urlsplit

PROJECT = Path(__file__).resolve().parents[1]


def core(root, action, identity=None, **values):
    executable = PROJECT / ".pio/build/integration" / ("program.exe" if __import__('os').name == 'nt' else "program")
    command = {"root": root, "action": action, **(identity or {}), **values}
    process = subprocess.run([str(executable)], input=json.dumps(command).encode("ascii"),
                             cwd=PROJECT, capture_output=True, timeout=20, shell=False)
    if process.returncode:
        raise RuntimeError("C++ CORE_REJECTED (credentials not logged)")
    return json.loads(process.stdout)


def post(base_url, batch, token, ca_file):
    url = urlsplit(base_url)
    if (url.scheme != "https" or url.hostname not in {"localhost", "127.0.0.1"} or
            url.username or url.password or url.query or url.fragment or url.path not in {"", "/"}):
        raise ValueError("Лише локальний HTTPS endpoint, без credentials у URL.")
    context = ssl.create_default_context(cafile=str(ca_file))
    connection = http.client.HTTPSConnection(url.hostname, url.port or 443, timeout=5, context=context)
    try:
        connection.request("POST", "/api/v1/iot/measurements:batch", json.dumps(batch, separators=(",", ":")).encode("ascii"),
                           {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        response = connection.getresponse()
        body = response.read(4097)
        if len(body) > 4096 or response.getheader("Content-Type", "").split(";", 1)[0].lower() != "application/json":
            return response.status, None
        try:
            return response.status, json.loads(body)
        except (UnicodeDecodeError, ValueError):
            return response.status, None
    except ssl.SSLError:
        return -2, None  # Перевірка CA/hostname/строку або TLS negotiation; без insecure fallback.
    except (OSError, http.client.HTTPException):
        return -1, None
    finally:
        connection.close()


def send(root, identity, base_url, token, ca_file):
    prepared = core(root, "prepare", identity)
    status, response = post(base_url, prepared["batch"], token, ca_file)
    result = core(root, "confirm", identity, sent=prepared["batch"], status=status, response=response)
    return status, result
