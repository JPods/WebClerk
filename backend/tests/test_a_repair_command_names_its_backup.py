"""A repair command reads only on a bare run, and writes only with --apply and a backup named (Q569, F2).
The check is one: apps/core/services/named_backup.py."""
import os
import time

import pytest
from django.core.management import CommandError, call_command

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
