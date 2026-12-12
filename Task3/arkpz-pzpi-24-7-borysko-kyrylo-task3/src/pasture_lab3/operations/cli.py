"""Довірений локальний CLI: іменовані БД, явні підтвердження, без shell."""
import argparse
import json
import os
from pathlib import Path
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from pasture_db.api_errors import ApiError
from pasture_db.database import Database, make_engine
from pasture_db.models import User
from pasture_db.web_config import WebSettings
from ..config import configured_url
from ..services import require_operator
from .files import OpsConfig, OperationError
from .jobs import Worker
from .backup import restore_backup
from .tls import inspect_pair, install_pair


def main(argv=None):
    parser=argparse.ArgumentParser(description='Локальні експлуатаційні функції Task3')
    sub=parser.add_subparsers(dest='command',required=True)
    worker=sub.add_parser('worker');worker.add_argument('--max-jobs',type=int,default=1)
    restore=sub.add_parser('restore');restore.add_argument('--backup-id',required=True)
    restore.add_argument('--photo-target',required=True);restore.add_argument('--operator-email',required=True)
    restore.add_argument('--confirm')
    check=sub.add_parser('tls-check');check.add_argument('--cert',required=True);check.add_argument('--key',required=True)
    install=sub.add_parser('tls-install');install.add_argument('--cert',required=True);install.add_argument('--key',required=True)
    install.add_argument('--operator-email',required=True);install.add_argument('--confirm')
    args=parser.parse_args(argv)
    try:
        if args.command=='tls-check':
            print(json.dumps(inspect_pair(Path(args.cert),Path(args.key)),ensure_ascii=False,indent=2));return 0
        with Database(configured_url()) as db:
            config=OpsConfig.from_env()
            if config is None:
                raise OperationError('OPERATIONS_NOT_CONFIGURED')
            settings=WebSettings.from_env()
            executor=Worker(db,settings,config)
            if args.command=='worker':
                if not 1<=args.max_jobs<=100:
                    raise OperationError('WORKER_LIMIT')
                results=[]
                for _ in range(args.max_jobs):
                    result=executor.run_next()
                    if result is None:break
                    results.append(result.model_dump(mode='json'))
                print(json.dumps(results,ensure_ascii=False,indent=2));return 0 if all(r['state']=='succeeded' for r in results) else 1
            with db.sessions.begin() as session:
                user=session.scalar(select(User).where(User.email==args.operator_email.strip().lower()))
                if user is None:raise OperationError('OPERATOR_REQUIRED')
                require_operator(session,user.id)
                actor_id=user.id
            if args.command=='restore':
                from uuid import UUID
                uid=UUID(args.backup_id)
                target_url=make_url(os.environ['RESTORE_DATABASE_URL'])
                if target_url.drivername!='postgresql+psycopg':raise OperationError('RESTORE_TARGET_INVALID')
                confirmation=args.confirm or input('Введіть RESTORE:'+str(target_url.database)+': ')
                engine=make_engine(target_url)
                try:
                    result=executor.local(actor_id,'restore',lambda:restore_backup(engine,config.folder('backups')/str(uid),
                        args.photo_target,config,confirmation=confirmation,source_url=db.engine.url,source_photos=settings.photo_storage_root))
                finally:engine.dispose()
            else:
                metadata=inspect_pair(Path(args.cert),Path(args.key),require_valid=True)
                confirmation=args.confirm or input('Введіть INSTALL:'+metadata['sha256']+': ')
                result=executor.local(actor_id,'certificate',lambda:install_pair(config,Path(args.cert),Path(args.key),confirmation=confirmation))
            print(result.model_dump_json(indent=2))
            return 0 if result.state=='succeeded' else 1
    except (OperationError,KeyError,ValueError) as error:
        # Не друкувати URL/паролі/тіло сертифіката чи traceback.
        print(str(error) if isinstance(error,OperationError) else 'OPERATIONS_INPUT_INVALID')
        return 1
    except (SQLAlchemyError,OSError,ApiError):
        print('OPERATIONS_ACCESS_OR_STORAGE_ERROR')
        return 1


if __name__=='__main__':raise SystemExit(main())
