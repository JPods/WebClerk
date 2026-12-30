"""A record a person may make is a record that person can then open (browser pass m21, defect 2), an item apart.

Accounting journalized an invoice and posted a manual entry and the GL Journal listed none of the rows, so Reverse entry
answered "Record not found". The rows were there: the server wrote them at security_level 0, which only an admin is
shown. Every step here is taken through the /wcapi/ door, signed in, with the access a new company is shipped.

An item is the exception, by the owner's ruling (Bill, 2026-12-30, Q889): it is "set to 0 when it is unpublished. Should
be viewable by production and admin". Whoever else adds one is told it was added and waits to be published, and opening
it says so, with who publishes it, where it said "Record not found".
"""
import pytest

from apps.accounts.models import GlAccount, GlJournal
from tests.command_roles import login, rep_of, result, run, shipped_access  # noqa: F401
from tests.test_journalize_roles import released  # noqa: F401

pytestmark = pytest.mark.django_db


def _rows(client, query):
    answer = client.get(f'/wcapi/gl_journal/?{query}&limit=50')
    assert answer.status_code == 200, answer.content
    return answer.json()['data']['results']


def _add(client) -> dict:
    made = client.post('/wcapi/item/', {}, format='json')                  # + Add on /item
    assert made.status_code in (200, 201), made.content
    return made.json()['data']


def _add_item(client) -> int:
    return _add(client)['id']


WAITING = 'was added and is waiting to be published'
NOT_YET = 'is not published yet, so your role is not shown it. Production or an admin publishes it'


@pytest.mark.parametrize('role', ['production', 'admin'])
def test_production_and_admin_add_an_item_open_it_and_publish_it(shipped_access, role):  # noqa: F811
    from apps.products.models import Item
    client = login(role)[1]
    made = _add(client)
    item_id = made['id']
    assert 'not_published' not in made and Item.objects.get(pk=item_id).security_level == 0

    opened = client.get(f'/wcapi/item/{item_id}/')                         # the page it then opens
    assert opened.status_code == 200, opened.content
    record = opened.json()['data']['record']
    assert run(client, 'item', item_id, 'hold').status_code == 200         # which takes its edit hold
    saved = client.put(f'/wcapi/item/{item_id}/', {'id': item_id, 'version': record['version'], 'name': 'zz found stock'},
                       format='json')
    assert saved.status_code == 200, saved.content
    assert client.get(f'/wcapi/item/{item_id}/').json()['data']['record']['name'] == 'zz found stock'

    # Publishing is the save that raises the level; then every employee opens it.
    other = login('accounting')[1]
    assert other.get(f'/wcapi/item/{item_id}/').json()['data']['record'] is None
    published = client.put(f'/wcapi/item/{item_id}/', {'id': item_id, 'security_level': 1}, format='json')
    assert published.status_code == 200, published.content
    assert Item.objects.get(pk=item_id).security_level == 1
    assert other.get(f'/wcapi/item/{item_id}/').json()['data']['record']['name'] == 'zz found stock'


@pytest.mark.parametrize('role', ['accounting', 'sales', 'warehouse', 'support'])
def test_another_employee_adds_an_item_and_is_told_it_waits_to_be_published(shipped_access, role):  # noqa: F811
    """Not a broken page: the answer to the add says the item was added and who publishes it, and hands back no more of
    it than a read would; opening, holding, saving and deleting it say why, where they said "Record not found"."""
    from apps.products.models import Item
    client = login(role)[1]
    made = _add(client)
    item = Item.objects.get(pk=made['id'])
    assert item.security_level == 0
    assert WAITING in made['not_published'] and item.ida in made['not_published']
    assert 'Production or an admin fills it in and publishes it' in made['not_published']
    assert made['not_published'] in made['messages']
    assert set(made['record']) <= {'id', 'ida'}

    opened = client.get(f'/wcapi/item/{item.pk}/')
    assert opened.status_code == 200 and opened.json()['data']['record'] is None
    assert NOT_YET in opened.json()['data']['not_published']
    assert client.get(f'/wcapi/item/?ida={item.ida}').json()['data']['results'] == []
    for refused in (run(client, 'item', item.pk, 'hold'),
                    client.put(f'/wcapi/item/{item.pk}/', {'id': item.pk, 'name': 'zz'}, format='json')):
        assert refused.status_code == 403, refused.content
        assert refused.json()['error']['code'] == 'not_published' and NOT_YET in refused.json()['message']
    assert Item.objects.get(pk=item.pk).name != 'zz'
    # Production finds it and opens it.
    assert login('production')[1].get(f'/wcapi/item/{item.pk}/').json()['data']['record']['id'] == item.pk


def test_nobody_outside_the_company_is_told_an_unpublished_item_is_there(shipped_access):  # noqa: F811
    from rest_framework.test import APIClient
    from apps.orgs.models import OrgBase
    item_id = _add_item(login('production')[1])
    buyer = OrgBase.objects.create(company='ZZ Buyer', org_type='customer', is_active=True, security_level=1)
    for outside in (login('customer', customer=buyer)[1], rep_of(buyer)[1], APIClient()):
        one = outside.get(f'/wcapi/item/{item_id}/')
        assert one.status_code != 200 or one.json()['data']['record'] is None, one.content
        assert b'published' not in one.content
        listed = outside.get(f'/wcapi/item/?id={item_id}')
        assert listed.status_code != 200 or listed.json()['data']['results'] == [], listed.content
        changed = outside.put(f'/wcapi/item/{item_id}/', {'id': item_id, 'name': 'zz'}, format='json')
        assert changed.status_code in (401, 403, 404) and b'published' not in changed.content, changed.content
    # A record that is not there is still "Record not found" to an employee.
    gone = login('accounting')[1].put('/wcapi/item/999999999/', {'id': 999999999, 'name': 'zz'}, format='json')
    assert gone.status_code == 404 and gone.json()['error']['code'] == 'not_found'


