"""Тільки pasture_lab3_test: справжній dump/restore, JSON і тестова TLS-пара."""
from datetime import datetime,timedelta,timezone
from io import BytesIO
import json
import os
from uuid import uuid4
from pathlib import Path
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select,func
from sqlalchemy.engine import make_url
from pasture_db.database import Database,make_engine
from pasture_db.demo import prepare_identity
from pasture_db.models import Inspection,Photo,Pasture
from pasture_db.photo_storage import LocalPhotoStore
from pasture_db.security import issue_user_token
from pasture_db.web_config import WebSettings
from ..app import create_app
from ..config import configured_url
from ..models import SystemRoleAssignment
from ..llm.config import LLMSettings
from .files import OpsConfig,write_file,digest
from .jobs import Worker
from .backup import restore_backup
from .tls import install_pair,inspect_pair


def demo_certificate(folder):
    # Самопідписаний leaf лише для ізольованого тесту; жодного CA/видачі сертифікатів у API.
    key=ec.generate_private_key(ec.SECP256R1())
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'localhost')])
    now=datetime.now(timezone.utc)
    cert=x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(
        x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(days=1)).add_extension(
        x509.BasicConstraints(ca=False,path_length=None),critical=True).sign(key,hashes.SHA256())
    cert_path,key_path=folder/'demo-cert.pem',folder/'demo-key.pem'
    write_file(cert_path,cert.public_bytes(serialization.Encoding.PEM))
    write_file(key_path,key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    return cert_path,key_path


def run_demo(database,settings,config,target_engine,photo_target):
    if database.engine.url.database!='pasture_lab3_test' or target_engine.url.database!='pasture_lab3_restore_test':
        raise ValueError('Демонстрація тільки у двох окремих тестових БД.')
    identity=prepare_identity(database)
    with database.sessions.begin() as session:
        session.add(SystemRoleAssignment(user_id=identity.user_id,role='operator'))
    token=issue_user_token(settings,identity.user_id)
    auth={'Authorization':'Bearer '+token}
    app=create_app(settings,database,llm_settings=LLMSettings(),ops_config=config)
    worker=Worker(database,settings,config)
    with TestClient(app,base_url='https://testserver') as client:
        farm=f'/api/v1/farms/{identity.farm_id}'
        p=client.post(farm+'/pastures',headers=auth,json={'id':str(uuid4()),'code':'OPS-DEMO','name':'Демонстраційне пасовище'})
        p.raise_for_status();pid=p.json()['id']
        ins=client.post(farm+'/inspections',headers=auth,json={'id':str(uuid4()),'pasture_id':pid,
            'occurred_at':datetime.now(timezone.utc).isoformat(),'result':'ok'})
        ins.raise_for_status()
        image=BytesIO();Image.new('RGB',(4,4),'green').save(image,format='PNG');body=image.getvalue()
        # Пряме довірене seed фото: той самий приватний immutable store, справжній hash/metadata.
        key=uuid4().hex+'.bin';LocalPhotoStore(settings.photo_storage_root).publish(key,body)
        with database.sessions.begin() as session:
            session.add(Photo(farm_id=identity.farm_id,inspection_id=ins.json()['id'],uploaded_by=identity.user_id,
                storage_key=key,mime_type='image/png',size_bytes=len(body),sha256=digest(body),upload_state='ready'))
        queued=client.post(farm+'/operations/exports',headers=auth,json={'request_id':str(uuid4())})
        queued.raise_for_status();export_id=queued.json()['id']
        assert worker.run_next().state=='succeeded'
        document=client.get(farm+'/operations/jobs/'+export_id+'/export',headers=auth)
        document.raise_for_status()
        another=prepare_identity(database)
        other_auth={'Authorization':'Bearer '+issue_user_token(settings,another.user_id)}
        imported=client.post(f'/api/v1/farms/{another.farm_id}/operations/imports',headers=other_auth,
            json={'request_id':str(uuid4()),'document':document.json()})
        imported.raise_for_status();import_result=worker.run_next()
        assert import_result.state=='succeeded',import_result
        queued=client.post('/api/v1/admin/operations/backups',headers=auth,json={'request_id':str(uuid4())})
        queued.raise_for_status()
        backup=worker.run_next()
        assert backup.state=='succeeded',backup
        restored=worker.local(identity.user_id,'restore',lambda:restore_backup(target_engine,
            config.folder('backups')/str(backup.id),photo_target,config,confirmation='RESTORE:pasture_lab3_restore_test',
            source_url=database.engine.url,source_photos=settings.photo_storage_root))
        assert restored.state=='succeeded',restored
        assert LocalPhotoStore(photo_target).read(key,len(body),digest(body))==body
        with target_engine.connect() as connection:
            assert connection.scalar(select(func.count()).select_from(Pasture).where(Pasture.id==pid))==1
        cert,key_path=demo_certificate(config.folder('staging'))
        metadata=inspect_pair(cert,key_path)
        installed=worker.local(identity.user_id,'certificate',lambda:install_pair(config,cert,key_path,
            confirmation='INSTALL:'+metadata['sha256']))
        assert installed.state=='succeeded'
        tls=client.get('/api/v1/admin/operations/tls',headers=auth)
        tls.raise_for_status();assert tls.json()['key_matches']
        logs=client.get('/api/v1/admin/audit-events',headers=auth,params={'target_type':'maintenance_job'})
        logs.raise_for_status()
        return dict(mode='ISOLATED_POSTGRES_DEMO',backup=backup.model_dump(mode='json'),restore=restored.result,
            imported=import_result.result,certificate=tls.json(),audit_events=len(logs.json()['items']),photo_verified=True)


def main():
    if os.environ.get('ALLOW_OPS_DEMO')!='1':
        raise SystemExit('Потрібно ALLOW_OPS_DEMO=1 і дві нові тимчасові тестові БД.')
    engine=make_engine(make_url(os.environ['RESTORE_DATABASE_URL']))
    try:
        with Database(configured_url()) as database:
            config=OpsConfig.from_env()
            if config is None:raise SystemExit('OPS_ROOT не задано.')
            result=run_demo(database,WebSettings.from_env(),config,engine,Path(os.environ['RESTORE_PHOTO_ROOT']))
            print(json.dumps(result,ensure_ascii=False,indent=2))
    finally:engine.dispose()


if __name__=='__main__':main()
