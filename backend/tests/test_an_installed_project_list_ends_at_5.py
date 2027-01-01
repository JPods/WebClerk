"""core 0137 takes "6 - Lowest" off an installed project's priority list, and nothing else (Q920: "drop 6")."""
import copy
from importlib import import_module

import pytest
from django.apps import apps

from apps.core.models import Setting

pytestmark = pytest.mark.django_db
SHIPPED = [{'label': label, 'value': n} for n, label in enumerate(
    ('1 - Highest', '2 - High', '3 - Medium', '4 - Normal', '5 - Low', '6 - Lowest'), 1)]


def _install(model, options):
    setting = Setting.objects.filter(purpose='wc:model', parent_model=model).first() or Setting(
        purpose='wc:model', parent_model=model, name=model)
    setting.config = {**(setting.config or {}), 'note': 'ours',
                      'selectlists': {'status': [{'label': 'Open', 'value': 'open'}], 'priority': copy.deepcopy(options)}}
    setting.save()
    return setting.pk


def _config(pk):
    return Setting.objects.get(pk=pk).config


def _run():
    import_module('apps.core.migrations.0137_a_projects_priority_list_ends_at_5').drop_six(apps, None)


def test_only_the_projects_six_goes_and_a_second_run_changes_nothing():
    project, action = _install('project', SHIPPED), _install('action', SHIPPED)
    before, actions = _config(project), _config(action)
    _run()
    expected = copy.deepcopy(before)
    expected['selectlists']['priority'] = SHIPPED[:5]
    assert _config(project) == expected and _config(action) == actions
    _run()
    assert _config(project) == expected


def test_what_a_person_edited_stays(capsys):
    edited = [{'label': '5 - Someday', 'value': 5, 'color': 'grey'}, SHIPPED[5], {'label': '1 - Now', 'value': 1}]
    pk = _install('project', edited)
    _run()
    assert _config(pk)['selectlists']['priority'] == [edited[0], edited[2]]
    own = [*SHIPPED[:5], {'label': '6 - Parked', 'value': 6}]
    pk = _install('project', own)
    capsys.readouterr()
    _run()
    assert _config(pk)['selectlists']['priority'] == own and '6 - Parked' in capsys.readouterr().out


@pytest.mark.parametrize('options', [None, [], 'x', ['6 - Lowest']])
def test_a_list_it_does_not_know_is_left(options):
    pk = _install('project', options)
    _run()
    assert _config(pk)['selectlists']['priority'] == options
