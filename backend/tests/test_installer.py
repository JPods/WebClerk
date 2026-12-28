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


def _code():
    """install.sh without its comment lines."""
    return '\n'.join(x for x in (REPO / 'install.sh').read_text().splitlines() if not x.lstrip().startswith('#'))


def _function(name):
    return re.search(rf'^{name}\(\) \{{\n.*?^\}}', (REPO / 'install.sh').read_text(), re.S | re.M).group(0)


def _write_env(folder, kind, portal):
    writer = _function('write_env')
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


def test_the_kind_of_data_is_said_once():
    """The screens' build read its own copy, which said live over the installer's demo (D1): the kind is in
    backend/.env alone, and the screens know the server's list of kinds."""
    from apps.core.services.data_set import KINDS
    frontend = REPO / 'frontend'
    said = [p.name for p in (frontend / '.env', frontend / '.env.production')
            if re.search(r'^\s*VITE_DATA_SET_', p.read_text(), re.M)]
    assert said == [] and 'VITE_DATA_SET' not in _code()
    listed = re.search(r'DATA_SET_KINDS = \[(.*?)\]', (frontend / 'dataSetKind.ts').read_text()).group(1)
    assert tuple(re.findall(r'"(\w+)"', listed)) == KINDS
    assert '|'.join(KINDS) + ')' in _code()


def test_there_is_one_installer():
    """The second looked for a repository that no longer exists and said installed with no screens built."""
    others = [p.name for folder in (REPO, BACKEND, BACKEND / 'tools') for p in folder.glob('*.sh')
              if re.search(r'install-webclerk|entrypoint', p.name)]
    assert others == []


def test_no_step_hides_its_failure():
    text = _code()
    assert re.search(r'^set -Eeuo pipefail', text, re.M), 'a failure on the left of a pipe stops it too'
    for line in text.splitlines():
        if re.search(r'manage\.py|npm |pip install|psql -d|createdb', line):
            assert not re.search(r'\| tail|\|\| true|2>/dev/null', line), line
    subprocess.run(['bash', '-n', str(REPO / 'install.sh')], check=True, timeout=60)


def test_success_is_said_only_after_the_screens_are_built_and_the_check_passes():
    text = _code()
    done = text.index('installed successfully')
    assert text.index('npm run build') < text.index('manage.py check') < done


def test_it_opens_no_server_to_the_network():
    assert '0.0.0.0' not in _code()


@pytest.mark.django_db
def test_the_commands_that_fill_a_new_database_do():
    """The two the installer runs, on a database emptied of what the test set-up puts in it."""
    from django.core.management import call_command

    from apps.accounts.models import Term
    from apps.core.models import Setting
    from apps.core.services import access
    from apps.core.services.definition_scan import scan
    commands = re.findall(r'manage\.py (seed_\w+|unpack_\w+)', _code())
    assert commands == ['seed_freshstart', 'unpack_init_bundle']
    Term.objects.all().delete()
    Setting.objects.all()._raw_delete('default')
    access.clear_cache()
    for command in commands:
        call_command(command, verbosity=0)
    assert Setting.objects.filter(purpose='wc:company_profile').exists()
    assert scan() == {'refused': [], 'no_list': [], 'no_model': [], 'stale': [], 'inline': []}
