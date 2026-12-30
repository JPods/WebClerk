"""The side menu a person is shown before they save one, and what an installation that is running is given
(browser pass 2026-12-30, defect 11: "Inventory Adjustment" was in no role's menu as installed)."""
import importlib
import re
from pathlib import Path

import pytest
from django.utils.crypto import get_random_string

from apps.core.services.ui_config import DEFAULT_UI_CONFIG, get_ui_config, save_ui_config

FRONTEND = Path(__file__).resolve().parents[2] / 'frontend' / 'src'


def _person(django_user_model, role='warehouse', **more):
    return django_user_model.objects.create_user(
        email=f'{role}-{get_random_string(6).lower()}@example.fake', password=get_random_string(20), role=role, **more)


def _browser_default(key):
    """The list the browser holds until the server's answer arrives (utils/contactUI.ts DEFAULTS.navbar)."""
    text = (FRONTEND / 'utils' / 'contactUI.ts').read_text()
    navbar = text[text.index('  navbar: {'):text.index('  console: {')]
    found = re.search(key + r':\s*\[(.*?)\]', navbar, re.S)
    return re.findall(r"'([^']+)'", found.group(1))


@pytest.mark.django_db
@pytest.mark.parametrize('role', ['warehouse', 'accounting', 'sales', 'admin'])
def test_a_person_who_saved_no_menu_is_shown_inventory_adjustment(django_user_model, role):
    from rest_framework.test import APIClient
    api = APIClient()
    api.force_authenticate(_person(django_user_model, role))
    answer = api.post('/wcapi/_manage/', {'action': 'get_ui_config', 'params': {}}, format='json')
    assert answer.status_code == 200, answer.content
    assert 'adjust' in answer.json()['data']['navbar']['dashboards']


def test_the_browser_and_the_server_hold_one_default_menu():
    for key in ('dashboards', 'models'):
        assert _browser_default(key) == DEFAULT_UI_CONFIG['navbar'][key], key
    # and the side menu knows every entry of it: its address and its name
    sidebar = (FRONTEND / 'layout' / 'AppSidebar.tsx').read_text()
    offered = re.search(r"const ALL_DASHBOARDS = \[(.*?)\]", sidebar).group(1)
    assert set(DEFAULT_UI_CONFIG['navbar']['dashboards']) <= set(re.findall(r"'([^']+)'", offered))


@pytest.mark.django_db
def test_an_installation_that_is_running_gets_it_in_each_saved_menu_and_nothing_else_changes(django_user_model):
    from django.apps import apps
    moved = importlib.import_module('apps.core.migrations.0131_inventory_adjustment_in_a_saved_side_menu')
    own = ['dashboard', 'kanban', 'journalize']
    saved, has_it, none = (_person(django_user_model, 'warehouse'), _person(django_user_model, 'accounting'),
                           _person(django_user_model, 'sales'))
    owner = _person(django_user_model, 'admin', is_superuser=True)
    rep = _person(django_user_model, 'rep')
    save_ui_config({'navbar': {'dashboards': own, 'models': ['item']}, 'theme': {'active': 'light'}}, saved.pk)
    save_ui_config({'navbar': {'dashboards': ['adjust', 'dashboard']}}, has_it.pk)
    save_ui_config({'navbar': {'dashboards': own}}, owner.pk)
    save_ui_config({'navbar': {'dashboards': own}}, rep.pk)
    save_ui_config({'navbar': {'models': ['item']}}, none.pk)             # a menu of models only: no dashboards saved
    before = {p.pk: (type(p).objects.get(pk=p.pk).version, type(p).objects.get(pk=p.pk).dt_modified) for p in (saved, none)}

    moved.forward(apps, None)
    moved.forward(apps, None)                                             # twice: added once

    def ui(person):
        return type(person).objects.get(pk=person.pk).config.get('ui') or {}
    assert ui(saved) == {'navbar': {'dashboards': [*own, 'adjust'], 'models': ['item']}, 'theme': {'active': 'light'}}
    assert ui(has_it)['navbar']['dashboards'] == ['adjust', 'dashboard']
    assert ui(owner)['navbar']['dashboards'] == [*own, 'adjust']
    assert ui(rep)['navbar']['dashboards'] == own                         # a rep makes no workorder
    assert ui(none) == {'navbar': {'models': ['item']}}                   # nothing saved, nothing written: the default shows it
    assert 'adjust' in get_ui_config(none.pk)['navbar']['dashboards']
    assert before == {p.pk: (type(p).objects.get(pk=p.pk).version, type(p).objects.get(pk=p.pk).dt_modified) for p in (saved, none)}
    # Taken off afterwards, it stays off: nothing puts it back but the person.
    save_ui_config({'navbar': {'dashboards': own}}, saved.pk)
    assert get_ui_config(saved.pk)['navbar']['dashboards'] == own
    assert moved.Migration.operations[0].reverse_code is moved.migrations.RunPython.noop
