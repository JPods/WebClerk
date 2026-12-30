"""Where a person makes serial numbers: on the line of a receipt, and chooses them on the line of an invoice
(``<line>~serials``), as the roles a new company is shipped.

The purchase's Workflow once offered "Create Serial" and the invoice's "Assign Serial"; neither was ever built
(browser pass 2026-12-30, defect 5) and both are gone. This is the path that exists, walked through /wcapi/ by the
roles that receive and sell, since the tests of the commands themselves sign in as an admin.
"""
import pytest

from tests.command_roles import login, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def world():
    from apps.orgs.models import Customer, Vendor
    from apps.products.models import Item, Warehouse
    here = Warehouse.objects.create(code='WH1', name='Main')
    item = Item.objects.create(name='Pump', ida='PMP-1', security_level=1)
    item.is_serialized = True
    item.save()
    return (Customer.objects.create(company='Serial Customer', security_level=1),
            Vendor.objects.create(company='Pump Supply', security_level=1), item, here)


def _document(client, model, body, line):
    made = client.post(f'/wcapi/{model}/', {}, format='json')
    assert made.status_code in (200, 201), made.content
    made = made.json()['data']
    saved = client.put(f"/wcapi/{model}/{made['id']}/", {**body, 'version': made['record']['version'], 'lines': [line]}, format='json')
    assert saved.status_code == 200, saved.content
    return made['id']


def _line(model, doc_id):
    from django.apps import apps
    return apps.get_model('transactions', f'{model.title()}Line').objects.get(**{f'{model}_id': doc_id})


@pytest.mark.parametrize('receiver, seller', [('warehouse', 'sales'), ('accounting', 'accounting'), ('admin', 'support')])
def test_units_are_made_on_a_receipt_line_and_chosen_on_an_invoice_line(shipped_access, world, receiver, seller):  # noqa: F811
    from apps.products.models.serial import Serial
    customer, vendor, item, here = world
    client = login(receiver)[1]
    receipt_id = _document(client, 'receipt', {'vendor_id': vendor.pk},
                           {'item': {'item_id': item.pk}, 'quantity': {'active': 0}, 'warehouse': here.pk})
    line = _line('receipt', receipt_id)
    made = client.post(f'/wcapi/receipt_line/{line.pk}/serials/', {'serial_idas': ['R-1', 'R-2']}, format='json')
    assert made.status_code == 200, made.content
    line.refresh_from_db()
    assert line.quantity['active'] == 2
    units = {s.serial_ida: s for s in Serial.objects.filter(item_id=item.pk)}
    assert {ida: unit.status for ida, unit in units.items()} == {'R-1': 'received', 'R-2': 'received'}

    client = login(seller)[1]
    invoice_id = _document(client, 'invoice', {'customer_id': customer.pk}, {'item': {'item_id': item.pk}, 'quantity': {'active': 0}})
    sold = _line('invoice', invoice_id)
    chosen = client.post(f'/wcapi/invoice_line/{sold.pk}/serials/', {'serial_ids': [units['R-1'].pk]}, format='json')
    assert chosen.status_code == 200, chosen.content
    sold.refresh_from_db(); units['R-1'].refresh_from_db()
    assert sold.quantity['active'] == 1 and units['R-1'].status == 'issued'
