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
    plain.write_text('--\n-- PostgreSQL database dump\n--\n')            # and so reads any note that quotes one
    assert 'not a pg_dump' in named_backup.why_not(str(plain))
    stub = tmp_path / 'five.dump'
    stub.write_bytes(b'PGDMP')
    assert 'cannot be read' in named_backup.why_not(str(stub))
    assert 'needs --backup' in named_backup.why_not(None)
    assert 'no backup file' in named_backup.why_not(str(tmp_path / 'absent.dump'))
    assert 'no backup file' in named_backup.why_not(str(tmp_path))
    other = tmp_path / 'notes.txt'
    other.write_text('x')
    assert 'not a pg_dump' in named_backup.why_not(str(other))
    for hours, said in ((-25, 'more than 24 hours old'), (2, 'in the future')):
        when = time.time() + hours * HOUR
        os.utime(backup_file, (when, when))
        assert said in named_backup.why_not(backup_file)


def test_the_backup_is_whole_and_of_this_database(tmp_path, backup_file, monkeypatch):
    from pathlib import Path
    from django.db import connection
    whole = Path(backup_file).read_bytes()
    cut = tmp_path / 'cut.dump'
    cut.write_bytes(whole[:len(whole) * 9 // 10])                          # its list still reads
    assert 'is not whole' in named_backup.why_not(str(cut)) or 'cannot be read' in named_backup.why_not(str(cut))
    monkeypatch.setitem(connection.settings_dict, 'NAME', 'another_company')
    assert 'and this one is another_company' in named_backup.why_not(backup_file)
    monkeypatch.undo()
    monkeypatch.setattr(connection.introspection, 'table_names', lambda *a, **k: ['contacts', 'zz_not_in_it'])
    assert 'zz_not_in_it' in named_backup.why_not(backup_file)


def test_a_copy_of_an_old_dump_is_an_old_dump():
    listed = '; Archive created at 2020-01-02 03:04:05 UTC\n;     dbname: x\n'
    assert named_backup._made_at(listed) == 1577934245
    assert 'more than 24 hours old' in named_backup._date_is_wrong('x', named_backup._made_at(listed))
    assert 'does not say' in named_backup._date_is_wrong('x', named_backup._made_at('; nothing'))


def test_the_command_to_copy_dumps_this_database_and_shows_no_password(settings):
    from django.db import connection
    line = named_backup.backup_command()
    assert 'umask 077' in line and 'TZ=UTC pg_dump -Fc' in line and connection.settings_dict['NAME'] in line
    assert str(settings.DATA_DIR) in line and 'PASSWORD' not in line.upper()


#: Commands that write business records and stay: each reads on a bare run and is refused without a backup.
REPAIRS = (
    'ai_intelligence',
    'athena_pass',
    'audit_links',
    'backfill_totals',
    'catalog_document_copies',
    'center_demo_dates',
    'close_agent_confirmations',
    'collapse_listed_values',
    'conform_action_priority',
    'conform_envelopes',
    'conform_org_financial',
    'conform_roster',
    'ensure_model_defaults',
    'fill_action_links',
    'lines_take_document_level',
    'merge_campaigns',
    'move_keys_to_connections',
    'move_to_work',
    'post_missing_cost',
    'rebuild_commitment_buckets',
    'rebuild_payable_ledgers',
    'recompute_item_margin',
    'release_journalized_invoices',
    'release_received_receipts',
    'remove_guest_logins',
    'repair_company_snapshots',
    'reset_item_quantities',
    'restate_gl_by_layer',
    'seed_demo_documents',
    'seed_demo_layers',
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


#: Commands that change settings, layouts, access lists or Connections: each logs what it changed (Q796).
LOGGED = (
    'consolidate_layouts', 'expire_connections', 'fix_company_leaf_in_access', 'grow_access_leaves', 'mark_data_set',
    'migrate_named_layouts', 'narrow_portal_access', 'prune_access_leaves',
    'prune_definition_leaves', 'raise_installed_levels', 'restore_definition_access', 'rewrite_hook_points',
    'seed_layouts', 'seed_portal_access', 'seed_rep_access',
)


def test_every_command_with_apply_asks_for_a_backup_or_logs_what_it_changed():
    """One that is new here joins a list, and does what the list says."""
    from django.core.management import load_command_class
    found = {name for name, app in get_commands().items() if str(app).startswith('apps.')
             and '--apply' in load_command_class(app, name).create_parser('manage.py', name).format_help()}
    # alice_admin_update writes admin.py files, a developer's tool: no record of any kind, and git shows the change.
    # assess_finance_charges is not a repair: it makes the month's invoices, through the door, as the login --by names.
    assert found == {*REPAIRS, *LOGGED, 'alice_admin_update', 'assess_finance_charges'}


def test_a_command_that_changes_access_lists_logs_the_command_the_person_and_the_change(capsys):
    import getpass
    from apps.core.models import Log, Setting
    row = Setting.objects.filter(purpose='wc:model', parent_model='tag').first() or Setting.authorized_create(
        name='Tag', purpose='wc:model', parent_model='tag', role='all', is_active=True, security_level=1, config={})
    Setting.objects.filter(pk=row.pk).update(config={'access': {'sets': {'all': ['name', 'zz_gone']}, 'roles': {}}})
    logs = Log.objects.filter(action='command_applied')
    call_command('prune_access_leaves')
    assert not logs.exists()
    call_command('prune_access_leaves', '--apply')
    entry = logs.get(model_name='setting', record_id=row.pk)
    assert entry.purpose == 'audit' and entry.config['name'] == 'prune_access_leaves'
    assert entry.config['details'] == {'command': 'prune_access_leaves', 'shell_user': getpass.getuser()}
    assert entry.config['changes'] == {'config.access.sets.all': {'added': [], 'removed': ['zz_gone']}}
    call_command('prune_access_leaves', '--apply')
    assert logs.filter(record_id=row.pk).count() == 1                      # nothing changed, nothing logged


def test_what_a_command_changed_is_named_at_its_path_and_no_credential_is_repeated():
    from apps.core.services.command_log import changed_paths
    assert changed_paths({'a': {'b': 1, 'c': 2}}, {'a': {'b': 3, 'c': 2}, 'd': [1]}) == {
        'a.b': {'old': 1, 'new': 3}, 'd': {'old': None, 'new': [1]}}
    assert changed_paths({'x': {'api_key': 'one'}}, {'x': {'api_key': 'two'}}) == {'x.api_key': {'changed': True}}
    assert changed_paths({'x': 1}, {'x': 1}) == {}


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


def test_ai_intelligence_writes_nothing_on_a_bare_run(backup_file, monkeypatch, capsys, tmp_path):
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
    from apps.ai_assistant.services import watch_layouts
    files = [tmp_path / n for n in ('dismissed.json', 'history.json', 'report.md')]
    for name, file in zip(('DISMISSALS_FILE', 'HISTORY_FILE', 'REPORT_FILE'), files):
        monkeypatch.setattr(watch_layouts, name, file)
    for flags in (['--dismiss', 'contact:x:y'], ['--undismiss', 'contact:x:y'], ['--report-file']):
        with pytest.raises(CommandError, match='Nothing was written'):
            call_command('ai_intelligence', '--task', 'layout', *flags)
    call_command('ai_intelligence', '--task', 'layout', '--report')         # and this one says so and does so
    assert not any(f.exists() for f in files)
    call_command('ai_intelligence', '--task', 'layout', '--dismiss', 'contact:x:y', '--apply', '--backup', backup_file)
    assert files[0].exists()
    call_command('ai_intelligence', '--task', 'health', '--apply', '--backup', backup_file)
    assert Contact.objects.get(pk=person.pk).health_rating != 77
