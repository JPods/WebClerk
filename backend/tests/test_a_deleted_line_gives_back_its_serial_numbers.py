"""A line deleted from a document that is not journalized gives its serial numbers up, as its document does when it ends (Bill, Q860;
test_a_document_that_ends_gives_back_its_serial_numbers.py). Found while fixing that: the line's stock went back and its units stayed
issued to the customer, pointing at a line that was gone. The rule is line_serials: give_up, stuck, held_again."""
import pytest

from apps.products.models.serial import Serial
from apps.transactions.models import InvoiceLine, ReceiptLine
from tests.test_a_document_that_ends_gives_back_its_serial_numbers import _on_hand, _received, _shipped
from tests.test_line_serials import _client, world  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('chart_of_accounts')]


def _delete_line(client, document, line):
    """A line leaves in a save of its document: it has no delete of its own (405 line_through_document)."""
    document.refresh_from_db()
    kind = document._meta.model_name
    return client.put(f'/wcapi/{kind}/{document.pk}/', {'version': document.version, 'lines': [{'id': line.pk, '_delete': True}]},
                      format='json')


def test_a_deleted_invoice_line_puts_its_units_back_in_stock_with_no_warranty(world):  # noqa: F811
    customer, vendor, item, _units = world
    client = _client()
    _received(client, vendor, item)
    unit = Serial.objects.get(serial_ida='R-1')
    invoice, line = _shipped(client, customer, item, [unit])
    assert _on_hand(item) == 1
    r = _delete_line(client, invoice, line)
    assert r.status_code == 200, r.content
    unit.refresh_from_db()
    assert not InvoiceLine.objects.filter(pk=line.pk).exists() and _on_hand(item) == 2
    assert unit.status == 'available' and unit.config['sales_line_ref'] is None and unit.sale_link_id('customer') is None
    assert unit.sale_link_id('invoice') is None and unit.warranty['dt_start'] is None and unit.warranty['dt_end'] is None


def test_a_receipt_line_holding_received_goods_is_not_deleted_and_keeps_its_units(world):  # noqa: F811
    """The rule of every receipt line (Bill, 2026-09-28/30), unchanged: one with goods received is not deleted."""
    _customer, vendor, item, _units = world
    client = _client()
    receipt, line = _received(client, vendor, item)
    r = _delete_line(client, receipt, line)
    assert r.status_code == 400 and 'is received and cannot be deleted' in str(r.content), r.content
    assert Serial.objects.filter(refs__source__receipt_line_id=line.pk).count() == 2 and _on_hand(item) == 2


@pytest.mark.parametrize('status', ['received', 'issued'])
def test_a_receipt_line_at_no_quantity_gives_up_or_keeps_the_units_it_still_names(world, status):  # noqa: F811
    """A line whose quantity is 0 and that still names two units may be deleted. The units still only received go with it; if one
    has moved on, the line stays and the refusal names it."""
    _customer, vendor, item, _units = world
    client = _client()
    receipt, line = _received(client, vendor, item)
    ReceiptLine.objects.filter(pk=line.pk).update(quantity={**line.quantity, 'active': 0})
    Serial.objects.filter(serial_ida='R-1').update(status=status)
    r = _delete_line(client, receipt, line)
    if status == 'received':
        assert r.status_code == 200, r.content
        assert not ReceiptLine.objects.filter(pk=line.pk).exists() and not Serial.objects.filter(serial_ida__in=['R-1', 'R-2']).exists()
    else:
        assert r.status_code == 409 and 'cannot_go_back' in str(r.content) and 'R-1 (issued)' in str(r.content), r.content
        assert 'R-2' not in str(r.content) and ReceiptLine.objects.filter(pk=line.pk).exists()
        assert Serial.objects.filter(refs__source__receipt_line_id=line.pk).count() == 2
