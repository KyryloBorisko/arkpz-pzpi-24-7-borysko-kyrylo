"""Локальний launcher: приватна конфігурація, перевірка БД та власний PID."""
from pathlib import Path
import argparse
import getpass
import json
import os
import sys
from dotenv import dotenv_values, set_key
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from pasture_db.database import Database
from .config import load_local_env, configured_url
from .operations.files import OperationError

ROOT=Path(__file__).resolve().parents[2]


def setup(*, root=ROOT, reader=getpass.getpass, configure=False):
    path=root/'.env'
    if not path.exists(): path.write_text((root/'.env.example').read_text(encoding='utf-8'),encoding='utf-8')
    existing=dotenv_values(path,interpolate=False)
    example=dotenv_values(root/'.env.example',interpolate=False)
    values={**existing,**os.environ}
    changes={}
    url=make_url(values.get('DATABASE_URL') or 'postgresql+psycopg://postgres@127.0.0.1:5434/pasture_lab3')
    if url.database!='pasture_lab3' or url.host not in {'127.0.0.1','localhost'} or (url.port or 5432)!=5434:
        raise ValueError('Локальний launcher дозволяє лише 127.0.0.1:5434/pasture_lab3.')
    if configure or not (url.password or values.get('PGPASSWORD')):
        password=reader('Введіть чинний пароль PostgreSQL (ввід приховано): ')
        if not password or '\n' in password or '\r' in password: raise ValueError('Пароль не задано.')
        changes['PGPASSWORD']=password
    key=values.get('API_SECRET_KEY')
    if configure or not key:
        key=reader('Введіть чинний API_SECRET_KEY попереднього запуску (ввід приховано): ')
        changes['API_SECRET_KEY']=key
    if not key or len(key.encode())<32: raise ValueError('Потрібен чинний ключ щонайменше 32 байти.')
    # Зберігаємо доступні реквізити термінала, а не створюємо нові.
    for name in ['DATABASE_URL','MIGRATION_DATABASE_URL','PGPASSWORD','API_SECRET_KEY','PHOTO_STORAGE_ROOT','OPS_ROOT','OPS_PG_CONTAINER']:
        default_placeholder = name not in {'PGPASSWORD','API_SECRET_KEY'} and existing.get(name)==example.get(name)
        if values.get(name) and (not existing.get(name) or default_placeholder): changes.setdefault(name,values[name])
    if not values.get('OPS_PG_CONTAINER'): changes['OPS_PG_CONTAINER']='pasture-lab3-dev'
    changes['ALLOW_INSECURE_HTTP']='1'
    for name,default in [('LLM_PROVIDER','disabled'),('LLM_ALLOW_EXTERNAL','0')]:
        if not values.get(name): changes[name]=default
    from .operations.files import private
    private(path)
    for name,value in changes.items(): set_key(str(path),name,value,quote_mode='always')
    private(path)
    load_local_env()
    for name,value in changes.items(): os.environ[name]=value


def main(argv=None):
    parser=argparse.ArgumentParser(description='Локальний запуск Task3 без зміни наявної БД')
    parser.add_argument('command',choices=['setup','check-db','serve'])
    parser.add_argument('--configure',action='store_true')
    parser.add_argument('--instance')
    args=parser.parse_args(argv)
    try:
        if args.command=='setup':
            setup(configure=args.configure);print('Локальну конфігурацію збережено без виведення секретів.');return 0
        load_local_env()
        if args.command=='check-db':
            with Database(configured_url()) as db, db.sessions.begin() as session:
                session.execute(text('SELECT 1'))
                if session.scalar(text('SELECT version_num FROM public.alembic_version'))!='0005_lab3_llm':
                    raise ValueError('Версія БД не відповідає Task3; автоматичні міграції не виконуються.')
            print('PostgreSQL і версія схеми готові.');return 0
        os.environ['ALLOW_INSECURE_HTTP']='1'
        os.environ.setdefault('LLM_PROVIDER','disabled')
        os.environ.setdefault('LLM_ALLOW_EXTERNAL','0')
        if not args.instance or len(args.instance)!=32: raise ValueError('Потрібен ідентифікатор запуску.')
        folder=ROOT/'.local-checks';folder.mkdir(exist_ok=True)
        manifest=folder/'dev-process.json'
        manifest.write_text(json.dumps({'pid':os.getpid(),'instance':args.instance}),encoding='utf-8')
        try:
            import uvicorn
            uvicorn.run('pasture_lab3.app:create_app',factory=True,host='127.0.0.1',port=8003,access_log=False)
        finally:
            if manifest.exists() and json.loads(manifest.read_text())['instance']==args.instance: manifest.unlink()
        return 0
    except (ValueError,SQLAlchemyError,OSError,OperationError,KeyboardInterrupt):
        print('Не вдалося підготувати Task3. Перевірте приватну .env, чинні реквізити, права й готовність PostgreSQL.',file=sys.stderr)
        return 1


if __name__=='__main__': raise SystemExit(main())
