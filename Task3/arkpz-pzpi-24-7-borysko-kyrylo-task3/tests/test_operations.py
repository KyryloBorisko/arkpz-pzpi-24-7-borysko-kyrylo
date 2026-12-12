"""Цільові PostgreSQL/JSON/TLS перевірки; справжній pg_dump/pg_restore у Docker16."""
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
import json
import os
from uuid import uuid4,UUID
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select,func
from pasture_db.database import Database,make_engine
from pasture_db.models import Pasture,User
from pasture_lab3.app import create_app
from pasture_lab3.llm.config import LLMSettings
from pasture_lab3.models import MaintenanceJob,SystemRoleAssignment,AuditEvent
from pasture_lab3.operations.files import OpsConfig,OperationError,encoded,read_file
from pasture_lab3.operations.schemas import DomainDocument
from pasture_lab3.operations.domain import export_document,import_document
from pasture_lab3.operations.jobs import Worker,worker_lock
from pasture_lab3.operations.tls import inspect_pair,install_pair,current_metadata
from pasture_lab3.operations.backup import restore_backup,verify_backup
from pasture_lab3.operations.demo import run_demo,demo_certificate
from test_analytics import headers,seed


@pytest.fixture
def ops(tmp_path):
    return OpsConfig(root=tmp_path/'private-ops',pg_container=os.environ.get('OPS_PG_CONTAINER'))


def test_json_http_job_roundtrip_and_isolation(database,session,settings,accounts,ops):
    seed(session,accounts,[])
    app=create_app(settings,database,llm_settings=LLMSettings(),ops_config=ops)
    base=f'/api/v1/farms/{accounts.farm.id}/operations'
    h=headers(settings,accounts.admin)
    with TestClient(app,base_url='https://testserver') as c:
        request={'request_id':str(uuid4())}
        queued=c.post(base+'/exports',headers=h,json=request)
        assert queued.status_code==202,queued.text
        job_id=queued.json()['id']
        assert c.post(base+'/exports',headers=h,json=request).status_code==200
        assert c.get(base+'/jobs/'+job_id+'/export',headers=h).status_code==409
        assert c.post(base+'/exports',headers=headers(settings,accounts.worker),json=request).status_code==403
        assert c.post(base+'/exports',headers=headers(settings,accounts.operator),json=request).status_code==404
        assert c.post('/api/v1/admin/operations/backups',headers=h,json=request).status_code==403
        result=Worker(database,settings,ops).run_next()
        assert result.state=='succeeded',result
        document=c.get(base+'/jobs/'+job_id+'/export',headers=h)
        assert document.status_code==200,document.text
        assert c.get(base+'/jobs/'+job_id,headers=headers(settings,accounts.outsider)).status_code==404
        other=f'/api/v1/farms/{accounts.other_farm.id}/operations'
        assert c.get(other+'/jobs/'+job_id,headers=headers(settings,accounts.outsider)).status_code==404
        assert c.get('/api/v1/admin/operations/jobs/'+job_id,headers=headers(settings,accounts.operator)).status_code==200
        imported=c.post(other+'/imports',headers=headers(settings,accounts.outsider),json={'request_id':str(uuid4()),'document':document.json()})
        assert imported.status_code==202,imported.text
        assert Worker(database,settings,ops).run_next().state=='succeeded'
        assert session.scalar(select(func.count()).select_from(Pasture).where(Pasture.farm_id==accounts.other_farm.id))==1
        repeated=c.post(other+'/imports',headers=headers(settings,accounts.outsider),json={'request_id':str(uuid4()),'document':document.json()})
        assert repeated.status_code==202
        result=Worker(database,settings,ops).run_next()
        assert result.state=='succeeded' and result.result['created']==0 and result.result['skipped']==1
        bad=document.json();bad['users']=[{'role':'operator'}]
        assert c.post(other+'/imports',headers=headers(settings,accounts.outsider),json={'request_id':str(uuid4()),'document':bad}).status_code==422
        bad=document.json();bad['pastures'][0]['password_hash']='not-exportable'
        assert c.post(other+'/imports',headers=headers(settings,accounts.outsider),json={'request_id':str(uuid4()),'document':bad}).status_code==422
        assert 'password_hash' not in document.text and 'token_digest' not in document.text


