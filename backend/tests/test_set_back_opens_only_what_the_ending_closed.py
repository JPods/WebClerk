"""An order that ends completes its open lines and keeps which they were, so set back it opens those and no others
(ended._release, take_again). The list was never cleared (review of merged12, S4: "metadata.ended.lines is never cleared"): cancel,
set back, a person completes both lines by hand, cancel again (nothing to tick, so the old list stays), set back: the two lines a
person closed were opened again, and their quantity committed again."""
import pytest

from apps.core.services.save import save_record
from apps.products.models import Item
from apps.transactions.models import Order, OrderLine
from tests.test_an_ended_invoice_counts_nowhere import _figures, _order, _status, buyer  # noqa: F401
from tests.test_statement_prints import receivables_settings  # noqa: F401  (autouse)
from tests.test_what_keeps_a_document_out_of_the_gl import admin  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('chart_of_accounts')]


def _complete(lines):
    return [bool(OrderLine.objects.get(pk=line.pk).quantity.get('is_complete')) for line in lines]


def _two_lines(admin, buyer):  # noqa: F811
    """10 x 10.00 and 5 x 10.00 = 150.00."""
    order, first = _order(admin, buyer)
    item = Item.objects.create(name='Stool', flags={'not_tracked': True})
    save_record(admin, {'id': order.pk, 'lines': [{'item': {'item_id': item.pk}, 'price': {'unit': 10}, 'quantity': {'active': 5}}]},
                model_key='order')
    second = OrderLine.objects.exclude(pk=first.pk).get(order=order)
    return order, [first, second]


def test_the_list_of_lines_an_ending_closed_is_used_once(admin, buyer):  # noqa: F811
    order, lines = _two_lines(admin, buyer)
    _status(admin, order, 'canceled')
    assert _complete(lines) == [True, True] and sorted(order.metadata['ended']['lines']) == sorted(line.pk for line in lines)
    assert _figures(buyer)[1] == 0
    _status(admin, order, 'released')
    assert _complete(lines) == [False, False] and 'ended' not in Order.objects.get(pk=order.pk).metadata
    assert _figures(buyer)[1] == 150


def test_lines_a_person_closed_stay_closed_when_the_order_is_set_back_a_second_time(admin, buyer):  # noqa: F811
    order, lines = _two_lines(admin, buyer)
    _status(admin, order, 'canceled')
    _status(admin, order, 'released')
    save_record(admin, {'id': order.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'is_complete': True}} for line in lines]},
                model_key='order')
    assert _complete(lines) == [True, True]
    _status(admin, order, 'canceled')                   # nothing left open to tick
    _status(admin, order, 'released')
    assert _complete(lines) == [True, True], 'set back opened lines a person had closed'
    assert _figures(buyer)[1] == 0


def test_one_line_closed_by_hand_and_one_by_the_ending(admin, buyer):  # noqa: F811
    """Line 1 a person closed; line 2 was open when the order was canceled. Set back, only line 2 opens: 5 x 10.00 = 50.00 to invoice."""
    order, lines = _two_lines(admin, buyer)
    save_record(admin, {'id': order.pk, 'lines': [{'id': lines[0].pk, '_dirty': True, 'quantity': {'is_complete': True}}]}, model_key='order')
    _status(admin, order, 'canceled')
    _status(admin, order, 'released')
    assert _complete(lines) == [True, False] and _figures(buyer)[1] == 50


def test_a_line_added_to_a_canceled_order_does_not_replace_the_list(admin, buyer):  # noqa: F811
    """Canceled: lines 1 and 2 are closed and listed. A third line is added while it is canceled: it commits nothing, so it is closed
    and listed too. The list was written over with the third alone (ended._release), so set back only the third opened and the two the
    order was canceled with stayed closed: 150.00 of it never to be invoiced. Set back, all three open: 150.00 + 2 x 10.00."""
    order, lines = _two_lines(admin, buyer)
    _status(admin, order, 'canceled')
    item = Item.objects.create(name='Lamp', flags={'not_tracked': True})
    save_record(admin, {'id': order.pk, 'lines': [{'item': {'item_id': item.pk}, 'price': {'unit': 10}, 'quantity': {'active': 2}}]},
                model_key='order')
    lines.append(OrderLine.objects.exclude(pk__in=[line.pk for line in lines]).get(order=order))
    assert _complete(lines) == [True, True, True]
    assert sorted(Order.objects.get(pk=order.pk).metadata['ended']['lines']) == sorted(line.pk for line in lines)
    _status(admin, order, 'released')
    assert _complete(lines) == [False, False, False] and _figures(buyer)[1] == 170
