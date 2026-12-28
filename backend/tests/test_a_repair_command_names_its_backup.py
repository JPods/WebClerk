"""A repair command reads only on a bare run, and writes only with --apply and a backup named (Q569, F2).
The check is one: apps/core/services/named_backup.py."""
import os
import time

import pytest
from django.core.management import CommandError, call_command, get_commands
from django.test.utils import CaptureQueriesContext

from apps.core.services import named_backup

pytestmark = pytest.mark.django_db

HOUR = 3600


def test_the_backup_must_be_a_dump_made_in_the_last_day(tmp_path, backup_file):
    assert named_backup.why_not(backup_file) == ''
    plain = tmp_path / 'plain.sql'
    plain.write_text('--\n-- PostgreSQL database dump\n--\n')
    assert named_backup.why_not(str(plain)) == ''
    assert 'needs --backup' in named_backup.why_not(None)
    assert 'no backup file' in named_backup.why_not(str(tmp_path / 'absent.dump'))
    assert 'no backup file' in named_backup.why_not(str(tmp_path))
    other = tmp_path / 'notes.txt'
    other.write_text('x')
    assert 'not a pg_dump' in named_backup.why_not(str(other))
    old = time.time() - 25 * HOUR
    os.utime(backup_file, (old, old))
    assert 'more than 24 hours old' in named_backup.why_not(backup_file)


def test_the_command_to_copy_dumps_this_database_and_shows_no_password(settings):
    from django.db import connection
    line = named_backup.backup_command()
    assert 'umask 077' in line and 'pg_dump -Fc' in line and connection.settings_dict['NAME'] in line
    assert str(settings.DATA_DIR) in line and 'PASSWORD' not in line.upper()


#: Commands that write business records and stay: each reads on a bare run and is refused without a backup.
REPAIRS = (
    'ai_intelligence',
    'backfill_totals',
    'conform_envelopes',
    'conform_org_financial',
    'conform_roster',
    'lines_take_document_level',
    'merge_campaigns',
    'move_keys_to_connections',
    'recompute_item_margin',
    'release_journalized_invoices',
    'release_received_receipts',
    'remove_guest_logins',
    'restate_gl_by_layer',
    'settle_document_statuses',
    'stamp_document_customers',
    'stamp_gl_rows',
    'sweep_defaults',
    'sync_customer_contact_company',
)


@pytest.mark.parametrize('command', REPAIRS)
def test_apply_without_a_backup_is_refused_before_anything_is_read(command, capsys):
    from django.db import connection
    with CaptureQueriesContext(connection) as asked, pytest.raises(CommandError, match='Nothing was changed.*--backup'):
        call_command(command, '--apply')
    assert [q['sql'] for q in asked if 'SAVEPOINT' not in q['sql']] == []
    assert 'pg_dump -Fc' in capsys.readouterr().out          # the command to copy came first


#: Repairs of a moment that is past, or that guessed. Nothing asked for them, and each wrote on live data.
RETIRED = (
    'fix_overpaid_invoices',        # L2b-002: put money on instead of taking it off
    'convert_price_tiers',          # L4a-052: every item's prices from its base price
    'fill_dt_fields',               # L9c-047: 'not yet' became 'now' on every date
    'sync_terms',                   # L9c-049: a second list of terms; seed_terms is the one
    'align_action_contacts',        # L9c-051: a person guessed from part of a name
    'populate_project_contacts',    # L9c-102: every contact on every project
    'set_all_ida_from_pk', 'populate_item_ida', 'fix_totals_nulls', 'fix_line_nulls', 'fix_null_mixin_values',
    'spread_discount_lines', 'migrate_financial_structure', 'migrate_image_keys',
    'populate_org_contacts', 'conform_aspects', 'set_security_level',
)


@pytest.mark.parametrize('command', RETIRED)
def test_a_retired_repair_is_gone(command):
    assert command not in get_commands()


def _item(**more):
    from apps.products.models import Item
    item = Item.objects.create(sku='REPAIR-1', name='Repair', price={'base': 10.0}, cost={'standard': 6.0},
                               security_level=1, **more)
    Item.objects.filter(pk=item.pk).update(margin_pct=None)
    return item


def test_the_margin_repair_reports_then_writes(backup_file, capsys):
    from apps.products.models import Item
    item = _item()
    call_command('recompute_item_margin')
    assert '1 of 1 item(s)' in capsys.readouterr().out
    assert Item.objects.get(pk=item.pk).margin_pct is None
    call_command('recompute_item_margin', '--apply', '--backup', backup_file)
    assert Item.objects.get(pk=item.pk).margin_pct == 40


def test_the_totals_repair_reports_then_writes(backup_file, capsys):
    from apps.transactions.models import Order, OrderLine
    order = Order.objects.create(status='open', security_level=1)
    OrderLine.objects.create(order=order, quantity={'staged': 2, 'active': 2}, price={'unit': 5.0})
    Order.objects.filter(pk=order.pk).update(totals={})
    call_command('backfill_totals', '--model', 'order')
    assert f'Order #{order.pk}: total None → 10' in capsys.readouterr().out
    assert Order.objects.get(pk=order.pk).totals == {}
    call_command('backfill_totals', '--model', 'order', '--apply', '--backup', backup_file)
    assert Order.objects.get(pk=order.pk).totals['total'] == 10


def test_one_document_that_cannot_be_totaled_does_not_stop_the_rest(backup_file, capsys):
    from apps.transactions.models import Order, OrderLine
    bad, good = (Order.objects.create(status='open', security_level=1) for _ in range(2))
    OrderLine.objects.create(order=good, quantity={'staged': 2, 'active': 2}, price={'unit': 5.0})
    Order.objects.filter(pk=bad.pk).update(totals={}, allocations={'discount_percent': 5})     # and no line to carry it
    Order.objects.filter(pk=good.pk).update(totals={})
    with pytest.raises(CommandError, match=f'Order #{bad.pk}'):
        call_command('backfill_totals', '--model', 'order', '--apply', '--backup', backup_file)
    assert f'Order #{bad.pk}: not recalculated' in capsys.readouterr().out
    assert Order.objects.get(pk=good.pk).totals['total'] == 10 and Order.objects.get(pk=bad.pk).totals == {}


def test_ai_intelligence_writes_nothing_on_a_bare_run(backup_file, monkeypatch, capsys):
    """L9c-101: it called itself a dry run and wrote health_rating, and proposals to the cleanup console."""
    from django.apps import apps
    from django.db import connection
    from apps.ai_assistant.models.alice import AliceObservation
    from apps.communications.models.phone import Phone
    from apps.core.models import Contact, Log
    person = Contact.objects.create(email='rated@example.com', name_first='Rated')
    Contact.objects.filter(pk=person.pk).update(health_rating=77)
    Phone.objects.create(number='(217) 555-0100', country_code='')
    kept = lambda: (Contact.objects.get(pk=person.pk).health_rating, AliceObservation.objects.count(), Log.objects.count())
    before = kept()
    # A model another test file declares has no table; the command reads every model that is registered.
    tables, every = set(connection.introspection.table_names()), apps.get_models
    monkeypatch.setattr(apps, 'get_models', lambda *a, **k: [m for m in every(*a, **k) if m._meta.db_table in tables])
    call_command('ai_intelligence')
    out = capsys.readouterr().out
    assert kept() == before
    assert 'Would update' in out and 'Nothing was written' in out
    call_command('ai_intelligence', '--task', 'health', '--apply', '--backup', backup_file)
    assert Contact.objects.get(pk=person.pk).health_rating != 77
