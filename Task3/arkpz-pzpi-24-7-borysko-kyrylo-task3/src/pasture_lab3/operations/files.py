"""Приватні артефакти поза Git; відхилення symlink/junction/hardlink."""
from pathlib import Path
import hashlib
import json
import os
import stat
import subprocess
from pydantic import BaseModel, ConfigDict
from pasture_db.photo_storage import LocalPhotoStore


class OperationError(Exception):
    pass


def private(path, directory=False):
    if os.name == 'nt':
        identity = os.environ.get('USERDOMAIN', '')+'\\'+os.environ['USERNAME']
        grant = identity+(':(OI)(CI)F' if directory else ':F')
        result = subprocess.run([str(Path(os.environ['SystemRoot'])/'System32/icacls.exe'), str(path),
            '/inheritance:r', '/grant:r', grant], capture_output=True, shell=False, timeout=15)
        if result.returncode:
            raise OperationError('PRIVATE_ACL_FAILED')
    else:
        path.chmod(0o700 if directory else 0o600)


def directory(path):
    path = Path(os.path.abspath(path))
    for node in reversed((path, *path.parents)):
        if not node.exists() and not node.is_symlink():
            node.mkdir(mode=0o700)
            private(node, True)
        LocalPhotoStore._safe_node(node, directory=True)
    return path


def outside_repository(path):
    path = Path(os.path.abspath(path))
    repository = Path(__file__).resolve().parents[5]
    if path == Path(path.anchor) or path.is_relative_to(repository):
        raise OperationError('PRIVATE_ROOT_REQUIRED')
    return path


def read_file(path, limit):
    path = Path(path)
    directory(path.parent)
    info = LocalPhotoStore._safe_node(path)
    if info.st_size > limit:
        raise OperationError('ARTIFACT_TOO_LARGE')
    fd=os.open(path,os.O_RDONLY|getattr(os,'O_BINARY',0)|getattr(os,'O_NOFOLLOW',0))
    with os.fdopen(fd,'rb') as stream:
        opened = os.fstat(stream.fileno())
        if (info.st_dev, info.st_ino) != (opened.st_dev, opened.st_ino) or not stat.S_ISREG(opened.st_mode) or opened.st_nlink!=1:
            raise OperationError('ARTIFACT_CHANGED')
        body = stream.read(limit+1)
    if len(body) > limit:
        raise OperationError('ARTIFACT_TOO_LARGE')
    return body


def write_file(path, body):
    directory(path.parent)
    with path.open('xb') as stream:
        private(path)
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def digest(body):
    return hashlib.sha256(body).hexdigest()


def file_digest(path, limit=1024*1024*1024):
    info = LocalPhotoStore._safe_node(path)
    if info.st_size > limit:
        raise OperationError('ARTIFACT_TOO_LARGE')
    result = hashlib.sha256()
    fd=os.open(path,os.O_RDONLY|getattr(os,'O_BINARY',0)|getattr(os,'O_NOFOLLOW',0))
    with os.fdopen(fd,'rb') as stream:
        opened=os.fstat(stream.fileno())
        if (info.st_dev,info.st_ino)!=(opened.st_dev,opened.st_ino) or not stat.S_ISREG(opened.st_mode) or opened.st_nlink!=1:
            raise OperationError('ARTIFACT_CHANGED')
        for block in iter(lambda: stream.read(1024*1024), b''):
            result.update(block)
    return result.hexdigest(), info.st_size


class OpsConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')
    root: Path
    pg_bin: Path | None = None
    pg_container: str | None = None

    @classmethod
    def from_env(cls):
        root = os.environ.get('OPS_ROOT')
        if not root:
            return None
        return cls(root=outside_repository(root), pg_bin=os.environ.get('OPS_PG_BIN') or None,
                   pg_container=os.environ.get('OPS_PG_CONTAINER') or None)

    def folder(self, kind):
        if kind not in {'backups', 'staging', 'exports', 'tls'}:
            raise OperationError('INVALID_ARTIFACT_KIND')
        return directory(outside_repository(self.root)/kind)
