"""The exercises' browser test's own server, on its own database.

Started by playwright.exercises.config.ts. Copies the demo data this backend's .env names (read
only) into test_wc_exercises_browser, cuts the copy off from everything outside, lands what the
exercises need on it (mark_data_set, seed_consoles), makes a login for each role, and serves it until told to
stop; then it drops the copy. It never writes to the database it copied.

A copy carries the live Connections (the agent bus, the mail server, WC_HQ). They are switched off
in SQL before any WebClerk code runs on the copy. Mail has a dummy backend, the queue is memory,
the cache is this process's, and HOME is a folder of its own, so no script of this machine runs.
"""
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile

from decouple import Config, RepositoryEnv

BACKEND = pathlib.Path(__file__).resolve().parents[2] / 'backend'
#: What the server said during the run (git-ignored, beside the panel sweep's results).
LOG = BACKEND.parent / 'frontend' / 'e2e' / 'results' / 'exercises-server.log'
COPY = 'test_wc_exercises_browser'
env_file = Config(RepositoryEnv(str(BACKEND / '.env')))
SOURCE = os.environ.get('WC_EXERCISE_SOURCE_DB') or env_file('LOCAL_DATABASE_NAME')
PORT = os.environ['WC_EXERCISE_API_PORT']
ROLE = env_file('LOCAL_DATABASE_USER')
PG = {**os.environ, 'PGHOST': env_file('LOCAL_DATABASE_HOST', default='localhost'),
      'PGPORT': env_file('LOCAL_DATABASE_PORT', default='5432'), 'PGUSER': ROLE}
if env_file('LOCAL_DATABASE_PASS', default=''):
    PG['PGPASSWORD'] = env_file('LOCAL_DATABASE_PASS')

LOGIN = """
import os
from apps.core.models import Contact
for role in os.environ['WC_EXERCISE_ROLES'].split():
    c = Contact(email=f'exercises-{role}@test.internal', role=role, name_first='Browser', name_last=role,
                is_staff=True, is_active=True, security_level=1)
    c.set_password(os.environ['WC_EXERCISE_PASSWORD'])
    c.save()
"""


def pg(*command, **kw):
    return subprocess.run(command, env=PG, check=True, **kw)


def drop():
    pg('dropdb', '--if-exists', '--force', COPY)


def main():
    work = pathlib.Path(tempfile.mkdtemp(prefix='wc-exercises-'))
    server = None
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    signal.signal(signal.SIGINT, lambda *_: sys.exit(0))
    try:
        drop()
        pg('createdb', COPY)
        pg('pg_dump', '-Fc', '--no-owner', '--no-privileges', '-f', str(work / 'demo.dump'), SOURCE)
        # Default privileges of the source's owner cannot be set by this role; nothing else may fail.
        restored = subprocess.run(['pg_restore', '--no-owner', '--no-privileges', '-d', COPY, str(work / 'demo.dump')],
                                  env=PG, capture_output=True, text=True)
        failed = [line for line in restored.stderr.splitlines()
                  if 'error:' in line and 'permission denied to change default privileges' not in line]
        if failed:
            sys.exit('The copy did not restore:\n' + '\n'.join(failed[:10]))
        pg('psql', '-d', COPY, '-qv', 'ON_ERROR_STOP=1', '-c', 'update connections set is_active=false')
        left = pg('psql', '-d', COPY, '-Atc', 'select count(*) from connections where is_active',
                  capture_output=True, text=True).stdout.strip()
        if left != '0':
            sys.exit(f'{left} connections are still active on the copy.')
        for name in ('home', 'data', 'work'):
            (work / name).mkdir()
        django = {**os.environ, 'LOCAL_DATABASE_NAME': COPY, 'WEBSERVING_DATABASE_NAME': f'{COPY}_none',
                  'DB_MODE': env_file('DB_MODE', default='local'), 'DEBUG': 'True', 'DATA_SET_KIND': 'demo',
                  'DATA_SET_NAME': 'exercises browser test', 'CELERY_BROKER_URL': 'memory://',
                  'CELERY_RESULT_BACKEND': 'cache+memory://', 'CACHE_URL': '', 'EMAIL_NOTIFICATIONS_ENABLED': 'False',
                  'EMAIL_BACKEND': 'django.core.mail.backends.dummy.EmailBackend', 'DATA_DIR': str(work / 'data'),
                  'WORK_DIR': str(work / 'work'), 'HOME': str(work / 'home'), 'PYTHONUNBUFFERED': '1',
                  'PGPASSFILE': os.environ.get('PGPASSFILE', str(pathlib.Path.home() / '.pgpass')),
                  **{secret: '' for secret in ('SENTRY_DSN', 'WCHQ_API_KEY', 'ZEROBOUNCE_API_KEY', 'NATALIE_ALICE_TOKEN',
                                               'WC_INSTANCE_UUID')}}
        manage = lambda *a, **kw: subprocess.run([sys.executable, 'manage.py', *a], cwd=BACKEND, env=django,  # noqa: E731
                                                 check=True, **kw)
        manage('migrate', '--noinput', stdout=subprocess.DEVNULL)
        manage('mark_data_set', 'demo', '--apply')
        manage('seed_consoles')
        manage('shell', '-c', LOGIN, stdout=subprocess.DEVNULL)
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open('w') as log:
            server = subprocess.Popen([sys.executable, 'manage.py', 'runserver', f'127.0.0.1:{PORT}', '--noreload'],
                                      cwd=BACKEND, env=django, stdout=log, stderr=log)
        sys.exit(server.wait())
    finally:
        if server is not None and server.poll() is None:
            server.terminate()
            server.wait()
        drop()
        shutil.rmtree(work, ignore_errors=True)


main()
