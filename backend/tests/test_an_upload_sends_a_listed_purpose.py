"""Every purpose the upload panel offers and the code writes is on the document's list, in each shipped set, in the
seed, and on an installed list after migration 0124 (review of fix/s2-doors, must-fix 2: six of the panel's eight
were refused)."""
import json
import re
from importlib import import_module
from pathlib import Path

import pytest
from django.apps import apps
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.docs.models import Document

BACKEND = Path(__file__).resolve().parents[1]
PANEL = BACKEND.parent / 'frontend/src/components/common/FileUploadPanel.tsx'
migration = import_module('apps.core.migrations.0124_document_purposes_uploads_send')


def _offered():
    options = re.search(r'PURPOSE_OPTIONS = \[(.*?)\];', PANEL.read_text(), re.S).group(1)
    return re.findall(r'value: "([^"]+)"', options)


def _shipped(name):
    rows = json.loads((BACKEND / name).read_text())['settings']
    return next(r['config']['selectlists']['purpose'] for r in rows
                if r.get('purpose') == 'wc:model' and r.get('parent_model') == 'document')


def _missing(options):
    values = {o['value'] for o in options}
    return ({*_offered()} | {*migration.SENT}) - values


def test_the_panel_is_read():
    assert len(_offered()) >= 8 and 'drawing' in _offered()


@pytest.mark.parametrize('name', ['init-bundle.json', 'demo-bundle.json', 'settings-bundle.json', '../settings-bundle.json'])
def test_each_shipped_list_holds_them(name):
    options = _shipped(name)
    assert _missing(options) == set() and len({o['value'] for o in options}) == len(options)


def test_the_seed_holds_them():
    from apps.core.services.field_behaviors import SEED_PURPOSES
    assert _missing(SEED_PURPOSES['document']) == set()


def _list(options):
    from apps.core.models import Setting
    from apps.core.services.access import clear_cache
    row = Setting.objects.filter(purpose='wc:model', parent_model='document').first() or Setting.authorized_create(
        name='document', purpose='wc:model', parent_model='document', role='all', is_active=True, security_level=1, config={})
    row.config = {**(row.config or {}), 'selectlists': {'purpose': options}}
    row.save()
    clear_cache()
    return row


@pytest.mark.django_db
def test_an_installed_list_gains_them_and_keeps_its_own(capsys):
    mine = [{'value': 'warranty', 'label': 'Our warranty cards', 'color': 'blue'}, {'value': 'photo', 'label': 'Picture'}]
    row = _list(mine)
    migration.add(apps, None)
    row.refresh_from_db()
    now = row.config['selectlists']['purpose']
    assert now[:2] == mine and _missing(now) == set()
    migration.add(apps, None)
    assert f'1 list(s) read, {len(migration.SENT) - 1} value(s) added' in capsys.readouterr().out
    row.refresh_from_db()
    assert row.config['selectlists']['purpose'] == now


@pytest.mark.django_db
def test_each_purpose_the_panel_offers_uploads(client, django_user_model, tmp_path, settings):
    from tests.utils import sign_in
    settings.DATA_DIR = tmp_path
    _list(_shipped('init-bundle.json'))
    sign_in(client, django_user_model.objects.create_user(email='zz@wc.test', password='x', username='', role='admin'))
    refused = {}
    for purpose in _offered():
        answer = client.post('/wcapi/upload/', {'purpose': purpose, 'file': SimpleUploadedFile(
            f'{purpose}.txt', f'a file for {purpose}'.encode(), content_type='text/plain')})
        if answer.status_code not in (200, 201):
            refused[purpose] = answer.content.decode()[:200]
    assert refused == {}
    assert set(Document.objects.values_list('purpose', flat=True)) == set(_offered())
