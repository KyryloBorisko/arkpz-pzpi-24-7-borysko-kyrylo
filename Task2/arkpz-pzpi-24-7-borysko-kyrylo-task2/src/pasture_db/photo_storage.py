"""Приватні незмінні файли: без клієнтських шляхів та публічного web-кореня."""
from io import BytesIO
from pathlib import Path
import hashlib
import os
import re
import stat
import tempfile
import struct
import warnings

from PIL import Image, UnidentifiedImageError
from .api_errors import ApiError

MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PHOTO_PIXELS = 20_000_000


def unavailable():
    return ApiError(503, "PHOTO_STORAGE_UNAVAILABLE", "Приватне сховище фото недоступне або файл пошкоджено.")


def validate_image(body, mime_type):
    """Перевірити формат і повністю декодувати, не змінюючи підписані хешем байти."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(body), formats=["JPEG", "PNG"]) as image:
                if Image.MIME[image.format] != mime_type:
                    raise ApiError(415, "PHOTO_MIME_MISMATCH", "MIME не збігається з фактичним форматом.")
                if image.width * image.height > MAX_PHOTO_PIXELS:
                    raise ApiError(422, "PHOTO_IMAGE_LIMIT", "Потрібне статичне зображення до 20 млн пікселів.")
                image.verify()
            with Image.open(BytesIO(body), formats=["JPEG", "PNG"]) as decoded:
                if getattr(decoded, "n_frames", 1) != 1:
                    raise ApiError(422, "PHOTO_IMAGE_LIMIT", "Потрібне статичне зображення.")
                decoded.load()
                if 34853 in decoded.getexif():
                    raise ApiError(422, "PHOTO_GPS_METADATA", "Очистіть GPS-EXIF перед обчисленням SHA-256.")
    except ApiError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, RuntimeError, TypeError,
            KeyError, IndexError, OverflowError, struct.error, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ApiError(422, "PHOTO_INVALID_IMAGE", "Файл не є справним JPEG/PNG.") from None


class LocalPhotoStore:
    def __init__(self, root):
        self.root = Path(os.path.abspath(root))

    @staticmethod
    def _safe_node(path, *, directory=False):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
            raise unavailable()
        if directory:
            if not stat.S_ISDIR(info.st_mode):
                raise unavailable()
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise unavailable()
        return info

    def path(self, key):
        if not re.fullmatch(r"[0-9a-f]{32}\.bin", key):
            raise unavailable()
        # Не resolve(): спершу треба побачити й відхилити symlink/junction.
        try:
            for node in reversed((self.root, *self.root.parents)):
                if not node.exists() and not node.is_symlink():
                    node.mkdir(mode=0o700)
                self._safe_node(node, directory=True)
            return self.root / key
        except OSError:
            raise unavailable() from None

    def _read(self, path):
        info = self._safe_node(path)
        if not 1 <= info.st_size <= MAX_PHOTO_BYTES:
            raise unavailable()
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as file:
            opened = os.fstat(file.fileno())
            if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 or (info.st_dev, info.st_ino) != (opened.st_dev, opened.st_ino):
                raise unavailable()
            body = file.read(MAX_PHOTO_BYTES + 1)
        if len(body) > MAX_PHOTO_BYTES:
            raise unavailable()
        return body

    def read(self, key, size, sha256):
        try:
            body = self._read(self.path(key))
            if len(body) != size or hashlib.sha256(body).hexdigest() != sha256:
                raise unavailable()
            return body
        except OSError:
            raise unavailable() from None

    def publish(self, key, body):
        """Публікація лише після перевірки; orphan після DB rollback безпечно повторюється."""
        temporary = None
        try:
            path = self.path(key)
            if path.exists() or path.is_symlink():
                if self._read(path) != body:
                    raise unavailable()
                return
            fd, temporary = tempfile.mkstemp(dir=self.root, prefix="upload-", suffix=".tmp")
            with os.fdopen(fd, "wb") as file:
                file.write(body)
                file.flush()
                os.fsync(file.fileno())
            self.path(key)  # Повторна перевірка кореня перед rename.
            os.replace(temporary, path)
            temporary = None
            # POSIX: закріпити rename каталогу перед commit БД. На Windows fsync(file)
            # і os.replace забезпечують завершений файл; гарантія збою живлення залежить від ФС.
            if os.name != "nt":
                directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        except OSError:
            raise unavailable() from None
        finally:
            if temporary is not None:
                try:
                    Path(temporary).unlink(missing_ok=True)
                except OSError:
                    pass  # Власний недоступний tmp не є ready і не видається клієнту.
