"""Hook points are written model~verb_moment (Bill, 2026-11-29). One form; the old one is refused
with the new spelling, and a command rewrites what is stored."""
from io import StringIO

import pytest
from django.core.management import call_command

from apps.core.services import report_hooks

pytestmark = pytest.mark.django_db


def test_a_slot_is_written_with_a_tilde():
    assert report_hooks.slot_point('order', 'complete', 'pre') == 'order~complete_pre'


def test_the_old_form_is_refused_with_the_new_spelling():
    problems = report_hooks.validate_hooks({'point': 'invoice.save_pre', 'before': []})
    assert any("write it 'invoice~save_pre'" in p for p in problems)


def test_the_seeded_registry_is_in_the_new_form():
    from apps.core.management.commands.seed_hook_points import POINTS
    assert POINTS and all('~' in p and '.' not in p for p in POINTS)


def _registry(points):
    from apps.core.models import Setting
    setting = Setting.objects.filter(purpose=report_hooks.HOOK_POINTS_PURPOSE).first() or \
        Setting(purpose=report_hooks.HOOK_POINTS_PURPOSE, name='Hook points')
    setting._setting_create_authorized = True
    setting.config, setting.is_active = {'points': points}, True
    setting.save()
    return setting


def test_the_command_reports_then_rewrites_stored_points():
    from apps.core.models import Report
    setting = _registry({'invoice.save_post': {'may_set': []}, 'order~save_post': {'may_set': []}})
    report = Report.objects.create(name='Hooked', is_active=True, config={})
    Report.objects.filter(pk=report.pk).update(config={'hooks': {'point': 'invoice.save_post'}})   # as stored before
    out = StringIO()
    call_command('rewrite_hook_points', stdout=out)
    assert 'invoice.save_post -> invoice~save_post' in out.getvalue()
    report.refresh_from_db()
    assert report.config['hooks']['point'] == 'invoice.save_post'
    call_command('rewrite_hook_points', '--apply', stdout=StringIO())
    report.refresh_from_db()
    setting.refresh_from_db()
    assert report.config['hooks']['point'] == 'invoice~save_post'
    assert set(setting.config['points']) == {'invoice~save_post', 'order~save_post'}
    out = StringIO()
    call_command('rewrite_hook_points', stdout=out)
    assert 'Nothing to rewrite' in out.getvalue()
