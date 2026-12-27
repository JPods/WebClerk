"""An installation verifies the files it was given before it writes a row (Q688)."""
import json
import re
import shutil
from datetime import datetime

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.models import Setting
from apps.core.services import installation_init
from apps.core.services.package_manifest import PackageRefused, manifest_path, read, rows, stamp
from tests.shipped_reports import BACKEND

PACKAGES = {'init-bundle.json': 'new', 'demo-bundle.json': 'demo-baseline'}
ROW = {'uuid': '5d3c0c3e-0f7a-4c55-9a4e-1f0a2b3c4d5e', 'ida': 'pkg-1', 'name': 'One', 'scope': 'system', 'purpose': 'wc:zz_pkg',
       'parent_model': '', 'config': {}}


@pytest.fixture
def package(tmp_path):
    path = tmp_path / 'set.json'
    path.write_text(json.dumps({'settings': [ROW]}))
    stamp(path)
    return path


@pytest.mark.parametrize('name, package', PACKAGES.items())
def test_what_is_shipped_is_what_its_manifest_says(name, package):
    """Red after a change to a package file: run ``manage.py stamp_packages`` and commit the two together."""
    bundle, said = read(BACKEND / name), json.loads(manifest_path(BACKEND / name).read_text())
    assert (said['package'], said['version'] >= 1) == (package, True)
    assert re.fullmatch('[0-9a-f]{40}', said['commit']) and datetime.strptime(said['dt_packed'], '%Y-%m-%dT%H:%M:%SZ')
    assert said['counts'] == {label: len(held) for label, held in sorted(rows(bundle).items())}
    assert sum(said['settings'].values()) == said['counts']['core.Setting'] == len(said['definitions']['core.Setting'])
    assert ('SAMPLE DATA' in said['what']) == (package != 'new')


def _load(command, path):
    call_command(command, input=str(path), **({'settings_only': True} if command == 'load_demo_data' else {}))


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
@pytest.mark.parametrize('command', ['unpack_init_bundle', 'load_demo_data'])
def test_a_whole_package_loads_and_a_changed_or_unnamed_one_does_not(package, command):
    whole = package.read_text()
    for spoil, says in ((lambda: package.write_text(whole.replace('One', 'Two')), 'set.json is not the file its manifest'),
                        (lambda: package.write_text(whole[:-5]), 'set.json is not the file its manifest'),
                        (lambda: manifest_path(package).unlink(), r'set.json has no manifest \(set.manifest.json\)'),
                        (lambda: manifest_path(package).write_text('{}'), 'does not say what set.json should be')):
        said = manifest_path(package).read_text()
        spoil()
        with pytest.raises(CommandError, match=says):
            _load(command, package)
        assert not Setting.objects.filter(purpose='wc:zz_pkg').exists()
        package.write_text(whole)
        manifest_path(package).write_text(said)
    _load(command, package)
    assert Setting.objects.get(purpose='wc:zz_pkg').name == 'One'


def test_a_running_installation_takes_no_spoiled_copy_from_disk(package):
    assert installation_init.load_from_disk(package)[0]['settings'] == [ROW]
    package.write_text('{"settings": []}')
    bundle, error = installation_init.load_from_disk(package)
    assert bundle is None and 'not the file its manifest describes' in error


def test_the_version_goes_up_with_each_change_and_only_then(package, tmp_path):
    first = json.loads(manifest_path(package).read_text())
    assert first['version'] == 1 and stamp(package) == first
    package.write_text(json.dumps({'settings': [ROW, {**ROW, 'ida': 'pkg-2'}]}))
    call_command('stamp_packages', str(package))
    second = json.loads(manifest_path(package).read_text())
    assert (second['version'], second['counts']) == (2, {'core.Setting': 2})
    assert read(package)['settings'][1]['ida'] == 'pkg-2'
    shutil.copy(package, tmp_path / 'other.json')
    with pytest.raises(PackageRefused, match='other.json has no manifest'):
        read(tmp_path / 'other.json')


def test_a_malformed_package_is_not_stamped(tmp_path):
    path = tmp_path / 'set.json'
    for data in (['x'], {'core.Contact': {}}):
        path.write_text(json.dumps({'data': data}))
        with pytest.raises(PackageRefused, match='not lists of records'):
            stamp(path)
    assert not manifest_path(path).exists()
