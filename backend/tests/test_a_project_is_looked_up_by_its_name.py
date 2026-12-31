"""The project box on an Action lists its matches by the project's name (browser walk 2026-12-31, defect 35).

A lookup shows what its behavior names (``display``); with none the screen shows the first of display_name,
attention, name the record has, and a project's attention is its priority, so each match read "normal". The
behavior is the definition's: the code computes it, the shipped packages carry it, and core 0134 carries it to an
installed definition that is still as shipped.
"""
import copy
import json
from importlib import import_module
from pathlib import Path

import pytest

from apps.core.services.field_behaviors import get_field_behaviors

BACKEND = Path(__file__).resolve().parent.parent
POINTS_AT_A_PROJECT = ('action', 'touch', 'time_entry')
NAMED = {'type': 'lookup', 'model': 'project', 'display': 'name'}


def _typed(behavior):
    return {k: v for k, v in behavior.items() if k != 'label'}


@pytest.mark.parametrize('model', POINTS_AT_A_PROJECT)
def test_the_code_names_a_project_by_its_name(model):
    assert _typed(get_field_behaviors(model)['project_id']) == NAMED


def test_a_project_ida_column_still_shows_the_ida_it_holds():
    assert _typed(get_field_behaviors('action')['project_ida']) == {'type': 'lookup', 'model': 'project', 'value': 'ida', 'display': 'ida'}


def test_the_other_pointers_are_named_as_they_were():
    line = {k: _typed(v) for k, v in get_field_behaviors('order_line').items()}
    assert line['rep_id'] == {'type': 'lookup', 'model': 'rep', 'display': 'company'}
    assert line['assigned_to_id'] == {'type': 'lookup', 'model': 'contact', 'display': 'attention'}
    assert _typed(get_field_behaviors('item_xref')['item_ida']) == {'type': 'lookup', 'model': 'item', 'value': 'ida', 'display': 'ida'}


@pytest.mark.parametrize('package', ['init-bundle.json', 'demo-bundle.json', 'settings-bundle.json'])
def test_every_shipped_lookup_on_a_project_names_its_display(package):
    """Every one, on whatever model: a lookup on project with no display reads the priority."""
    bare = []
    for setting in json.loads((BACKEND / package).read_text())['settings']:
        if setting.get('purpose') != 'wc:model' or not isinstance(setting.get('config'), dict):
            continue
        for field, behavior in (setting['config'].get('behaviors') or {}).items():
            if isinstance(behavior, dict) and behavior.get('type') == 'lookup' and behavior.get('model') == 'project' \
                    and not behavior.get('display'):
                bare.append(f"{setting['parent_model']}.{field}")
    assert bare == []


def test_a_project_has_a_priority_in_attention_which_is_why_the_display_is_said():
    """What the walk saw: the record a lookup finds carries attention 'normal' beside its name."""
    from apps.transactions.models.project import Project
    assert Project._meta.get_field('attention').get_default() == 'normal'
    assert Project._meta.get_field('name') is not None


@pytest.mark.django_db
def test_an_installed_definition_as_shipped_before_takes_the_display_and_a_changed_one_is_left(capsys):
    from django.apps import apps
    from apps.core.models import Setting
    migration = import_module('apps.core.migrations.0134_a_project_is_looked_up_by_its_name')
    assert migration.MODELS == POINTS_AT_A_PROJECT
    assert {**migration.SHIPPED_BEFORE, 'display': migration.DISPLAY} == NAMED

    def stored(model):
        return Setting.objects.filter(purpose='wc:model', parent_model=model).order_by('pk').first()

    def set_entry(model, entry):
        row = stored(model)
        if row is None:
            row = Setting.authorized_create(name=f'{model} definition', parent_model=model, purpose='wc:model',
                                            scope='system', config={'behaviors': {}})
        config = copy.deepcopy(row.config or {})
        config.setdefault('behaviors', {})['project_id'] = entry
        config['behaviors']['status'] = {'type': 'select', 'label': 'status'}
        Setting.objects.filter(pk=row.pk).update(config=config)

    set_entry('action', {'type': 'lookup', 'label': 'project id', 'model': 'project'})          # as shipped before
    set_entry('touch', {'type': 'lookup', 'label': 'Project', 'model': 'project', 'display': 'ida'})   # a company's own
    set_entry('time_entry', {'type': 'number', 'label': 'project id'})                             # a company's own

    migration.name_it(apps, None)
    assert stored('action').config['behaviors']['project_id'] == {**NAMED, 'label': 'project id'}
    assert stored('action').config['behaviors']['status'] == {'type': 'select', 'label': 'status'}
    assert stored('touch').config['behaviors']['project_id'] == {'type': 'lookup', 'label': 'Project', 'model': 'project', 'display': 'ida'}
    assert stored('time_entry').config['behaviors']['project_id'] == {'type': 'number', 'label': 'project id'}
    said = capsys.readouterr().out
    assert "action: project_id now shows the project's name" in said
    assert "touch: its project_id behavior is the company's own" in said and 'time_entry: its project_id' in said

    before = {m: copy.deepcopy(stored(m).config) for m in POINTS_AT_A_PROJECT}
    migration.name_it(apps, None)                                                                  # a second run
    assert {m: stored(m).config for m in POINTS_AT_A_PROJECT} == before
    assert 'now shows' not in capsys.readouterr().out
