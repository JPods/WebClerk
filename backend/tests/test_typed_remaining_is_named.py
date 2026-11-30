"""A typed remaining is not dropped in silence (the lead, 2026-11-29): it is named in "Not saved"
with the reason. The screen's own edits (qty, the complete tick) carry a preview and say nothing."""
import pytest

from apps.core.models import Contact
from apps.core.services.door import Actor
from apps.core.services.save import save_record

pytestmark = pytest.mark.django_db


@pytest.fixture
def line():
    from apps.transactions.models import Order, OrderLine
    order = Order.objects.create(security_level=1, status='released')
    return OrderLine.objects.create(order=order, line_number=10, item={'description': 'W'},
                                    quantity={'active': 5}, price={'unit': 1.0})


def _save(line, quantity):
    admin = Contact.objects.create(email=f'tr-{Contact.objects.count()}@example.com', role='admin')
    order = line.order
    order.refresh_from_db()
    out = save_record(Actor(user=admin, kind='user'), {'lines': [{'id': line.pk, '_dirty': True, 'quantity': quantity}]},
                      model_key='order', record_id=order.pk, expected_version=order.version)
    line.refresh_from_db()
    return ' '.join(getattr(out, 'messages', None) or [])


def test_a_typed_remaining_is_named_with_the_reason(line):
    said = _save(line, {**line.quantity, 'remaining': 0})
    assert line.quantity['remaining'] == 5.0
    assert 'Not saved: line 10 quantity.remaining 0' in said and 'tick c to complete' in said


def test_the_complete_tick_and_a_qty_edit_say_nothing(line):
    assert 'remaining' not in _save(line, {**line.quantity, 'is_complete': True, 'remaining': 0})
    assert line.quantity['remaining'] == 0
    assert 'remaining' not in _save(line, {**line.quantity, 'is_complete': False, 'remaining': 5})
    assert 'remaining' not in _save(line, {**line.quantity, 'active': 7, 'remaining': 7})
    assert line.quantity['remaining'] == 7.0
