"""Disposable local PostgreSQL for search integration tests; never use DATABASE_URL."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess


def native_available():
    return (getattr(os, 'geteuid', lambda: 0)() != 0
            and all(shutil.which(name) for name in ('initdb', 'pg_ctl', 'postgres')))


class NativePostgres:
    def __init__(self, directory, *, locale_name=None):
        root = Path(directory).resolve()
        self.data = root / 'pgdata'
        self.socket = root / 'socket'
        self.socket.mkdir(mode=0o700)
        self.log = root / 'postgres.log'
        self.started = False
        subprocess.run(['initdb', '-D', str(self.data), '--auth=trust',
                        '--username=mobster_test', '--encoding=UTF8',
                        *(['--locale='+locale_name] if locale_name else ['--no-locale'])],
                       check=True, timeout=90, capture_output=True, text=True)
        options = shlex.join(['-h', '', '-k', str(self.socket), '-p', '5432',
                              '-c', 'unix_socket_permissions=0700'])
        try:
            subprocess.run(['pg_ctl', '-D', str(self.data), '-l', str(self.log),
                            '-o', options, '-w', '-t', '30', 'start'],
                           check=True, timeout=45, capture_output=True, text=True)
            self.started = True
        except Exception:
            # The server could have started before pg_ctl reported a timeout.
            self.started = True
            self.cleanup()
            raise

    def get_uri(self):
        from psycopg.conninfo import make_conninfo
        return make_conninfo(host=str(self.socket), port=5432, dbname='postgres',
                             user='mobster_test', connect_timeout=5)

    def cleanup(self):
        if self.started:
            subprocess.run(['pg_ctl', '-D', str(self.data), '-m', 'fast', '-w',
                            '-t', '30', 'stop'], check=False, timeout=45,
                           capture_output=True, text=True)
            self.started = False
