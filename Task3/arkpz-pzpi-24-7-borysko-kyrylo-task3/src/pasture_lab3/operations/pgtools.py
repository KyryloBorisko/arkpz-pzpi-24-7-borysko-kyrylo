"""pg_dump/pg_restore: argv, shell=False, credentials тільки через PG* environment."""
from pathlib import Path
import os
import re
import shutil
import subprocess
from sqlalchemy import text
from .files import OperationError


class PgTools:
    def __init__(self, config):
        self.config = config

    def command(self, tool, url):
        if tool not in {'pg_dump', 'pg_restore', 'psql'}:
            raise OperationError('PG_TOOL_INVALID')
        keep = {'PATH','SystemRoot','TEMP','TMP','USERPROFILE','HOMEDRIVE','HOMEPATH','APPDATA','LOCALAPPDATA','DOCKER_HOST','DOCKER_CONTEXT'}
        env = {key: value for key, value in os.environ.items() if key in keep}
        env.update(PGUSER=url.username or '', PGDATABASE=url.database,
            PGPASSWORD=url.password or os.environ.get('PGPASSWORD',''), PGCONNECT_TIMEOUT='5',
            PGHOST=url.host or '127.0.0.1', PGPORT=str(url.port or 5432))
        for key in ('sslmode', 'sslrootcert'):
            if key in url.query:
                env['PG'+key.upper()] = str(url.query[key])
        container = self.config.pg_container
        if container:
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,100}', container):
                raise OperationError('PG_CONTAINER_INVALID')
            executable = shutil.which('docker')
            env.update(PGHOST='127.0.0.1', PGPORT='5432')
            args = [executable or 'docker', 'exec', '-i']
            for key in ('PGUSER','PGDATABASE','PGPASSWORD','PGHOST','PGPORT','PGCONNECT_TIMEOUT'):
                args += ['--env', key]
            return args+[container,tool], env
        suffix = '.exe' if os.name == 'nt' else ''
        executable = str(self.config.pg_bin/(tool+suffix)) if self.config.pg_bin else shutil.which(tool)
        if not executable or not Path(executable).is_file():
            raise OperationError('PG_TOOLS_UNAVAILABLE')
        return [executable], env

    def run(self, tool, url, args, *, output=None, input=None):
        argv, env = self.command(tool, url)
        try:
            result = subprocess.run(argv+args, env=env, stdin=input, stdout=output or subprocess.PIPE,
                stderr=subprocess.PIPE, timeout=120, shell=False)
        except subprocess.TimeoutExpired:
            raise OperationError('PG_TOOL_TIMEOUT') from None
        except OSError:
            raise OperationError('PG_TOOLS_UNAVAILABLE') from None
        if result.returncode:
            raise OperationError('PG_TOOL_FAILED')
        return result.stdout

    def check(self, engine):
        url = engine.url
        with engine.connect() as connection:
            major = int(connection.scalar(text('SHOW server_version_num')))//10000
            if major != 16:
                raise OperationError('POSTGRES_16_REQUIRED')
            if self.config.pg_container:
                # Docker override повинен вказувати саме на цей cluster/database, не однойменну чужу БД.
                expected = connection.scalar(text("SELECT system_identifier::text || ':' || (SELECT oid::text FROM pg_database WHERE datname=current_database()) FROM pg_control_system()"))
                actual = self.run('psql', url, ['-X','-A','-t','-v','ON_ERROR_STOP=1','-c',
                    "SELECT system_identifier::text || ':' || (SELECT oid::text FROM pg_database WHERE datname=current_database()) FROM pg_control_system()"])
                if actual.decode().strip() != expected:
                    raise OperationError('PG_TARGET_MISMATCH')
        for tool in ('pg_dump','pg_restore'):
            version = self.run(tool, url, ['--version']).decode()
            if not re.search(r'\b16\.', version):
                raise OperationError('PG_TOOLS_VERSION')

    def dump(self, engine, snapshot, destination):
        self.check(engine)
        if not re.fullmatch(r'[0-9A-Fa-f-]+', snapshot):
            raise OperationError('SNAPSHOT_INVALID')
        with destination.open('xb') as output:
            from .files import private
            private(destination)
            self.run('pg_dump', engine.url, ['--format=custom','--no-owner','--no-acl','--snapshot='+snapshot], output=output)

    def restore(self, engine, source):
        self.check(engine)
        with source.open('rb') as stream:
            self.run('pg_restore', engine.url, ['--dbname='+engine.url.database,'--single-transaction','--no-owner','--no-acl','--exit-on-error'], input=stream)
