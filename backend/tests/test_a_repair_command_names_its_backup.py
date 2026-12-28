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


def test_ai_intelligence_writes_nothing_on_a_bare_run(backup_file, monkeypatch, capsys):
    """L9c-101: it called itself a dry run and wrote health_rating, and proposals to the cleanup console."""
    from apps.ai_assistant.models.alice import AliceObservation
    from apps.communications.models.phone import Phone
    from apps.core.models import Contact, Log
    person = Contact.objects.create(email='rated@example.com', name_first='Rated')
    Contact.objects.filter(pk=person.pk).update(health_rating=77)
    Phone.objects.create(number='(217) 555-0100', country_code='')
    kept = lambda: (Contact.objects.get(pk=person.pk).health_rating, AliceObservation.objects.count(), Log.objects.count())
    before = kept()
    call_command('ai_intelligence')
    out = capsys.readouterr().out
    assert kept() == before
    assert 'Would update' in out and 'Nothing was written' in out
    call_command('ai_intelligence', '--task', 'health', '--apply', '--backup', backup_file)
    assert Contact.objects.get(pk=person.pk).health_rating != 77
