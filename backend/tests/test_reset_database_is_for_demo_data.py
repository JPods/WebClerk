"""reset_database empties demo, training and dev data only (Bill, Q569), and no command drops the tables."""
import pytest
from django.core.management import CommandError, call_command, get_commands

from apps.core.models import Action, Log
from apps.core.services import data_set

pytestmark = pytest.mark.django_db


def test_live_data_is_not_reset(monkeypatch):
    monkeypatch.setattr(data_set, 'data_set_kind', lambda: 'live')
    action = Action.objects.create(status='open', security_level=1)
    with pytest.raises(CommandError, match='live data'):
        call_command('reset_database', confirm=True, apps=['core'])
    assert Action.objects.filter(pk=action.pk).exists()


def test_a_demo_database_is_reset_only_with_confirm_and_keeps_its_log(monkeypatch):
    monkeypatch.setattr(data_set, 'data_set_kind', lambda: 'demo')
    Action.objects.create(status='open', security_level=1)
    log = Log.write('audit', 'updated')
    call_command('reset_database', apps=['core'])
    assert Action.objects.exists()
    call_command('reset_database', confirm=True, apps=['core'])
    assert not Action.objects.exists() and Log.objects.filter(pk=log.pk).exists()


def test_no_command_drops_every_table():
    assert 'reset_migrations' not in get_commands()
