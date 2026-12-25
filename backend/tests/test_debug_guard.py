"""DEBUG is refused on live data, by setting, not hostname (security audit M2, Bill 2026-11-29)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from common.signing_key import new_key

BACKEND = Path(__file__).resolve().parents[1]


def _start(debug, kind):
    env = {**os.environ, 'DEBUG': debug, 'SECRET_KEY': new_key(), 'DJANGO_SETTINGS_MODULE': 'webclerk3_api.settings'}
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
