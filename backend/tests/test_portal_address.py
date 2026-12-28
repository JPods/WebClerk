"""A company runs WebClerk on its own domain, named once in PORTAL_URL: the host answered, the origin a
browser may write from, and nothing wider (I3). Before, only localhost and .webclerk.com were answered."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from common.portal_address import UnusableAddress, origin_of
from common.signing_key import new_key

BACKEND = Path(__file__).resolve().parents[1]
READ = '''
import json, webclerk3_api.settings as s
print('READ ' + json.dumps([s.PORTAL_URL, s.ALLOWED_HOSTS, s.CSRF_TRUSTED_ORIGINS, s.CORS_ALLOWED_ORIGINS,
      getattr(s, 'SESSION_COOKIE_DOMAIN', None), getattr(s, 'CSRF_COOKIE_DOMAIN', None)]))'''


def _server(portal, debug='False', kind='live', code=READ, hops='1'):
    env = {**os.environ, 'PORTAL_URL': portal, 'DEBUG': debug, 'DATA_SET_KIND': kind, 'SECRET_KEY': new_key(),
           'TRUSTED_PROXY_HOPS': hops, 'DJANGO_SETTINGS_MODULE': 'webclerk3_api.settings'}
    env.pop('LOCAL_DATABASE_NAME', None)
    run = subprocess.run([sys.executable, '-c', code], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120)
    read = re.search(r'^READ (.*)$', run.stdout, re.M)
    return run, json.loads(read.group(1)) if read else None


def test_a_live_server_answers_to_its_own_domain_and_to_no_other():
    run, read = _server('https://Shop.Example.test/')
    assert run.returncode == 0, run.stderr[-500:]
    mine = 'https://shop.example.test'
    assert read == [mine, ['localhost', '127.0.0.1', 'shop.example.test'], [mine], [mine], None, None]


ASK = '''
import django; django.setup()
from django.core.exceptions import DisallowedHost
from django.test import RequestFactory
def answered(host):
    try: return RequestFactory().get('/', HTTP_HOST=host).get_host() == host
    except DisallowedHost: return False
import json
print('READ ' + json.dumps([answered(h) for h in
      ('shop.example.test', 'other.example.test', 'x.shop.example.test', 'app.webclerk.com')]))'''


def test_django_itself_refuses_every_other_name():
    run, read = _server('https://shop.example.test', code=ASK)
    assert read == [True, False, False, False], run.stderr[-500:]


@pytest.mark.parametrize('portal,said', [('', 'is not set'), ('http://shop.example.test', 'begin with https://'),
                                         ('https://shop.example.test/app/', 'root of its own address')])
def test_a_live_server_does_not_start_without_a_usable_address_and_says_what_to_write(portal, said):
    run, _ = _server(portal)
    assert run.returncode != 0
    assert said in run.stderr and 'PORTAL_URL=https://name.example.com' in run.stderr


def test_the_development_ports_are_let_in_only_under_debug():
    _, read = _server('', debug='True', kind='demo', hops='0')
    assert read[0] == 'http://localhost:5173' and 'http://localhost:5174' in read[2] and read[2] == read[3]


def test_a_debug_server_behind_a_proxy_does_not_take_itself_for_localhost():
    """It started without a word and refused its own public name to every visitor."""
    run, read = _server('', debug='True', kind='demo', hops='1')
    assert run.returncode != 0 and read is None
    assert 'PORTAL_URL is' in run.stderr and 'is not set' in run.stderr
    _, read = _server('https://demo.example.test', debug='True', kind='demo', hops='1')
    assert read[0] == 'https://demo.example.test' and 'demo.example.test' in read[1]


@pytest.mark.parametrize('text', ['*', 'https://*', 'https://*.example.test', 'https://.example.test', 'shop.example.test',
                                  'https://', 'https://a_b.example.test', 'https://me@shop.example.test',
                                  'https://shop.example.test:port', 'https://shop.example.test?x=1',
                                  'https://a.test,https://b.test', 'https://bücher.example.test', 'ftp://a.test'])
def test_what_is_not_one_plain_address_is_refused(text):
    for https_only in (True, False):
        with pytest.raises(UnusableAddress):
            origin_of(text, https_only=https_only)


@pytest.mark.parametrize('text,origin', [('https://a.example.test:443', 'https://a.example.test'),
                                         ('https://a.example.test:8443/', 'https://a.example.test:8443'),
                                         (' https://xn--bcher-kva.example.test ', 'https://xn--bcher-kva.example.test')])
def test_it_is_kept_as_a_browser_writes_it(text, origin):
    assert origin_of(text, https_only=True) == origin


def test_no_domain_of_ours_is_built_in():
    """In the lines that decide which names and origins are answered."""
    source = (BACKEND / 'webclerk3_api' / 'settings.py').read_text()
    lines = source[source.index('PORTAL_URL = '):source.index('INSTALLED_APPS = [')]
    assert 'ALLOWED_HOSTS' in lines and 'CORS_ALLOWED_ORIGINS' in lines
    assert not re.search(r'webclerk|webserving|\*\.', lines)
