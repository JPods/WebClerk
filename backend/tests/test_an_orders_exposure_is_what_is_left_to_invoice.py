"""What a customer exposes the company to is what they owe plus what is left to invoice on their open orders. An order
invoiced in full and still open was counted whole, beside its own invoice."""
import pytest

from apps.accounts.services.aged_receivables import aged_receivables_report
from apps.accounts.services.ledger_balance import update_org_balances
from apps.core.services.verbs import run_command
from apps.orgs.models import Customer
from apps.products.models import Item
from apps.transactions.models import Order, OrderLine
from apps.transactions.services.order_exposure import open_orders_left
from apps.transactions.services.validate_credit import check_credit_limit
from tests.test_statement_prints import receivables_settings  # noqa: F401  (autouse)
from tests.test_what_keeps_a_document_out_of_the_gl import admin  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('chart_of_accounts')]


@pytest.fixture
def buyer(db):
    return Customer.objects.create(company='Ann')


def _order(admin, buyer, status, *lines):
    """An open order of (quantity, unit price) lines at ``status``, without tax."""
    order = Order.objects.create(customer=buyer, terms='N30', status=status, finance={'sales_tax_rate': 0})
    made = []
    for quantity, unit in lines:
        item = Item.objects.create(name='Bench', flags={'not_tracked': True})
        made.append(OrderLine.objects.create(order=order, item={'item_id': item.pk, 'id_num': item.pk}, price={'unit': unit},
                                             quantity={'active': quantity, 'staged': quantity}))
    run_command(admin, 'recalc', 'order', order.pk, {})
    Order.objects.filter(pk=order.pk).update(status=status)
    return order, made


def _invoice(admin, order, status, *taken):
    run_command(admin, 'to_invoice', 'order', order.pk, {'lines': [{'line_id': line.pk, 'qty': n} for line, n in taken]})
    Order.objects.filter(pk=order.pk).update(status=status)         # still open, whatever the invoice made of it


def _figures(buyer):
    update_org_balances(buyer)
    buyer.refresh_from_db()
    held = buyer.financial['customer']['balances']
    return held['due'], held['open_orders'], held['total_exposure']


@pytest.mark.parametrize('status', ['released', 'in-progress', 'partial', 'open', 'active', 'approved', 'on-hold', 'planned', 'draft', ''])
def test_at_every_open_status(admin, buyer, status):
    """One order of 10 at 10.00 = 100.00.

        nothing invoiced     due   0 + left 100 = 100
        4 of 10 invoiced     due  40 + left  60 = 100     (100 - 100 x 4/10)
        10 of 10 invoiced    due 100 + left   0 = 100     (it read 100 + 100 = 200)
    """
    order, (line,) = _order(admin, buyer, status, (10, 10))
    assert _figures(buyer) == (0, 100, 100)
    _invoice(admin, order, status, (line, 4))
    assert _figures(buyer) == (40, 60, 100)
    row, = aged_receivables_report()['customers']
    assert (row['balance_due'], row['open_orders']) == (40, 60)
    _invoice(admin, order, status, (line, 6))
    assert _figures(buyer) == (100, 0, 100)
    credit = check_credit_limit(buyer.pk, new_amount=25)
    assert (credit['balance_due'], credit['open_orders'], credit['total_exposure']) == (100, 0, 125)


def test_two_lines_and_a_second_order(admin, buyer):
    """Order A: 3 at 9.99 = 29.97 and 2 at 50.00 = 100.00, together 129.97. One of the 3 and one of the 2 are invoiced:
    9.99 + 50.00 = 59.99 is due and 129.97 - 59.99 = 69.98 is left. Order B: 1 at 20.00, all of it left.
    59.99 due + 89.98 left = 149.97, which is 129.97 + 20.00."""
    a, (small, large) = _order(admin, buyer, 'released', (3, 9.99), (2, 50))
    b, _ = _order(admin, buyer, 'released', (1, 20))
    _invoice(admin, a, 'released', (small, 1), (large, 1))
    assert _figures(buyer) == pytest.approx((59.99, 89.98, 149.97))
    assert float(open_orders_left([buyer.pk], exclude_order_id=b.pk)[buyer.pk]) == 69.98


def test_the_stored_figure_follows_an_invoice_without_being_asked(admin, buyer):
    order, (line,) = _order(admin, buyer, 'released', (10, 10))
    _invoice(admin, order, 'released', (line, 4))
    buyer.refresh_from_db()
    held = buyer.financial['customer']['balances']
    assert (held['due'], held['open_orders'], held['total_exposure']) == (40, 60, 100)
