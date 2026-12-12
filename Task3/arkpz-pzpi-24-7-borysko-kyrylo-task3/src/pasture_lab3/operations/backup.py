"""Один pg_export_snapshot для dump і ready-фото; restore тільки порожньої offline БД."""
from datetime import datetime, timezone
from pathlib import Path
import json
import os
from uuid import uuid4
from sqlalchemy import text
from pasture_db.photo_storage import LocalPhotoStore
from .files import directory, outside_repository, read_file, write_file, encoded, digest, file_digest, OperationError
from .pgtools import PgTools

HEAD = '0005_lab3_llm'
RESTORE_NAMES = {'pasture_lab3_restore', 'pasture_lab3_restore_test'}


def create_backup(database, photo_root, config, artifact_id):
    stage = config.folder('staging')/str(artifact_id)
    stage.mkdir(mode=0o700)
    directory(stage/'photos')
    with database.engine.connect().execution_options(isolation_level='REPEATABLE READ') as connection:
        with connection.begin():
            if connection.scalar(text('SELECT version_num FROM alembic_version')) != HEAD:
                raise OperationError('SCHEMA_INCOMPATIBLE')
            snapshot = connection.scalar(text('SELECT pg_export_snapshot()'))
            rows = connection.execute(text("SELECT storage_key,size_bytes,sha256 FROM photos WHERE upload_state='ready' ORDER BY storage_key")).all()
            if len(rows)>1000 or sum(row.size_bytes for row in rows)>1024*1024*1024:
                raise OperationError('BACKUP_PHOTO_LIMIT')
            files = []
            store = LocalPhotoStore(photo_root)
            for row in rows:
                body = store.read(row.storage_key, row.size_bytes, row.sha256)
                write_file(stage/'photos'/row.storage_key, body)
                files.append(dict(key=row.storage_key,size=row.size_bytes,sha256=row.sha256))
            PgTools(config).dump(database.engine, snapshot, stage/'database.dump')
    sha, size = file_digest(stage/'database.dump')
    manifest = dict(format='pasture-backup-v1',schema=HEAD,postgres_major=16,created_at=datetime.now(timezone.utc).isoformat(),
                    source_database=database.engine.url.database,database={'size':size,'sha256':sha},photos=files)
    body = encoded(manifest)
    write_file(stage/'manifest.json',body)
    write_file(stage/'manifest.sha256',digest(body).encode('ascii'))
    target = config.folder('backups')/str(artifact_id)
    if target.exists():
        raise OperationError('ARTIFACT_EXISTS')
    os.replace(stage,target)
    return dict(artifact_id=str(artifact_id),sha256=digest(body),photos=len(files),schema=HEAD)


def verify_backup(bundle):
    bundle = Path(bundle)
    body = read_file(bundle/'manifest.json',1024*1024)
    if digest(body) != read_file(bundle/'manifest.sha256',64).decode('ascii'):
        raise OperationError('BACKUP_CHECKSUM')
    manifest = json.loads(body)
    if manifest.get('format')!='pasture-backup-v1' or manifest.get('schema')!=HEAD or manifest.get('postgres_major')!=16:
        raise OperationError('SCHEMA_INCOMPATIBLE')
    expected = manifest['database']
    sha,size=file_digest(bundle/'database.dump')
    if sha!=expected['sha256'] or size!=expected['size']:
        raise OperationError('BACKUP_CHECKSUM')
    if len(manifest['photos'])>1000:
        raise OperationError('BACKUP_PHOTO_LIMIT')
    seen=set()
    for photo in manifest['photos']:
        import re
        key=photo['key']
        if not re.fullmatch(r'[0-9a-f]{32}\.bin',key) or key in seen:
            raise OperationError('BACKUP_PATH_INVALID')
        seen.add(key)
        LocalPhotoStore(bundle/'photos').read(key,photo['size'],photo['sha256'])
    return manifest


def restore_backup(target_engine, bundle, photo_target, config, *, confirmation, source_url, source_photos):
    name=target_engine.url.database
    if name not in RESTORE_NAMES or confirmation!='RESTORE:'+name:
        raise OperationError('RESTORE_CONFIRMATION_REQUIRED')
    if set(target_engine.url.query)-{'sslmode','sslrootcert'}:
        raise OperationError('RESTORE_TARGET_INVALID')
    source_identity=(source_url.host,source_url.port or 5432,source_url.database)
    if (target_engine.url.host,target_engine.url.port or 5432,name)==source_identity:
        raise OperationError('RESTORE_SOURCE_FORBIDDEN')
    target=outside_repository(photo_target)
    original=Path(source_photos).absolute()
    if target==original or target.is_relative_to(original) or original.is_relative_to(target) or target.exists():
        raise OperationError('RESTORE_PHOTO_TARGET_NOT_NEW')
    manifest=verify_backup(bundle)
    with target_engine.connect() as connection:
        if connection.scalar(text('SELECT current_database()'))!=name:
            raise OperationError('RESTORE_TARGET_INVALID')
        objects=connection.scalar(text("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname<>'information_schema'"))
        functions=connection.scalar(text("SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname<>'information_schema'"))
        if objects or functions:
            raise OperationError('RESTORE_TARGET_NOT_EMPTY')
    stage=directory(target.parent)/(target.name+'.restore-'+uuid4().hex)
    directory(stage)
    for photo in manifest['photos']:
        body=LocalPhotoStore(Path(bundle)/'photos').read(photo['key'],photo['size'],photo['sha256'])
        write_file(stage/photo['key'],body)
    PgTools(config).restore(target_engine,Path(bundle)/'database.dump')
    with target_engine.begin() as connection:
        if connection.scalar(text('SELECT version_num FROM alembic_version'))!=HEAD:
            raise OperationError('SCHEMA_INCOMPATIBLE')
        # Не відновлювати чергу як автоматичні команди та не воскресити старі bearer tokens.
        connection.execute(text("UPDATE maintenance_jobs SET state='cancelled',completed_at=now(),lease_owner=NULL,lease_expires_at=NULL,error_code='RESTORED_OFFLINE' WHERE state IN ('pending','running')"))
        connection.execute(text("INSERT INTO user_security_state(user_id,token_cutoff,security_version) SELECT id,extract(epoch FROM now())::bigint+2,1 FROM users ON CONFLICT(user_id) DO UPDATE SET token_cutoff=GREATEST(user_security_state.token_cutoff,EXCLUDED.token_cutoff),security_version=user_security_state.security_version+1,updated_at=now()"))
        connection.execute(text("UPDATE admin_web_sessions SET revoked_at=now() WHERE revoked_at IS NULL"))
        connection.execute(text("UPDATE stations SET token_digest=NULL,is_active=false,version=version+1,updated_at=now()"))
        from sqlalchemy.orm import Session
        from pasture_db.models import Station, Farm
        from pasture_db.repositories import record_change
        with Session(bind=connection,join_transaction_mode='create_savepoint') as session:
            for station in session.query(Station).all():
                record_change(session,session.get(Farm,station.farm_id),'station',station)
            session.commit()
        connection.execute(text("INSERT INTO audit_events(id,action,target_type,outcome,details) VALUES (:id,'operations.restore','database','success',CAST(:details AS jsonb))"),{'id':uuid4(),'details':json.dumps({'offline':True})})
    if target.exists():
        raise OperationError('RESTORE_PHOTO_TARGET_NOT_NEW')
    os.replace(stage,target)
    return dict(database=name,photos=len(manifest['photos']),schema=HEAD,offline=True,credentials_revoked=True)