def test_the_one_switch_lets_the_person_who_made_an_item_open_it(shipped_access, monkeypatch):  # noqa: F811
    """Whether its maker opens an unpublished item is with the owner; it is one switch (access.MAKER_READS_UNPUBLISHED),
    off as shipped. On, the maker opens, holds and saves it, and nobody else of their role does."""
    from apps.core.services import access
    monkeypatch.setattr(access, 'MAKER_READS_UNPUBLISHED', True)
    client = login('accounting')[1]
    made = _add(client)
    assert 'not_published' not in made
    assert client.get(f"/wcapi/item/{made['id']}/").json()['data']['record']['id'] == made['id']
    assert run(client, 'item', made['id'], 'hold').status_code == 200
    saved = client.put(f"/wcapi/item/{made['id']}/", {'id': made['id'], 'name': 'zz mine'}, format='json')
    assert saved.status_code == 200, saved.content
    assert NOT_YET in login('accounting')[1].get(f"/wcapi/item/{made['id']}/").json()['data']['not_published']


def test_accounting_journalizes_an_invoice_then_opens_its_gl_rows(released):  # noqa: F811
    _buyer, invoice = released
    client = login('accounting')[1]
    posted = result(run(client, 'invoice', invoice.pk, 'journalize'))

    rows = _rows(client, f'source_model=invoice&source_id={invoice.pk}')
    assert len(rows) == posted['created'] == 2
    assert client.get(f"/wcapi/gl_journal/{rows[0]['id']}/").status_code == 200


@pytest.mark.parametrize('role', ['sales', 'warehouse', 'production', 'support'])
def test_every_employee_reads_the_gl_rows(released, role):  # noqa: F811
    _buyer, invoice = released
    result(run(login('accounting')[1], 'invoice', invoice.pk, 'journalize'))
    assert len(_rows(login(role)[1], f'source_model=invoice&source_id={invoice.pk}')) == 2


def test_accounting_reverses_the_manual_entry_it_posted(shipped_access, chart_of_accounts):  # noqa: F811
    client = login('accounting')[1]
    account = GlAccount.objects.order_by('pk').first()
    made = result(run(client, 'gl_account', account.pk, 'journal_entry', {
        'memo': 'zz m24 accrual',
        'lines': [{'account': '1000-cash', 'debit': 5}, {'account': '6900-bank_fees', 'credit': 5}]}))

    rows = _rows(client, f"ida={made['entry']}")
    assert len(rows) == 2                                  # the GL Journal lists what accounting posted

    reversed_ = run(client, 'gl_journal', rows[0]['id'], 'reverse_entry', {'reason': 'zz entered twice'})
    assert reversed_.status_code == 200, reversed_.content
    assert GlJournal.objects.filter(source_model='manual_reversal').count() == 2
    assert len(_rows(client, 'source_model=manual_reversal')) == 2


def test_what_the_server_writes_for_the_books_and_for_stock_starts_where_employees_read_it():
    """The rule is the model's (common.models.ServerWritten), so every writer of these rows follows it."""
    from django.apps import apps
    from common.levels import NEW_RECORD_LEVEL
    from common.models import ServerWritten
    written = {m._meta.label for m in apps.get_models() if issubclass(m, ServerWritten)}
    assert written == {'accounts.GlJournal', 'accounts.JournalBatch', 'accounts.Erosion', 'products.InventoryLayer',
                       'products.InventoryMovement', 'products.SiteInventory'}
    assert all(apps.get_model(label)._meta.get_field('security_level').default == NEW_RECORD_LEVEL for label in written)


def test_rows_an_installed_database_holds_at_0_are_raised_once_and_no_other_row_is_touched(chart_of_accounts):
    import importlib
    from django.apps import apps
    from apps.products.models import Item
    from apps.products.models.inventory_layer import InventoryLayer
    from apps.products.models.warehouse import Warehouse
    books = importlib.import_module('apps.accounts.migrations.0029_rows_the_server_writes_are_read')
    stock = importlib.import_module('apps.products.migrations.0035_rows_the_server_writes_are_read')
    item, raised_by_hand = Item.objects.create(ida='ZZ-M24-OLD', security_level=0), Item.objects.create(ida='ZZ-M24-PUB', security_level=1)
    layer = InventoryLayer.objects.create(item=item, warehouse=Warehouse.objects.create(name='ZZ M24', code='ZZM24'), security_level=0)
    row, kept = (GlJournal.objects.create(ida='ZZ-M24', account='1000-cash', debit=1, security_level=level) for level in (0, 6))

    for _ in range(2):                                     # twice-safe
        books.forward(apps, None)
        stock.forward(apps, None)
        assert [GlJournal.objects.get(pk=r.pk).security_level for r in (row, kept)] == [1, 6]
        assert [Item.objects.get(pk=i.pk).security_level for i in (item, raised_by_hand)] == [0, 1]   # Q889: an item stays unpublished
        assert InventoryLayer.objects.get(pk=layer.pk).security_level == 1
