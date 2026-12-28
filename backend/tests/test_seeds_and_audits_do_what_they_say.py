"""Commands that did more than they were asked: a mistyped model seeded every model (L8b-055), and an
audit called read-only rewrote records (L8b-058, L9-104)."""
from io import StringIO

import pytest
from django.core.management import CommandError, call_command, get_commands

from apps.core import layouts
from apps.core.models import Action, Setting
from tests.conftest import make_setting

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize('options', [{}, {'force': True}, {'dry_run': True}])
def test_a_mistyped_model_is_refused_and_nothing_is_seeded(options):
    before = list(Setting.objects.order_by('pk').values_list('pk', 'version'))
    with pytest.raises(CommandError, match='ordr'):
        call_command('seed_model_definitions', model='ordr', stdout=StringIO(), **options)
    assert list(Setting.objects.order_by('pk').values_list('pk', 'version')) == before


def test_the_schema_audit_reports_and_writes_nothing():
    wrong = Action.objects.create(action={'en': 'audited'})
    Action.objects.filter(pk=wrong.pk).update(metadata=['a list'], refs={'unknown': 1})
    before = Action.objects.filter(pk=wrong.pk).values().get()
    out = StringIO()
    call_command('audit_schema_compliance', records=True, model='action', stdout=out)
    assert f'action#{wrong.pk}: metadata is list' in out.getvalue() and 'FIXED' not in out.getvalue()
    assert Action.objects.filter(pk=wrong.pk).values().get() == before


@pytest.mark.parametrize('name', ['selectlist_bundle', 'seed_databrowser', 'seed_alice_layouts', 'seed_dd_cards'])
def test_a_command_that_wrote_a_second_copy_of_a_shipped_list_is_gone(name):
    """L8b-075 lost an account list's GL accounts on the way back in; L8b-048 and L8b-051 laid layouts
    beside the definition; L8b-083 kept the cards twice. The bundles and the definitions hold them."""
    assert name not in get_commands()


@pytest.mark.parametrize('switch', ['--fix', '--enforce'])
def test_the_schema_audit_has_no_switch_that_writes(switch):
    with pytest.raises(CommandError):
        call_command('audit_schema_compliance', switch)


def test_a_missing_layouts_file_stops_the_seed(monkeypatch, tmp_path):
    """L8b-008: it gave every model a guessed layout and said nothing."""
    monkeypatch.setattr(layouts, '_designed', None)
    monkeypatch.setattr(layouts, 'DESIGNED', tmp_path / 'layouts.json')
    with pytest.raises(FileNotFoundError):
        layouts.build('order')


def test_a_model_that_does_not_import_is_an_error_not_a_definition_with_no_fields(monkeypatch):
    """L8b-009: every exception became an empty field map, and an empty map was stored."""
    from apps.core.services import field_behaviors

    class Broken:
        def import_model(self):
            raise ImportError('no such module')
    monkeypatch.setattr(field_behaviors, 'get_model_meta', lambda key: Broken())
    with pytest.raises(ImportError):
        field_behaviors.get_model_field_map('order')


def test_schemas_that_do_not_load_are_an_error_not_forms_with_no_behaviors(monkeypatch):
    from common.schemas import transaction_envelopes

    def broken():
        raise TypeError('a schema is wrong')
    monkeypatch.setattr(transaction_envelopes, 'get_all_leaf_behaviors', broken)
    from apps.core.services import field_behaviors
    with pytest.raises(TypeError):
        field_behaviors._build_leaf_behaviors()


def test_seed_layouts_names_the_definition_it_could_not_save():
    Setting.objects.filter(purpose='wc:model', parent_model='tag').delete()
    row = make_setting(purpose='wc:model', parent_model='tag', name='tag', config={'layout': {}})
    Setting.objects.filter(pk=row.pk).update(config={'layout': {}, 'defaults': {'fields': {'no_such_field': 1}}})
    with pytest.raises(CommandError, match='tag definition was not saved'):
        call_command('seed_layouts', model='tag', apply=True, stdout=StringIO())
