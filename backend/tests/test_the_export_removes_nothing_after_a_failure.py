"""Old exports go only after tonight's was written and checked (L9c-117, L7b-006)."""
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from django.core.management import CommandError, call_command

from apps.core.management.commands import export_data

pytestmark = pytest.mark.django_db(databases='__all__')      # the export reads the side databases too


@pytest.fixture
def old(tmp_path, settings):
    settings.DATA_DIR = tmp_path
    day = tmp_path / 'exports' / (datetime.now(timezone.utc) - timedelta(days=20)).strftime('%Y-%m-%d')
    day.mkdir(parents=True)
    (day / 'order.json').write_text('[]')
    return day


def _runs(monkeypatch, *, dump=0, listing='1; 0 0 TABLE DATA public orders owner\n', listed=0, body=b'PGDMP'):
    def run(cmd, **kwargs):
        if cmd[0] == 'pg_dump':
            with open(cmd[cmd.index('-f') + 1], 'wb') as f:
                f.write(body)
            return subprocess.CompletedProcess(cmd, dump, '', 'password authentication failed' if dump else '')
        return subprocess.CompletedProcess(cmd, listed, listing, 'not a valid archive' if listed else '')
    monkeypatch.setattr(export_data.subprocess, 'run', run)


def test_a_good_export_removes_the_old_ones(old, monkeypatch):
    _runs(monkeypatch)
    call_command('export_data', '--prune')
    assert not old.exists() and len(list(old.parent.iterdir())) == 1


@pytest.mark.parametrize('bad, said', [({'dump': 1}, 'password authentication failed'),
                                       ({'listed': 1}, 'cannot be read back'),
                                       ({'body': b'', 'listing': ''}, 'cannot be read back')])
def test_a_failed_dump_removes_nothing_and_fails(old, monkeypatch, bad, said):
    _runs(monkeypatch, **bad)
    with pytest.raises(CommandError, match=said):
        call_command('export_data', '--prune')
    assert (old / 'order.json').exists()


def test_no_pg_dump_on_the_machine_removes_nothing(old, monkeypatch):
    def run(cmd, **kwargs):
        raise FileNotFoundError(2, 'No such file', cmd[0])
    monkeypatch.setattr(export_data.subprocess, 'run', run)
    with pytest.raises(CommandError, match='not installed'):
        call_command('export_data', '--prune')
    assert old.exists()


def test_one_model_that_fails_removes_nothing(old, monkeypatch):
    _runs(monkeypatch)
    real = export_data.serializers.serialize

    def serialize(kind, rows, **kwargs):
        if rows.model.__name__ == 'Order':
            raise ValueError('a row that cannot be read')
        return real(kind, rows, **kwargs)
    monkeypatch.setattr(export_data.serializers, 'serialize', serialize)
    with pytest.raises(CommandError, match='transactions.Order: a row that cannot be read'):
        call_command('export_data', '--prune')
    assert old.exists()


def test_prune_does_not_go_with_another_folder(old, tmp_path):
    with pytest.raises(CommandError, match='one of them'):
        call_command('export_data', '--prune', '--dir', str(tmp_path / 'elsewhere'))
    assert old.exists()


def test_the_real_dump_of_this_database_reads_back(old, capsys):
    call_command('export_data')
    assert '.dump (' in capsys.readouterr().out
