"""seed_freshstart stops, and exits non-zero, when a step fails (w4 report, 2026-12-25).

It printed "<step> failed" and went on to "complete" with exit 0, so install.sh said "installed"
over a database that was not seeded. On an empty database the step that failed was
seed_model_definitions, which ran before the terms it lists were there.
"""
import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.management.commands import seed_freshstart

pytestmark = pytest.mark.django_db


def test_a_failed_step_stops_the_seed_and_is_named(monkeypatch):
    ran = []

    def fake(name, **kwargs):
        ran.append(name)
        if name == 'seed_company_settings':
            raise RuntimeError('no company')

    monkeypatch.setattr(seed_freshstart, 'call_command', fake)
    with pytest.raises(CommandError, match='seed_company_settings failed: no company'):
        seed_freshstart.Command().handle()
    assert ran[-1] == 'seed_company_settings' and 'install_chart' not in ran


def test_every_step_runs_on_a_database_with_no_terms_and_no_definitions():
    """As after migrate on an empty database, as near as a test database comes to it."""
    from apps.accounts.models import Term
    from apps.core.models import Setting
    Term.objects.all().delete()
    Setting.objects.filter(purpose='wc:model').delete()
    out = io.StringIO()
    call_command('seed_freshstart', stdout=out)
    assert 'failed' not in out.getvalue() and 'seed_freshstart complete' in out.getvalue()
    assert Term.objects.exists() and Setting.objects.filter(purpose='wc:model', parent_model='order').exists()
    # L8b-051: a model's layouts are in its one definition; two seeds made a second Setting per model.
    assert Setting.objects.filter(purpose='wc:model', parent_model='order').get().config['layout']['list']
    assert not Setting.objects.filter(purpose='wc:workbench_fields').exists()


def test_terms_are_seeded_before_the_definitions_that_list_them():
    names = [name for name, _ in seed_freshstart.SEED_SEQUENCE]
    assert names.index('seed_terms') < names.index('seed_model_definitions')
