"""prune_definition_leaves: dead leaves out of a definition's access lists, report first (2026-11-30)."""
import pytest
from django.core.management import call_command

from apps.core.models import Setting

pytestmark = pytest.mark.django_db


def test_report_then_apply_removes_only_the_named_leaves(capsys):
    s = Setting.objects.filter(purpose='wc:model', parent_model='serial').first()
    config = dict(s.config or {})
    access = dict(config.get('access') or {})
    access['sets'] = {**(access.get('sets') or {}), 'all': ['id', 'status', 'config.vendor_id']}
    config['access'] = access
    Setting.objects.filter(pk=s.pk).update(config=config)
    call_command('prune_definition_leaves', 'serial', 'config.vendor_id')
    assert 'config.access.sets.all: config.vendor_id' in capsys.readouterr().out
    s.refresh_from_db()
    assert 'config.vendor_id' in s.config['access']['sets']['all']
    call_command('prune_definition_leaves', 'serial', 'config.vendor_id', '--apply')
    s.refresh_from_db()
    assert s.config['access']['sets']['all'] == ['id', 'status']
