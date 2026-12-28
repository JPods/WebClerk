"""A repair command reads only on a bare run, and writes only with --apply and a backup named (Q569, F2).
The check is one: apps/core/services/named_backup.py."""
import os
import time

import pytest
from django.core.management import CommandError, call_command, get_commands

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


#: Repairs of a moment that is past, or that guessed. Nothing asked for them, and each wrote on live data.
RETIRED = (
    'fix_overpaid_invoices',        # L2b-002: put money on instead of taking it off
    'convert_price_tiers',          # L4a-052: every item's prices from its base price
    'fill_dt_fields',               # L9c-047: 'not yet' became 'now' on every date
    'sync_terms',                   # L9c-049: a second list of terms; seed_terms is the one
    'align_action_contacts',        # L9c-051: a person guessed from part of a name
    'populate_project_contacts',    # L9c-102: every contact on every project
)


@pytest.mark.parametrize('command', RETIRED)
def test_a_retired_repair_is_gone(command):
    assert command not in get_commands()
