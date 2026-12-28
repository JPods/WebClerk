"""The nightly cleanup changes no record by itself (Bill, 2026-12-25, Q630 and Q640; L7b-001, L7b-101, L9c-101).
Three ways led to the writer: the beat entry's task, the full run and the shell command."""
import pytest
from django.core.management import call_command
from django.forms.models import model_to_dict

from apps.ai_assistant import tasks
from apps.communications.models.address import Address
from apps.communications.models.phone import Phone


def _typed():
    """Rows as a person typed them, each one the old writer rewrote."""
    address = Address.objects.create(address1=' 1 Main St', city='Springfield ', state='il', zip='62701 ',
                                     country='US')
    phone = Phone.objects.create(number='(217) 555-0100', country_code='')
    return address, phone


def _stored(*rows):
    return [model_to_dict(type(row).objects.get(pk=row.pk)) for row in rows]


@pytest.mark.django_db
def test_the_nightly_task_changes_no_address_or_phone_field():
    rows = _typed()
    before = _stored(*rows)
    tasks.data_cleanup_task()
    assert _stored(*rows) == before


@pytest.mark.django_db
def test_the_full_run_changes_no_address_or_phone_field(monkeypatch):
    rows = _typed()
    before = _stored(*rows)
    for name in ('health_scoring_task', 'schema_drift_task', 'json_optimize_task', 'margin_tracking_task',
                 'velocity_task', 'layout_drift_task', 'relationship_scan_task', 'dedup_scan_task',
                 'accounting_watchdog_task', 'inventory_watchdog_task', 'select_list_watchdog_task'):
        monkeypatch.setattr(tasks, name, lambda *a, **k: {})      # the other jobs are not this test's
    tasks.full_intelligence_run()
    assert _stored(*rows) == before


@pytest.mark.django_db
def test_the_shell_command_changes_no_address_or_phone_field(backup_file):
    rows = _typed()
    before = _stored(*rows)
    call_command('ai_intelligence', task='cleanup', apply=True, backup=backup_file)
    assert _stored(*rows) == before
