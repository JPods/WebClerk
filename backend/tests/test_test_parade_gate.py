"""The test parade's manifest and run start pytest on the server: an admin or a superuser only,
the run by POST, only on a developer's server (DEBUG), and only a tier's marker reaches the
subprocess (audit R-003, S1-005: any login, a portal customer included, started a run with a GET
and two unchecked arguments)."""
import secrets
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.views import testing_parade as view

pytestmark = pytest.mark.django_db

MANIFEST = '/wcapi/_test_parade_manifest/'
RUN = '/wcapi/_test_parade_run/'
SUMMARY = {'total': 0, 'passed': 0, 'failed': 0, 'errors': 0, 'skipped': 0}


def _client(role=None, superuser=False):
    client = APIClient()
    if superuser:
        user = Contact.objects.create_superuser(email='t-parade-su@example.com', password=secrets.token_urlsafe(16))
    elif role:
        user = Contact.objects.create(email=f't-parade-{role}@example.com', role=role)
    else:
        return client
    client.force_authenticate(user)
    return client


@pytest.fixture
def subprocess_run(settings):
    """No test here starts pytest: the subprocess call is watched, never made. A developer's
    server (DEBUG) unless the test says otherwise."""
    settings.DEBUG = True
    with mock.patch.object(view.subprocess, 'run') as run:
        run.return_value = mock.Mock(stdout='', stderr='', returncode=0)
        yield run


@pytest.mark.parametrize('role', [None, 'customer', 'buyer', 'vendor', 'manufacturer', 'rep', 'agent',
                                  'sales', 'accounting', 'support', 'warehouse', 'production'])
def test_only_an_admin_reaches_the_subprocess(role, subprocess_run):
    client = _client(role)
    assert client.get(MANIFEST, HTTP_HOST='localhost').status_code in (401, 403)
    assert client.post(RUN, {'marker': 'smoke'}, format='json', HTTP_HOST='localhost').status_code in (401, 403)
    subprocess_run.assert_not_called()


@pytest.mark.parametrize('who', [{'role': 'admin'}, {'superuser': True}])
def test_an_admin_and_a_superuser_still_list_and_run(who, subprocess_run):
    client = _client(**who)
    listed = client.get(MANIFEST, HTTP_HOST='localhost')
    assert listed.status_code == 200, listed.content
    assert [t['marker'] for t in listed.json()['data']['tiers']] == [t['marker'] for t in view.TEST_TIERS]
    ran = client.post(RUN, {'marker': 'smoke'}, format='json', HTTP_HOST='localhost')
    assert ran.status_code == 200, ran.content
    assert ran.json()['data']['marker_filter'] == 'smoke'
    collect, run = (c.args[0] for c in subprocess_run.call_args_list)
    assert '--collect-only' in collect
    assert run[-2:] == ['-m', 'smoke']


def test_a_run_is_not_started_by_get(subprocess_run):
    r = _client(superuser=True).get(RUN + '?marker=smoke', HTTP_HOST='localhost')
    assert r.status_code == 405
    subprocess_run.assert_not_called()


@pytest.mark.parametrize('body', [{'marker': 'smoke or True'}, {'marker': '-p evil'}, {'marker': ['smoke']},
                                  {'marker': 'slow'}])
def test_a_marker_that_is_not_a_tier_is_refused(body, subprocess_run):
    r = _client(superuser=True).post(RUN, body, format='json', HTTP_HOST='localhost')
    assert r.status_code == 400, r.content
    subprocess_run.assert_not_called()


def test_a_file_from_the_caller_never_reaches_the_subprocess(subprocess_run):
    r = _client(superuser=True).post(RUN + '?file=/etc/passwd&marker=slow', {'file': '--rootdir=/tmp', 'file_path': 'x.py'},
                                     format='json', HTTP_HOST='localhost')
    assert r.status_code == 200, r.content
    cmd = subprocess_run.call_args.args[0]
    assert cmd[1:] == ['-m', 'pytest', '--no-cov', '--tb=line', '-v', '--no-header']
    assert 'file_filter' not in r.json()['data']


def test_a_server_that_is_not_a_developers_starts_nothing(subprocess_run, settings):
    settings.DEBUG = False
    client = _client(superuser=True)
    assert client.get(MANIFEST, HTTP_HOST='localhost').status_code == 404
    assert client.post(RUN, {'marker': 'smoke'}, format='json', HTTP_HOST='localhost').status_code == 404
    subprocess_run.assert_not_called()
