"""A serial unit that comes back from a voided invoice names nobody and keeps its own cost (browser walk 2026-12-30,
defect 23). The unit's links to the customer were cleared and its site still said the customer; its cost, 4.00 as
received, read 0 after the sale (issue_on_invoice wrote a default of 0 over it)."""
import pytest

from apps.products.models.serial import Serial
from tests.test_a_document_that_ends_gives_back_its_serial_numbers import _end, _received, _shipped
from tests.test_line_serials import _client, world  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('chart_of_accounts')]


def _costed(vendor, item):
    client = _client()
    _receipt, line = _received(client, vendor, item)
    unit = Serial.objects.get(serial_ida='R-1')
    # The walk's figure: the unit as received at 4.00.
    unit.config = {**unit.config, 'cost': 4.0}
    unit.save(update_fields=['config'])
    return client, unit


def test_a_sale_leaves_the_units_own_cost(world):  # noqa: F811
    customer, vendor, item, _units = world
    client, unit = _costed(vendor, item)
    _shipped(client, customer, item, [unit])
    unit.refresh_from_db()
    assert unit.status == 'issued' and unit.site.get('customer_id') == customer.pk
    assert unit.config['cost'] == 4.0


@pytest.mark.parametrize('how', ['void', 'canceled', 'delete'])
def test_back_from_an_ended_invoice_it_names_no_customer_and_costs_what_it_did(world, how):  # noqa: F811
    customer, vendor, item, _units = world
    client, unit = _costed(vendor, item)
    invoice, _line = _shipped(client, customer, item, [unit])
    assert _end(client, invoice, how).status_code == 200
    unit.refresh_from_db()
    assert unit.status == 'available'
    assert 'customer_id' not in (unit.site or {})                 # the site and the links agree: nobody has it
    assert unit.sale_link_id('customer') is None
    assert unit.config['cost'] == 4.0


def test_taken_off_its_invoice_line_it_names_no_customer(world):  # noqa: F811
    customer, vendor, item, _units = world
    client, unit = _costed(vendor, item)
    _invoice, line = _shipped(client, customer, item, [unit])
    assert client.post(f'/wcapi/invoice_line/{line.pk}/serials/', {'serial_ids': []}, format='json').status_code == 200
    unit.refresh_from_db()
    assert unit.status == 'available' and 'customer_id' not in (unit.site or {}) and unit.config['cost'] == 4.0


def test_where_the_unit_is_installed_stays(world):  # noqa: F811
    """A sale changes who holds the unit, not where it is (Bill, 2026-12-11); coming back takes only the holder off."""
    customer, vendor, item, _units = world
    client, unit = _costed(vendor, item)
    unit.site = {**(unit.site or {}), 'geo': {'lat': 1, 'lng': 2}}
    unit.save(update_fields=['site'])
    invoice, _line = _shipped(client, customer, item, [unit])
    assert _end(client, invoice, 'void').status_code == 200
    unit.refresh_from_db()
    assert unit.site.get('geo') == {'lat': 1, 'lng': 2} and 'customer_id' not in unit.site
