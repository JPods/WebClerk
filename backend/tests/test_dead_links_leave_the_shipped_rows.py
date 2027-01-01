"""Links that led nowhere (Bill, 2027-01-01): two order Reports nothing runs are off the menu, and four help Documents
name the published readme. Each migration changes a row only as WebClerk shipped it, once, and can be taken back."""
import importlib

import pytest
from django.apps import apps

from apps.core.management.commands.seed_coaching import DOCUMENTS
from apps.core.models import Report
from apps.docs.models import Document
from tests.command_roles import login, shipped_access  # noqa: F401
from tests.shipped_reports import shipped

pytestmark = pytest.mark.django_db
menu = importlib.import_module('apps.core.migrations.0136_two_order_reports_leave_the_menu')
readmes = importlib.import_module('apps.docs.migrations.0016_help_documents_name_the_published_readmes')
SPLIT = '84b67576-3032-493b-8627-2f709802e002'


def _row(config=None, **own):
    ships = menu.SHIPPED[SPLIT]
    Report.objects.filter(uuid=SPLIT).delete()
    return Report.objects.create(**{'uuid': SPLIT, **menu.ALIKE, **{k: v for k, v in ships.items() if k != 'config'},
                                    'config': config or {'params': ships['config']['params']}, **own})


def _on_the_menu(client):
    answer = client.get('/wcapi/report/', {'target_model': 'order', 'is_active': True, 'limit': 200}).json()['data']
    return SPLIT in [r.get('uuid') for r in answer['results']]


@pytest.mark.parametrize('bundle', ['init-bundle.json', 'demo-bundle.json'])
def test_a_new_database_is_not_given_the_two(bundle):
    assert not {'RPT-ORDER-SPLIT-VENDOR', 'RPT-ORDER-COMMISSION-INVOICE'} & {r['ida'] for r in shipped(bundle)}


@pytest.mark.parametrize('kept', [(), ('confirm',), ('confirm_message', 'function_path')])
def test_an_installed_one_leaves_the_menu_once_and_comes_back(kept, shipped_access):
    ships = menu.SHIPPED[SPLIT]['config']
    row = _row({key: ships[key] for key in ('params', *kept)})
    client = login('sales')[1]
    assert _on_the_menu(client)
    menu.forward(apps, None)
    menu.forward(apps, None)
    row.refresh_from_db()
    assert row.is_active is False and not _on_the_menu(client)
    menu.backward(apps, None)
    row.refresh_from_db()
    assert row.is_active is True and 'off_menu_by' not in row.metadata


@pytest.mark.parametrize('own', [{'name': 'Our split'}, {'role_required': 'sales'}, {'sort_order': 1}, {'prefs': {'pinned': True}},
                                 {'config': {'params': {'order_id': '_record_id'}, 'action': 'ours'}}])
def test_one_the_company_changed_stays_on(own, capsys):
    row = _row(**own)
    menu.forward(apps, None)
    row.refresh_from_db()
    assert row.is_active is True and f'Report {row.pk}' in capsys.readouterr().out


def test_going_back_leaves_off_one_the_company_switched_off():
    row = _row(is_active=False)
    menu.forward(apps, None)
    menu.backward(apps, None)
    row.refresh_from_db()
    assert row.is_active is False


def _before(slug):
    """The body as shipped until now."""
    body, = [d['body'] for d in DOCUMENTS if d['slug'] == slug]
    found = [text for md5, old, new in readmes.SHIPPED[slug] if readmes._md5(text := body.replace(new, old)) == md5]
    assert found and found[0] != body, slug
    return found[0], body


@pytest.mark.parametrize('slug', sorted(readmes.SHIPPED))
def test_a_help_document_names_the_published_page_and_can_go_back(slug):
    before, now = _before(slug)
    Document.objects.filter(slug=slug).delete()
    doc = Document.objects.create(slug=slug, name=slug, body=before)
    readmes.forward(apps, None)
    readmes.forward(apps, None)
    doc.refresh_from_db()
    assert doc.body == now and 'https://www.webclerk.com/readmes/#' in now and '.md' not in now
    readmes.backward(apps, None)
    doc.refresh_from_db()
    assert doc.body == before


def test_a_help_document_the_company_edited_is_left(capsys):
    edited = _before('cash-application')[0] + 'Ask Ann before a write-off.\n'
    Document.objects.filter(slug='cash-application').delete()
    doc = Document.objects.create(slug='cash-application', name='Cash', body=edited)
    readmes.forward(apps, None)
    doc.refresh_from_db()
    assert doc.body == edited and f'Document {doc.pk}' in capsys.readouterr().out
