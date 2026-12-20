"""Is this demo data? One function answers, from the server and the database together (2026-12-20)."""
import ast
import pathlib
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from rest_framework.test import APIClient

from apps.core.models import Setting
from apps.core.services import data_set

pytestmark = pytest.mark.django_db


def _database_says(kind):
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'data_set': {'kind': kind}}
    company.save()


@pytest.mark.parametrize('server, database, agreed', [
    ('demo', 'demo', 'demo'), ('training', 'training', 'training'), ('dev', 'dev', 'dev'),
    ('demo', None, 'live'), ('demo', 'live', 'live'), ('demo', 'training', 'live'),
    ('live', 'demo', 'live'), ('live', 'live', 'live'), ('production', 'production', 'live')])
def test_a_kind_is_believed_only_when_both_say_it(settings, server, database, agreed):
    settings.DATA_SET_KIND = server
    if database:
        _database_says(database)
    assert data_set.data_set_kind() == agreed
    assert data_set.is_demo() is (agreed == 'demo')
    assert data_set.is_disposable() is (agreed != 'live')


def test_the_browser_is_told_what_both_agree_on(settings):
    settings.DATA_SET_KIND = 'demo'
    told = lambda: APIClient().get('/wcapi/_system_info/').json()['data']['data_set']  # noqa: E731
    assert (told()['id'], told()['is_demo']) == ('live', False)
    _database_says('demo')
    assert (told()['id'], told()['is_demo']) == ('demo', True)


def test_the_command_writes_only_what_the_server_says(settings):
    settings.DATA_SET_KIND = 'demo'
    with pytest.raises(CommandError, match='Nothing was written'):
        call_command('mark_data_set', 'training', '--apply')
    with pytest.raises(CommandError, match='not a kind'):
        call_command('mark_data_set', 'production', '--apply')
    out = StringIO()
    call_command('mark_data_set', 'demo', stdout=out)
    assert 'add --apply' in out.getvalue() and data_set.database_kind() == ''
    before = dict(Setting.objects.get(purpose='wc:company_profile').config)
    call_command('mark_data_set', 'demo', '--apply', stdout=out)
    after = Setting.objects.get(purpose='wc:company_profile').config
    assert data_set.is_demo() and after == {**before, 'data_set': {'kind': 'demo'}}


@pytest.mark.parametrize('command', ['seed_demo_layers', 'seed_demo_documents', 'reset_item_quantities'])
def test_the_demo_tools_refuse_data_the_database_calls_live(settings, command):
    settings.DATA_SET_KIND = 'demo'          # the server alone is not believed
    with pytest.raises(CommandError, match='demo'):
        call_command(command)


def test_debug_on_live_data_is_a_finding(settings, demo_data):
    from apps.core.services.security_check import check_platform
    found = lambda: 'debug_on' in str(check_platform())  # noqa: E731
    settings.DEBUG = True
    assert not found()
    settings.DATA_SET_KIND = 'live'
    assert found()


def test_no_other_module_asks_the_environment():
    """settings.py guards DEBUG before there is a database; everything else asks data_set."""
    root = pathlib.Path(__file__).resolve().parents[1] / 'apps'
    asks = []
    for path in root.rglob('*.py'):
        text = path.read_text()
        if 'DATA_SET_KIND' not in text or path.name == 'data_set.py':
            continue
        for node in ast.walk(ast.parse(text)):
            if ((isinstance(node, ast.Attribute) and node.attr == 'DATA_SET_KIND')
                    or (isinstance(node, ast.Constant) and node.value == 'DATA_SET_KIND')):
                asks.append(f'{path.relative_to(root)}:{node.lineno}')
    assert asks == []
