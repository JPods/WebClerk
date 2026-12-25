"""install.sh writes settings the server accepts, stops at a step that fails, and says "installed"
only after Django's own check (K1-02, K1-03, D3-03, K2-02). The installer itself is not run here:
its env writer is, alone, and the server is started with what it wrote."""
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from common.signing_key import new_key

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
INSTALLERS = ['install.sh', 'backend/install-webclerk.sh', 'backend/tools/webclerk-entrypoint.sh']


def _code(script):
    """The script without its comment lines."""
    return '\n'.join(x for x in (REPO / script).read_text().splitlines() if not x.lstrip().startswith('#'))


def _write_env(folder, kind, portal):
    writer = re.search(r'^write_env\(\) \{\n.*?^\}', (REPO / 'install.sh').read_text(), re.S | re.M).group(0)
    return subprocess.run(['bash', '-c', f'set -euo pipefail\n{writer}\nwrite_env "$1" "$2"', 'bash', kind, portal],
                          cwd=folder, capture_output=True, text=True, timeout=60)


def _values(path):
    pairs = [line.split('=', 1) for line in path.read_text().splitlines() if re.match(r'[A-Z_]+=', line)]
    return dict(pairs)


def _starts(values):
    env = {**os.environ, **values, 'SECRET_KEY': new_key(), 'DJANGO_SETTINGS_MODULE': 'webclerk3_api.settings'}
    # The database name belongs with folders of its own (common/this_database.py): this is about the mode.
    env.pop('LOCAL_DATABASE_NAME', None)
    return subprocess.run([sys.executable, '-c', 'import webclerk3_api.settings'], cwd=BACKEND, env=env,
                          capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize('kind,portal,debug', [('live', 'https://name.example.test', 'False'),
                                               ('demo', 'http://localhost:5173', 'True')])
def test_what_the_installer_writes_the_server_accepts(tmp_path, kind, portal, debug):
    run = _write_env(tmp_path, kind, portal)
    assert run.returncode == 0, run.stderr
    values = _values(tmp_path / '.env')
    assert (values['DATA_SET_KIND'], values['DEBUG'], values['PORTAL_URL']) == (kind, debug, portal)
    assert stat.S_IMODE((tmp_path / '.env').stat().st_mode) == 0o600
    started = _starts(values)
    assert started.returncode == 0, started.stderr[-500:]


@pytest.mark.parametrize('kind,portal', [('live', 'http://localhost:5173'), ('live', ''), ('', ''), ('real', 'https://a.test')])
def test_an_answer_it_cannot_use_writes_nothing(tmp_path, kind, portal):
    run = _write_env(tmp_path, kind, portal)
    assert run.returncode != 0 and 'ERROR' in run.stderr
    assert not (tmp_path / '.env').exists()


def test_the_template_starts_too():
    values = {k: v for k, v in _values(BACKEND / '.env.template').items() if k in ('DEBUG', 'DATA_SET_KIND')}
    assert values == {'DEBUG': 'False', 'DATA_SET_KIND': 'live'}
    assert _starts(values).returncode == 0


@pytest.mark.parametrize('script', INSTALLERS)
def test_no_step_hides_its_failure(script):
    text = _code(script)
    assert re.search(r'^set -\S*e', text, re.M)
    for line in text.splitlines():
        if 'manage.py' in line or 'npm ' in line or 'pip"? install' in line:
            assert '| tail' not in line and '|| true' not in line and '2>/dev/null' not in line, line
    subprocess.run(['bash', '-n', str(REPO / script)], check=True, timeout=60)


@pytest.mark.parametrize('script,done', [('install.sh', 'installed successfully'),
                                         ('backend/install-webclerk.sh', 'WebClerk3 installed!')])
def test_success_is_said_only_after_the_check(script, done):
    text = _code(script)
    assert 'pipefail' in text, 'a failure on the left of a pipe stops it too'
    assert text.index('manage.py check') < text.index(done)


@pytest.mark.parametrize('script', INSTALLERS)
def test_no_installer_opens_the_development_server_to_the_network(script):
    assert '0.0.0.0' not in _code(script)
