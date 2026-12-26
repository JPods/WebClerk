"""db_init downloads nothing: it loads the copy shipped with the code (Bill, Q688)."""
import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.management.commands import db_init
from apps.core.services import installation_init


@pytest.fixture
def ran(monkeypatch):
    ran = []

    def refuse(*args, **kwargs):
        raise AssertionError('db_init asked the network')
    monkeypatch.setattr(db_init.urllib.request, 'urlopen', refuse)
    monkeypatch.setattr(db_init, 'call_command', lambda name, **o: ran.append((name, o.get('force', False))))
    monkeypatch.setattr(db_init.Command, '_register_with_wchq', lambda self, url: (None, 'mute'))
    return ran


def test_it_seeds_then_loads_the_shipped_set(ran):
    out = io.StringIO()
    call_command('db_init', force=True, stdout=out)
    assert ran == [('seed_freshstart', True), ('unpack_init_bundle', False)]
    assert 'Not registered with WC_HQ: mute' in out.getvalue()


def test_a_dry_run_and_register_only_load_nothing(ran):
    call_command('db_init', dry_run=True, stdout=io.StringIO())
    call_command('db_init', register_only=True, stdout=io.StringIO())
    assert ran == []


def test_a_spoiled_package_or_a_failed_seed_stops_it(ran, monkeypatch):
    def fails(name, **options):
        ran.append(name)
        raise CommandError('a seed failed')
    monkeypatch.setattr(db_init, 'call_command', fails)
    with pytest.raises(CommandError, match='a seed failed'):
        call_command('db_init', stdout=io.StringIO())
    assert ran == ['seed_freshstart']
    monkeypatch.setattr(installation_init, 'load_from_disk', lambda *a, **k: (None, 'not the file'))
    with pytest.raises(CommandError, match='Nothing loaded. not the file'):
        call_command('db_init', stdout=io.StringIO())
    assert ran == ['seed_freshstart']


@pytest.mark.parametrize('gone', ['--offline', '--fetch-only', '--wchq-url=https://example.fake'])
def test_there_is_no_way_left_to_fetch(gone):
    with pytest.raises(CommandError, match='unrecognized arguments'):
        call_command('db_init', gone)


@pytest.mark.django_db
def test_a_refused_shipped_set_is_not_reported_as_loaded(monkeypatch, tmp_path):
    """The real unpack_init_bundle, with one Report refused: db_init said "Loaded" and went on."""
    import json
    from apps.core.services.package_manifest import stamp
    path = tmp_path / 'init-bundle.json'
    path.write_text(json.dumps({'reports': [{'uuid': '00000000-0000-4000-8000-0000000000dd', 'ida': 'bad', 'name': 'Bad',
                                             'security_level': 984}]}))
    stamp(path, commit='')
    out, registered = io.StringIO(), []
    monkeypatch.setattr(db_init, 'call_command', lambda name, **o: call_command(name, input=str(path), stdout=out)
                        if name == 'unpack_init_bundle' else None)
    monkeypatch.setattr(db_init.Command, '_register_with_wchq', lambda self, url: registered.append(url) or (None, ''))
    with pytest.raises(CommandError):
        call_command('db_init', stdout=out)
    assert 'Loaded:' not in out.getvalue() and registered == []
