"""A receipt can be ended once the invoice that shipped one of its units has ended (browser walk 2026-12-30, defect 24).

Bill, 2026-12-29: "Unjournalized transations can be canceled, returning acted on items back to their original inventory
and other transaction states." Q860: a voided invoice's units are available again; a canceled receipt's are gone. The
unit that came back read available, where one that never left reads received, and the receipt took only received:
"Not canceled ... serial number R-1 (available) moved on after this receipt received it". The sale did not happen, so
the unit is as the receipt left it. A unit that really was sold and came back another way still stays with its receipt."""
import pytest

from apps.products.models.serial import Serial
from tests.test_a_document_that_ends_gives_back_its_serial_numbers import _end, _on_hand, _received, _shipped
from tests.test_line_serials import _client, world  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('chart_of_accounts')]


@pytest.mark.parametrize('how', ['canceled', 'delete'])
def test_the_receipt_ends_and_both_units_are_gone(world, how):  # noqa: F811
    customer, vendor, item, _units = world
    client = _client()
    receipt, _line = _received(client, vendor, item)
    unit = Serial.objects.get(serial_ida='R-1')
    invoice, _ = _shipped(client, customer, item, [unit])
    assert _end(client, invoice, 'void').status_code == 200
    unit.refresh_from_db()
    assert unit.status == 'available'
    r = _end(client, receipt, how)
    assert r.status_code == 200, r.content
    assert not Serial.objects.filter(serial_ida__in=['R-1', 'R-2']).exists()
    assert _on_hand(item) == 0


def test_sold_twice_and_given_up_twice_it_still_goes(world):  # noqa: F811
    customer, vendor, item, _units = world
    client = _client()
    receipt, _line = _received(client, vendor, item)
    unit = Serial.objects.get(serial_ida='R-1')
    for _ in range(2):
        invoice, _ = _shipped(client, customer, item, [unit])
        assert _end(client, invoice, 'canceled').status_code == 200
    assert _end(client, receipt, 'canceled').status_code == 200
    assert not Serial.objects.filter(serial_ida='R-1').exists()


def test_a_unit_that_was_returned_and_inspected_stays_with_its_receipt(world):  # noqa: F811
    """It reads available too, and it was really sold: the receipt is refused, naming it, with the way out."""
    customer, vendor, item, _units = world
    client = _client()
    receipt, line = _received(client, vendor, item)
    unit = Serial.objects.get(serial_ida='R-1')
    _shipped(client, customer, item, [unit])
    unit.refresh_from_db()
    unit.return_from_customer()
    unit.make_available()                                  # inspected: back on the shelf
    r = _end(client, receipt, 'canceled')
    assert r.status_code == 409, r.content
    said = str(r.content)
    assert 'R-1 (available)' in said and 'Keep this receipt' in said and 'inventory adjustment' in said
    assert Serial.objects.filter(serial_ida__in=['R-1', 'R-2']).count() == 2
