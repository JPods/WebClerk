"""An installation has a signing key only it knows, or it does not start (K1-01, D3-03, K2-01).

Until 2026-12-25 the key had a default in settings.py, a second in the template and a third in
a compose file (since deleted), all printed in the public source, and only the first was refused."""
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from common import signing_key

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
NAME = 'SECRET_KEY'


def _line(value):
    return f'{NAME}={value}\n'


def _start(key, debug='False', kind='live'):
    env = {**os.environ, 'SECRET_KEY': key, 'DEBUG': debug, 'DATA_SET_KIND': kind,
           'DJANGO_SETTINGS_MODULE': 'webclerk3_api.settings'}
    return subprocess.run([sys.executable, '-c', 'import webclerk3_api.settings'], cwd=BACKEND, env=env,
                          capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize('debug,kind', [('False', 'live'), ('True', 'dev')])
@pytest.mark.parametrize('key', ['', 'abcdefghij' * 4 + 'abcdefghi', 'k' * 60, *sorted(signing_key.PUBLISHED)])
def test_the_server_refuses_an_unsafe_key_in_every_mode(key, debug, kind):
    run = _start(key, debug, kind)
    assert run.returncode != 0 and 'refusing to start' in run.stderr
    assert 'signing_key.py' in run.stderr, 'the refusal says how to put it right'


def test_the_server_starts_with_a_key_of_its_own():
    run = _start(signing_key.new_key())
    assert run.returncode == 0, run.stderr[-500:]


def test_a_refusal_never_prints_the_key():
    short = 'q' * 12
    assert short not in _start(short).stderr


def test_the_template_carries_no_key():
    lines = [line for line in (BACKEND / '.env.template').read_text().splitlines() if line.startswith('SECRET_KEY')]
    assert lines == ['SECRET_KEY=']


def _make(env_file):
    return subprocess.run([sys.executable, '-I', str(BACKEND / 'common/signing_key.py'), str(env_file)],
                          capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize('before', [None, 'DEBUG=False\n', _line('') + 'DEBUG=False\n',
                                    *(_line(old) + 'DEBUG=False\n' for old in sorted(signing_key.PUBLISHED))])
def test_the_installer_makes_a_key_owner_only_and_does_not_show_it(tmp_path, before):
    env_file = tmp_path / '.env'
    if before is not None:
        env_file.write_text(before)
        env_file.chmod(0o644)
    run = _make(env_file)
    assert run.returncode == 0, run.stderr
    text = env_file.read_text()
    [key] = re.findall(r'^SECRET_KEY=(.*)$', text, re.M)
    assert signing_key.problem(key) == ''
    assert key not in run.stdout + run.stderr
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert before is None or 'DEBUG=False' in text


def test_a_key_of_its_own_is_kept(tmp_path):
    env_file = tmp_path / '.env'
    env_file.write_text(_line(signing_key.new_key()))
    before = env_file.read_text()
    assert _make(env_file).returncode == 0
    assert env_file.read_text() == before


def test_a_weak_key_someone_chose_is_not_replaced_silently(tmp_path):
    env_file = tmp_path / '.env'
    chosen = 'q' * 12
    env_file.write_text(_line(chosen))
    run = _make(env_file)
    assert run.returncode != 0 and 'shorter' in run.stderr
    assert chosen not in run.stdout + run.stderr
    assert env_file.read_text() == _line(chosen)


@pytest.mark.parametrize('script', ['install.sh', 'backend/install-webclerk.sh', 'backend/tools/webclerk-entrypoint.sh'])
def test_every_installer_makes_the_key_before_it_starts_django(script):
    text = '\n'.join(line for line in (REPO / script).read_text().splitlines() if not line.lstrip().startswith('#'))
    made = text.index('common/signing_key.py')
    first = min(i for i in (text.find('manage.py'), text.find('django.setup')) if i >= 0)
    assert made < first