def test_import_links_conflicts_rollback_and_no_privileges(session,accounts):
    data=seed(session,accounts,[])
    document=export_document(session,accounts.farm.id)
    raw=document.model_dump(mode='json')
    raw['water_points']=[dict(id=str(uuid4()),pasture_id=str(uuid4()),code='BAD',name='Неіснуюча ціль',latitude='50',longitude='36')]
    with pytest.raises(ValidationError):DomainDocument.model_validate(raw)
    imported=import_document(session,accounts.other_farm.id,accounts.outsider.id,document)
    assert imported['created']==1
    raw=document.model_dump(mode='json')
    raw['pastures'][0]['name']='Конфлікт'
    raw['pastures'].insert(0,dict(id=str(uuid4()),code='ROLLBACK',name='Відкотити'))
    changed=DomainDocument.model_validate(raw)
    with pytest.raises(OperationError,match='IMPORT_CONFLICT'),session.begin_nested():
        import_document(session,accounts.other_farm.id,accounts.outsider.id,changed)
    assert session.scalar(select(func.count()).select_from(Pasture).where(Pasture.farm_id==accounts.other_farm.id))==1
    assert session.get(SystemRoleAssignment,(accounts.outsider.id,'operator')) is None


def test_worker_rechecks_role_and_singleton(database,session,settings,accounts,ops):
    from pasture_db.models import FarmMembership
    app=create_app(settings,database,llm_settings=LLMSettings(),ops_config=ops)
    with TestClient(app,base_url='https://testserver') as c:
        response=c.post(f'/api/v1/farms/{accounts.farm.id}/operations/exports',headers=headers(settings,accounts.admin),json={'request_id':str(uuid4())})
        assert response.status_code==202
    row=session.get(FarmMembership,(accounts.farm.id,accounts.admin.id));row.is_active=False;session.flush()
    job=Worker(database,settings,ops).run_next()
    assert job.state=='failed' and job.error_code=='AUTH_CHANGED'
    with worker_lock(database.engine):
        with ThreadPoolExecutor(max_workers=1) as pool:
            def second():
                with pytest.raises(OperationError,match='WORKER_BUSY'):
                    with worker_lock(database.engine):pass
            pool.submit(second).result(timeout=15)


def test_tls_pair_install_atomicity_and_no_key_leak(ops):
    cert,key=demo_certificate(ops.folder('staging'))
    metadata=inspect_pair(cert,key)
    assert metadata['key_matches'] and metadata['valid_now'] and metadata['strong_key']
    with pytest.raises(OperationError,match='TLS_CONFIRMATION_REQUIRED'):
        install_pair(ops,cert,key,confirmation='no')
    result=install_pair(ops,cert,key,confirmation='INSTALL:'+metadata['sha256'])
    assert current_metadata(ops)['sha256']==result['sha256']
    another=ops.folder('staging')/'another';another.mkdir()
    _,wrong_key=demo_certificate(another)
    with pytest.raises(OperationError,match='TLS_KEY_MISMATCH'):
        install_pair(ops,cert,wrong_key,confirmation='INSTALL:'+metadata['sha256'])
    assert current_metadata(ops)['sha256']==metadata['sha256']
    assert 'PRIVATE KEY' not in json.dumps(current_metadata(ops))


def test_restore_rejects_working_db_before_connect(ops,tmp_path):
    from sqlalchemy.engine import make_url
    class NeverConnect:
        url=make_url('postgresql+psycopg://localhost/pasture_lab3')
        def connect(self):pytest.fail('Робоча БД не повинна відкриватися')
    with pytest.raises(OperationError,match='RESTORE_CONFIRMATION_REQUIRED'):
        restore_backup(NeverConnect(),tmp_path, tmp_path/'photos',ops,confirmation='RESTORE:pasture_lab3',
            source_url=NeverConnect.url,source_photos=tmp_path/'original')


def test_real_dump_restore_json_tls_demo(engine,settings,ops,tmp_path,monkeypatch):
    if not ops.pg_container:
        pytest.skip('Для реального pg_dump/restore демо потрібен OPS_PG_CONTAINER зі script test-postgres.ps1.')
    target=make_engine(engine.url.set(database='pasture_lab3_restore_test'))
    # Для діагностики pg_restore залишити тільки тип помилки, без quoted даних/COPY body.
    from pasture_lab3.operations import pgtools
    import re
    run=pgtools.subprocess.run
    diagnostics=[]
    def sanitized_run(argv,**kwargs):
        result=run(argv,**kwargs)
        if 'pg_restore' in argv and result.returncode:
            for line in result.stderr.decode(errors='replace').splitlines():
                if line.startswith('pg_restore: error:') or line.startswith('pg_restore: detail:'):
                    diagnostics.append(re.sub(r'\"[^\"]*\"|\x27[^\x27]*\x27','<redacted>',line)[:300])
        return result
    monkeypatch.setattr(pgtools.subprocess,'run',sanitized_run)
    try:
        with Database(engine.url) as db:
            try:result=run_demo(db,settings,ops,target,tmp_path/'restored-photos')
            except AssertionError:
                if diagnostics:pytest.fail('PostgreSQL tool: '+repr(diagnostics))
                raise
        assert result['photo_verified'] and result['restore']['credentials_revoked']
        assert result['imported']['created']>=2 and result['certificate']['key_matches']
        bundle=ops.folder('backups')/result['backup']['id']
        assert verify_backup(bundle)['schema']=='0005_lab3_llm'
        with pytest.raises(OperationError,match='RESTORE_TARGET_NOT_EMPTY'):
            restore_backup(target,bundle,tmp_path/'another-restore',ops,confirmation='RESTORE:pasture_lab3_restore_test',
                source_url=engine.url,source_photos=settings.photo_storage_root)
        with (bundle/'database.dump').open('ab') as file:file.write(b'corruption')
        with pytest.raises(OperationError,match='BACKUP_CHECKSUM'):verify_backup(bundle)
    finally:target.dispose()


