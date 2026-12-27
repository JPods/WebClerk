"""Every path WebClerk itself answers (doors.DOORS) is passed to it by the shipped nginx file and by
the development server's proxy. The Journal Formatter was in neither: its address answered on the
server's own port and was a 404 where people open WebClerk."""
import re
from pathlib import Path

import pytest

from apps.core.services.doors import DOORS

ROOT = Path(__file__).resolve().parent.parent
NGINX = (ROOT / 'tools/deploy/nginx/webclerk3.conf').read_text()
VITE = (ROOT.parent / 'frontend/vite.config.ts').read_text()


def _nginx_passes(door):
    for exact, path, body in re.findall(r'location\s+(=\s+)?(/\S*)\s*\{([^}]*)\}', NGINX):
        if 'proxy_pass' in body and (door == path if exact else door.startswith(path)):
            return True
    return False


@pytest.mark.parametrize('door', DOORS)
def test_nginx_passes_it(door):
    assert _nginx_passes(door)


@pytest.mark.parametrize('door', DOORS)
def test_the_development_server_passes_it(door):
    proxied = re.findall(r'^\s*"(/[^"]*)":\s*\{\s*target: apiTarget', VITE, re.M)
    assert any(door.startswith(p) for p in proxied)


def test_the_server_is_told_the_visitors_address_and_scheme_on_every_passed_path():
    """A live server answers over https only and trusts one proxy: a location that omits these is
    redirected in a loop, or refused."""
    for _exact, path, body in re.findall(r'location\s+(=\s+)?(/\S*)\s*\{([^}]*)\}', NGINX):
        if 'proxy_pass' in body:
            assert 'X-Forwarded-For   $remote_addr' in body and 'X-Forwarded-Proto $scheme' in body, path
