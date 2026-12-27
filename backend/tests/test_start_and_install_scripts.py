"""start.sh stops only what this installation left running, and install.sh makes the agent logins.

start.sh runs here in a copy of the folders, with stand-ins for the programs it starts and for the two
that list processes: the real process table is never searched, so no real server can be stopped by a test."""
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _program(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('#!/bin/bash\n' + text)
    path.chmod(0o755)


@pytest.fixture
def two_installations(tmp_path):
    """``(app, run, sleeper)``: this installation, a runner for its start.sh, and a maker of processes."""
    app, tools, made = tmp_path / 'ours' / 'app', tmp_path / 'tools', []
    (app / 'frontend' / 'node_modules').mkdir(parents=True)
    _program(app / 'backend' / 'venv' / 'bin' / 'python', 'echo "$@" >> "$STARTED"\n')
    (app / 'start.sh').write_text((ROOT / 'start.sh').read_text())
    for name in ('npm', 'pg_isready', 'ollama'):
        _program(tools / name, 'exit 0\n')
    _program(tools / 'curl', 'exit 0\n')
    _program(tools / 'sleep', 'exec /bin/sleep 0.02\n')
    alive = 'for p in $%s; do kill -0 $p 2>/dev/null && [ "$(ps -o stat= -p $p | cut -c1)" != Z ] && echo $p; done; exit 0\n'
    _program(tools / 'lsof', f'case "$*" in *8000*) {alive % "ON_PORT"} ;; *) exec {_real("lsof")} "$@" ;; esac\n')
    _program(tools / 'pgrep', alive % 'CELERY')
    _program(tools / 'pkill', 'kill $CELERY\n')            # what a search of the whole computer would stop

    def sleeper(folder, deaf=False):
        """A process in ``folder``; ``deaf`` does not stop when told to, as a worker on a long job."""
        folder.mkdir(parents=True, exist_ok=True)
        ignore = 'import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); ' if deaf else ''
        made.append(subprocess.Popen([sys.executable, '-c', f'{ignore}print("up", flush=True); import time; time.sleep(120)'],
                                     cwd=folder, stdout=subprocess.PIPE, text=True))
        made[-1].stdout.readline()
        return made[-1]

    def run(on_port=(), celery=()):
        env = {**os.environ, 'PATH': f'{tools}:{os.environ["PATH"]}', 'STARTED': str(tmp_path / 'started'),
               'ON_PORT': ' '.join(str(p.pid) for p in on_port), 'CELERY': ' '.join(str(p.pid) for p in celery)}
        done = subprocess.run(['/bin/bash', str(app / 'start.sh')], env=env, capture_output=True, text=True, timeout=100)
        time.sleep(0.3)
        started = tmp_path / 'started'
        return done, started.read_text() if started.exists() else ''

    yield app, run, sleeper
    for process in made:
        if process.poll() is None:
            process.send_signal(signal.SIGKILL)
        process.wait()


def _real(name):
    from shutil import which
    return which(name) or f'/usr/sbin/{name}'


def test_another_installations_worker_is_left_running_and_ours_is_replaced(two_installations, tmp_path):
    app, run, sleeper = two_installations
    ours, theirs = sleeper(app / 'backend'), sleeper(tmp_path / 'theirs' / 'app' / 'backend')
    done, started = run(celery=[ours, theirs])
    assert theirs.poll() is None
    assert ours.poll() is not None
    assert 'celery -A webclerk3_api worker' in started and 'manage.py runserver' in started, done.stderr


def test_our_own_server_on_the_port_is_replaced(two_installations):
    app, run, sleeper = two_installations
    ours = sleeper(app / 'backend')
    _, started = run(on_port=[ours])
    assert ours.poll() is not None and 'manage.py runserver' in started


def test_another_program_on_the_port_is_named_and_left_and_nothing_starts(two_installations, tmp_path):
    _, run, sleeper = two_installations
    theirs = sleeper(tmp_path / 'theirs' / 'app' / 'backend')
    done, started = run(on_port=[theirs])
    assert theirs.poll() is None
    assert done.returncode == 1 and started == ''
    assert f'process {theirs.pid}' in done.stdout and 'theirs/app/backend' in done.stdout


def test_nothing_starts_beside_a_worker_of_ours_that_has_not_stopped(two_installations):
    app, run, sleeper = two_installations
    ours = sleeper(app / 'backend', deaf=True)
    done, started = run(celery=[ours])
    assert ours.poll() is None and started == ''
    assert done.returncode == 1 and 'have not stopped' in done.stdout and str(ours.pid) in done.stdout


def test_the_installer_makes_the_agent_logins_after_the_database_is_filled_and_after_the_owner():
    """init_instance_env writes the three logins to .env; the staff and roles document says the
    installer makes them. A new database is filled first, and the owner is made first: on a demo that
    step loads the demo data under its own ids, and a login made before it took contact 1."""
    text = (ROOT / 'install.sh').read_text()
    commands = re.findall(r'^\s*venv/bin/python manage\.py (\w+)', text, re.M)
    order = [commands.index(c) for c in ('init_instance_env', 'migrate', 'unpack_init_bundle', 'add_owner', 'sync_agent_logins')]
    assert order == sorted(order)
    assert commands.index('sync_agent_logins') > commands.index('add_owner'), 'no agent login before the first owner step'
    # With no terminal the owner is made by hand later: a demo is then told both commands, in order.
    by_hand = re.findall(r'echo "\s*(?:cd backend && )?venv/bin/python manage\.py (\w+)"', text)
    assert by_hand[:2] == ['add_owner', 'sync_agent_logins']


def _agent_logins(settings):
    for name in ('ALICE', 'ANDI', 'ATHENA'):
        setattr(settings, f'{name}_WC_EMAIL', f'{name.lower()}@example.fake')
        setattr(settings, f'{name}_WC_PASSWORD', f'{name.lower()}-stand-in')


@pytest.mark.django_db
def test_no_agent_login_is_made_on_a_demo_before_its_owner(settings):
    """The demo data keeps its ids and its first contact is contact 1: an agent login made in the empty
    database took that id, add_owner then loaded nothing, and the install ended with no owner."""
    from io import StringIO
    from django.core.management import call_command
    from django.core.management.base import CommandError
    from apps.core.models import Contact
    _agent_logins(settings)
    settings.DATA_SET_KIND = 'demo'
    Contact.objects.all().delete()
    with pytest.raises(CommandError, match='Make the owner first'):
        call_command('sync_agent_logins', stdout=StringIO())
    assert not Contact.objects.exists()
    Contact.objects.create(email='owner@example.fake', role='admin')
    call_command('sync_agent_logins', stdout=StringIO())
    assert Contact.objects.filter(role='agent').count() == 3


@pytest.mark.django_db
def test_an_agent_login_that_was_made_a_superuser_is_one_no_longer(settings):
    """Q574: an agent is never a superuser. The deploy's own step takes the flag off and says so."""
    from io import StringIO
    from django.core.management import call_command
    from apps.core.models import Contact
    _agent_logins(settings)
    call_command('sync_agent_logins', stdout=StringIO())
    alice = Contact.objects.get(email='alice@example.fake')
    alice.is_superuser = True
    alice.save()
    said = StringIO()
    call_command('sync_agent_logins', stdout=said)
    alice.refresh_from_db()
    assert not alice.is_superuser and alice.role == 'agent' and alice.is_active
    assert 'repaired: superuser flag taken off' in said.getvalue()
    again = StringIO()
    call_command('sync_agent_logins', stdout=again)
    assert 'repaired' not in again.getvalue()


@pytest.mark.django_db
def test_an_agent_login_made_at_level_0_is_raised_with_its_email(settings):
    """Q752: an installation made before the ruling has the three at 0; the deploy's own step raises them."""
    from io import StringIO
    from django.core.management import call_command
    from apps.communications.models import Email
    from apps.core.models import Contact
    from common.levels import EMPLOYEE_LEVEL
    _agent_logins(settings)
    call_command('sync_agent_logins', stdout=StringIO())
    agents = Contact.objects.filter(role='agent')
    emails = Email.objects.filter(contact__in=agents)
    assert emails.count() == 3 and {c.security_level for c in agents} == {e.security_level for e in emails} == {EMPLOYEE_LEVEL}
    agents.update(security_level=0)
    emails.update(security_level=0)
    said = StringIO()
    call_command('sync_agent_logins', stdout=said)
    assert said.getvalue().count(f'repaired: security level {EMPLOYEE_LEVEL}') == 3
    assert {c.security_level for c in agents.all()} == {e.security_level for e in emails.all()} == {EMPLOYEE_LEVEL}
