"""DEBUG is refused on live data, by setting, not hostname (security audit M2, Bill 2026-11-29)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from common.signing_key import new_key

BACKEND = Path(__file__).resolve().parents[1]


def _start(debug, kind, **more):
    env = {**os.environ, 'DEBUG': debug, 'SECRET_KEY': new_key(), 'DJANGO_SETTINGS_MODULE': 'webclerk3_api.settings',
           'TRUSTED_PROXY_HOPS': '0', 'PORTAL_URL': 'https://name.example.test', **more}
    env.pop('DATA_SET_KIND', None)
    if kind is not None:
        env['DATA_SET_KIND'] = kind
    return subprocess.run([sys.executable, '-c', 'import webclerk3_api.settings'], cwd=BACKEND, env=env,
                          capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize('kind', ['live', 'LIVE'])
def test_debug_on_live_data_refuses_to_start(kind):
    run = _start('True', kind)
    assert run.returncode != 0 and 'refusing to start' in run.stderr


@pytest.mark.parametrize('kind', ['dev', 'demo', 'training'])
def test_debug_on_dev_demo_or_training_data_starts(kind):
    run = _start('True', kind)
    assert run.returncode == 0, run.stderr[-500:]


def test_no_debug_on_live_starts():
    assert _start('False', 'live').returncode == 0


@pytest.mark.parametrize('value', ['', '-1', 'one'])
def test_without_trusted_proxy_hops_the_server_refuses_to_start(value):
    """Review of fix/w8, change 5: no default that trusts a header nobody of ours set. An empty
    value in the environment stands for a missing line (it outranks any .env on this machine)."""
    result = _start('False', 'live', TRUSTED_PROXY_HOPS=value)
    assert result.returncode != 0
    assert 'TRUSTED_PROXY_HOPS' in result.stderr
    if not value:
        assert 'will not start' in result.stderr and 'TRUSTED_PROXY_HOPS=0' in result.stderr