def test_expired_tls_not_installed(ops):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization,hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    from datetime import timedelta
    from pasture_lab3.operations.files import write_file
    key=ec.generate_private_key(ec.SECP256R1())
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'expired.invalid')])
    now=datetime.now(timezone.utc)
    cert=x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1).not_valid_before(
        now-timedelta(days=2)).not_valid_after(now-timedelta(days=1)).sign(key,hashes.SHA256())
    folder=ops.folder('staging');cp,kp=folder/'expired.pem',folder/'expired-key.pem'
    write_file(cp,cert.public_bytes(serialization.Encoding.PEM))
    write_file(kp,key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    assert inspect_pair(cp,kp)['valid_now'] is False
    with pytest.raises(OperationError,match='TLS_NOT_VALID_NOW'):install_pair(ops,cp,kp,confirmation='invalid')
    assert current_metadata(ops)=={'installed':False}


def test_complete_portable_graph_and_settings(session,accounts):
    now=datetime.now(timezone.utc).isoformat()
    p,w,i,issue=uuid4(),uuid4(),uuid4(),uuid4()
    raw=dict(source_farm_id=str(accounts.farm.id),exported_at=now,
        pastures=[dict(id=str(p),code='PORTABLE',name='Ділянка')],
        water_points=[dict(id=str(w),pasture_id=str(p),code='W',name='Поїлка',latitude='50.000000',longitude='36.000000')],
        inspections=[dict(id=str(i),pasture_id=str(p),water_point_id=str(w),occurred_at=now,result='ok')],
        issues=[dict(id=str(issue),water_point_id=str(w),inspection_id=str(i),title='Перевірено',opened_at=now,
                     status='resolved',resolved_at=now)],settings={'analytics':{'max_age_minutes':90}})
    document=DomainDocument.model_validate(raw)
    result=import_document(session,accounts.other_farm.id,accounts.outsider.id,document)
    assert result['created']==4
    repeat=import_document(session,accounts.other_farm.id,accounts.outsider.id,document)
    assert repeat['created']==0 and repeat['skipped']==4
    from pasture_db.models import Inspection,Issue,IssueEvent
    from pasture_lab3.models import SystemSetting
    imported=session.scalar(select(Inspection).where(Inspection.farm_id==accounts.other_farm.id))
    assert imported.author_id==accounts.outsider.id
    imported_issue=session.scalar(select(Issue).where(Issue.farm_id==accounts.other_farm.id))
    assert imported_issue.reported_by==accounts.outsider.id and imported_issue.status=='resolved'
    assert session.scalar(select(func.count()).select_from(IssueEvent).where(IssueEvent.issue_id==imported_issue.id))==2
    parameter=session.scalar(select(SystemSetting).where(SystemSetting.farm_id==accounts.other_farm.id,SystemSetting.key=='analytics.parameters.v1'))
    assert parameter.value['max_age_minutes']==90 and parameter.changed_by==accounts.outsider.id


def test_import_limit_before_queue(database,session,settings,accounts,ops):
    seed(session,accounts,[])
    document=export_document(session,accounts.farm.id).model_dump(mode='json')
    # Кожний текст допустимий окремо, але повний пакет більший за 512 KiB.
    document['pastures']=[dict(id=str(uuid4()),code='P',name='x'*160)]
    # Дозволений текст оглядів робить пакет завеликим без порушення ліміту1000.
    document['inspections']=[dict(id=str(uuid4()),pasture_id=document['pastures'][0]['id'],occurred_at=datetime.now(timezone.utc).isoformat(),result='ok',comment='x'*4000) for _ in range(200)]
    with TestClient(create_app(settings,database,ops_config=ops),base_url='https://testserver') as c:
        result=c.post(f'/api/v1/farms/{accounts.farm.id}/operations/imports',headers=headers(settings,accounts.admin),
                      json={'request_id':str(uuid4()),'document':document})
        assert result.status_code==413,result.text
