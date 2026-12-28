"""No other doors (Bill, 2026-12-02): WebClerk answers only the paths it names, a package may
not open a route, and a path only a scanner asks for gets an empty 404."""
import os

import pytest
from django.test import override_settings

from apps.core.services import doors
from apps.core.services import security_check as chk

pytestmark = pytest.mark.django_db


# ── the middleware ──────────────────────────────────────────────────────

@pytest.mark.parametrize('path', [
    '/', '/.env', '/wcapi/.env', '/wcapi/.git/config', '/wp-login.php', '/wcapi/x.php',
    '/wcapi/backup.sql', '/admin/', '/admin/login/', '/wcapi/swagger/x.yml', '/phpmyadmin/',
    '/wcapi/wp-admin/setup', '/nothing-here', '/media/x.pdf', '/portal/.aws/credentials',
])
def test_a_path_that_is_not_a_door_gets_an_empty_404(client, path):
    response = client.get(path)
    assert response.status_code == 404, path
    assert response.content == b'', path                     # no page, no route list


@pytest.mark.parametrize('path', ['/wcapi/health/', '/wcapi/login/', '/wcapi/item/'])
def test_a_door_reaches_its_view(client, path):
    response = client.get(path)
    assert not (response.status_code == 404 and response.content == b''), path


def test_the_api_documentation_is_gone(client):
    from django.conf import settings
    routes = [r['route'] for r in doors.census()]
    assert not [r for r in routes if r in ('wcapi/schema/', 'wcapi/swagger/', 'wcapi/redoc/', 'admin/swagger/', '')]
    assert not [a for a in settings.INSTALLED_APPS if 'spectacular' in a]
    for path in ('/wcapi/schema/', '/wcapi/swagger/', '/wcapi/redoc/'):
        response = client.get(path)
        assert response.status_code != 200 and b'openapi' not in response.content.lower(), path


def test_an_item_number_with_a_dot_is_not_taken_for_a_scanner():
    assert doors.is_door('/wcapi/_image/item/AB-12.KEY/small')
    assert doors.is_door('/wcapi/get/bundle_init.json')
    assert not doors.is_door('/wcapi/_image/item/AB-12.key')


# ── the admin switch ────────────────────────────────────────────────────

def test_django_admin_is_off_unless_switched_on():
    from django.conf import settings
    routes = [r['route'] for r in doors.census()]
    if settings.ADMIN_ENABLED:
        assert '/admin/' in doors.doors() and any(r.startswith('admin/') for r in routes)
    else:
        assert '/admin/' not in doors.doors()
        assert not [r for r in routes if r.startswith('admin/')]


def test_admin_is_a_door_only_when_the_switch_is_on():
    with override_settings(ADMIN_ENABLED=True):
        assert doors.is_door('/admin/login/')
    with override_settings(ADMIN_ENABLED=False):
        assert not doors.is_door('/admin/login/')


# ── the census ──────────────────────────────────────────────────────────

def test_this_tree_has_no_other_doors():
    assert chk.check_door_list() == []


def test_the_lists_carry_nothing_stale():
    rows = doors.census()
    routes = {r['route'] for r in rows}
    views = {r['view'] for r in rows}
    assert [r for r in doors.FUNCTION_DOORS if r not in routes] == []
    stale = [v for v in doors.WIRED_VIEWS if v not in views and v != 'django.views.static.serve']   # DEBUG only
    assert stale == []


def test_a_route_a_package_opens_is_a_high_finding():
    rows = [{'route': 'wcapi/x/', 'view': 'apps.core.views.x.X', 'module': 'apps.core.views.x', 'own': True, 'function': False, 'limited': True},
            {'route': 'wcapi/schema/', 'view': 'drf_spectacular.views.SpectacularAPIView', 'module': 'drf_spectacular.views',
             'own': False, 'function': False, 'limited': True}]
    found = chk.check_door_list(rows=rows, door_list=('/wcapi/',))
    assert [f['code'] for f in found] == ['package_opened_door'] and found[0]['severity'] == 'high'
    assert 'drf_spectacular' in found[0]['message']


def test_a_route_outside_the_doors_and_an_unseen_plain_view_are_high_findings():
    rows = [{'route': 'debug/vars/', 'view': 'apps.core.views.d.dump', 'module': 'apps.core.views.d', 'own': True, 'function': True, 'limited': False}]
    found = chk.check_door_list(rows=rows, door_list=('/wcapi/',))
    assert sorted(f['code'] for f in found) == ['route_outside_doors', 'route_without_a_limit', 'unlisted_function_view']
    assert all(f['severity'] == 'high' for f in found)


# ── env files ───────────────────────────────────────────────────────────

def test_an_env_file_others_can_read_and_a_spare_copy_are_findings(tmp_path):
    for name, mode in (('.env', 0o600), ('.env.demo', 0o644), ('.env.bak-mail', 0o600),
                       ('.env.before-app-role', 0o600), ('.env.template', 0o644)):
        path = tmp_path / name
        path.write_text('X=1\n')
        os.chmod(path, mode)
    found = {f['code']: f for f in chk.check_env_files(tmp_path)}
    assert found['env_readable']['severity'] == 'high' and '.env.demo' in found['env_readable']['message']
    assert '.env.template' not in found['env_readable']['message']
    assert '.env.bak-mail' in found['env_spare_copy']['message'] and '.env.before-app-role' in found['env_spare_copy']['message']
    assert '.env.demo' not in found['env_spare_copy']['message']


def test_a_clean_env_folder_has_no_finding(tmp_path):
    path = tmp_path / '.env'
    path.write_text('X=1\n')
    os.chmod(path, 0o600)
    assert chk.check_env_files(tmp_path) == []
