"""Повний образ Wokwi: bootloader + partitions + app + порожнє LittleFS.

Запускати після pio run та pio run -t buildfs. Жодного запису на пристрій.
"""
import os
import subprocess
import sys
from pathlib import Path

project = Path(__file__).resolve().parents[1]
build = project / ".pio/build/esp32dev"
core = Path(os.environ.get("PLATFORMIO_CORE_DIR", Path.home() / ".platformio"))
tool = core / "packages/tool-esptoolpy/esptool.py"
images = ["bootloader.bin", "partitions.bin", "firmware.bin", "littlefs.bin"]
for path in [tool, *(build / name for name in images)]:
    if not path.is_file():
        raise SystemExit(f"Відсутній файл складання: {path.name}; виконайте pio run та pio run -t buildfs.")
subprocess.run([
    sys.executable, str(tool), "--chip", "esp32", "merge_bin",
    "-o", str(build / "firmware.merged.bin"), "--flash_mode", "dio",
    "--flash_freq", "40m", "--flash_size", "4MB",
    "0x1000", str(build / images[0]), "0x8000", str(build / images[1]),
    "0x10000", str(build / images[2]), "0x210000", str(build / images[3]),
], check=True, cwd=project)
print("Створено .pio/build/esp32dev/firmware.merged.bin (локальний початковий образ; не Git).")
