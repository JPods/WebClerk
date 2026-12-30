"""The credit memo of an invoice (Bill, 2026-12-30, Q897: "yes on the invoice. Credit memos should not be cloned.
Credit memos should be created from their order or by hand.").

Workflow, Credit Memo on an invoice (invoice~credit_memo, transactions/services/credit_memo.py) makes a memo that
keeps the invoice's prices and discounts and negates its quantities, each line naming the invoice line it credits.
Clone refuses a credit memo and says the three ways one is made. A memo of a memo is refused. An invoice credited in
full is refused, naming its memo. One not journalized yet is credited, and the person is told.

That the goods come back at the invoice's cost (J1: 19.08 out, 19.08 back) is held with the stock tests, on this
command: test_a_credit_memo_returns_goods_at_the_invoices_cost.py. The order route is held there too."""
import pytest

from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.transactions.models import Invoice
from tests.command_roles import login, result, run, shipped_access  # noqa: F401  (a fixture)
from tests.test_clone_as_if_entered import _client, _item, _source

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]

EVERY_ROLE = ('superuser', 'admin', 'accounting', 'sales', 'production')


@pytest.fixture(autouse=True)
def shelf():
    """Goods that come back need somewhere to land."""
    from apps.products.models import Warehouse
    return Warehouse.objects.get_or_create(code='MAIN', defaults={'name': 'Main', 'is_active': True})[0]


def _memo(client, invoice):
    out = result(run(client, 'invoice', invoice.pk, 'credit_memo'))
    return Invoice.objects.get(pk=out['invoice_id']), out


def _invoice(**header):
    """The clone tests' invoice (10% off line 10, 2.00 off line 20 at a fixed 8, freight 25), saved through the door
    so its totals are a saved invoice's."""
    invoice, item = _source('invoice', **header)
    save_record(Actor.system(), {'id': invoice.pk, 'lines': [{'id': line.pk, '_dirty': True} for line in invoice.lines.all()]},
                model_key='invoice')
    invoice.refresh_from_db()
    return invoice, item


def _refused(response, code):
    assert response.status_code == 409, response.content
    body = response.json()
    assert body['error']['code'] == code, body
    return body['message']


def _lines(doc):
    return list(doc.lines.order_by('line_number', 'pk'))


def _journalize(invoice):
    Invoice.objects.filter(pk=invoice.pk).update(status='released')
    return run_command(Actor.system(), 'journalize', 'invoice', invoice.pk, {})


def _terms():
    from apps.accounts.models import Term
    for ida in ('N30', 'N45'):
        Term.objects.get_or_create(ida=ida, defaults={'name': ida, 'is_active': True})


@pytest.mark.parametrize('role', ['superuser', 'sales'])
def test_the_memo_is_the_invoice_at_its_prices_and_discounts_with_the_quantities_negated(role, shipped_access):  # noqa: F811
    """The item has since gone to 14, the customer to another price level, terms and tax: the memo credits what the
    invoice charged."""
    _terms()
    invoice, item = _invoice(price_level='retail', allocations={'discount_percent': 5.0})
    item.price = {**(item.price or {}), 'unit': 14.0}
    item.save()
    customer = invoice.customer
    customer.terms, customer.price_level = 'N45', 'wholesale'
    customer.save()

    _person, client = _client(role)
    memo, out = _memo(client, invoice)
    sold, back = _lines(invoice), _lines(memo)
    assert [line.quantity['active'] for line in back] == [-line.quantity['active'] for line in sold] == [-3, -2, -1]
    for was, now in zip(sold, back):
        for key in ('unit', 'discount_percent', 'is_fixed'):
            assert (now.price or {}).get(key) == (was.price or {}).get(key), (now.line_number, key)
        assert (now.cost or {}).get('unit') == (was.cost or {}).get('unit')
        assert now.totals['amount'] == -was.totals['amount'], now.line_number        # line for line, what was charged
        assert now.refs['credits'] == {'invoice_id': invoice.pk, 'invoice_line_id': was.pk}
    assert back[1].price['discount_amount'] == -2.0             # the 2.00 off the line, off the credit as well
    assert back[0].cost['shipping'] == -1.5                     # the line's own shipping is credited, not charged again
    assert (memo.terms, memo.price_level, memo.finance['sales_tax_rate']) == ('N30', 'retail', 8.0)
    assert memo.allocations.get('discount_percent') == 5.0
    assert memo.totals['total'] == -invoice.totals['total'] and memo.totals['total'] < 0
    assert memo.totals['tax'] == -invoice.totals['tax']
    assert memo.status == 'planned' and not memo.dt_journaled
    assert memo.refs['credits'] == {'model': 'invoice', 'id': invoice.pk, 'ida': invoice.ida or ''}
    assert (out['credits_id'], out['lines_saved']) == (invoice.pk, 3)
    assert any('at the prices and discounts the invoice charged' in text for text in out['messages'])
    assert any('not journalized yet' in text for text in out['messages'])       # coached, and made all the same


def test_a_memo_of_a_journalized_invoice_does_not_say_it_could_be_voided_instead(shipped_access):  # noqa: F811
    _terms()
    invoice, _item_ = _invoice(finance={'sales_tax_rate': 0})
    _journalize(invoice)
    _person, client = _client('sales')
    memo, out = _memo(client, invoice)
    assert not any('not journalized yet' in text for text in out['messages'])
    took = _journalize(memo)
    assert took.get('journaled') is not False
    from apps.accounts.models import GlJournal
    rows = GlJournal.objects.filter(source_model__startswith='invoice', source_id__in=[invoice.pk, memo.pk])
    net = {}
    for row in rows:
        net[row.account] = round(net.get(row.account, 0) + float((row.debit or 0) - (row.credit or 0)), 2)
    assert rows.count() and not {account: amount for account, amount in net.items() if amount}, net


@pytest.mark.parametrize('role', EVERY_ROLE)
def test_cloning_a_credit_memo_is_refused_for_every_role_and_says_how_one_is_made(role, shipped_access):  # noqa: F811
    invoice, _item_ = _invoice()
    memo, _out = _memo(_client('superuser')[1], invoice)
    before = Invoice.objects.count()
    _person, client = _client(role)
    response = run(client, 'invoice', memo.pk, 'clone', {'include_children': True})
    assert response.status_code in (403, 409), response.content
    assert Invoice.objects.count() == before
    if response.status_code == 409:                      # a role that may clone an invoice at all is told why not this one
        said = _refused(response, 'credit_memo_not_cloned')
        for words in ('is a credit memo, and a credit memo is not cloned', 'Workflow, Credit Memo', 'from its order', 'by hand'):
            assert words in said, said


def test_the_roles_that_clone_an_invoice_are_the_ones_told_a_memo_is_not_cloned(shipped_access):  # noqa: F811
    invoice, _item_ = _invoice()
    memo, _out = _memo(_client('superuser')[1], invoice)
    told = {role: run(_client(role)[1], 'invoice', memo.pk, 'clone', {'include_children': True}).status_code for role in EVERY_ROLE}
    assert told['superuser'] == told['admin'] == told['sales'] == told['accounting'] == 409, told


def test_a_memo_entered_by_hand_is_not_cloned_either(shipped_access):  # noqa: F811
    """What makes it a memo is its total, however it was made."""
    invoice, _item_ = _invoice()
    save_record(Actor.system(), {'id': invoice.pk, 'lines': [
        {'id': line.pk, '_dirty': True, 'quantity': {'active': -line.quantity['active']}} for line in _lines(invoice)]}, model_key='invoice')
    _refused(run(_client('sales')[1], 'invoice', invoice.pk, 'clone', {'include_children': True}), 'credit_memo_not_cloned')


def test_an_ordinary_invoice_is_still_cloned_and_its_copy_credits_nothing(shipped_access):  # noqa: F811
    invoice, _item_ = _invoice()
    out = result(run(_client('sales')[1], 'invoice', invoice.pk, 'clone', {'include_children': True}))
    copy = Invoice.objects.get(pk=out['clone_id'])
    assert [line.quantity['active'] for line in _lines(copy)] == [3, 2, 1]
    assert 'credits' not in (copy.refs or {}) and not [line for line in _lines(copy) if 'credits' in (line.refs or {})]
    assert not [line for line in _lines(copy) if 'invoice_line_id' in ((line.refs or {}).get('cloned_from') or {})]


def test_a_credit_memo_is_not_credited(shipped_access):  # noqa: F811
    invoice, _item_ = _invoice()
    _person, client = _client('sales')
    memo, _out = _memo(client, invoice)
    before = Invoice.objects.count()
    response = run(client, 'invoice', memo.pk, 'credit_memo')
    assert 'is itself a credit memo' in _refused(response, 'is_a_credit_memo')
    assert Invoice.objects.count() == before


def test_an_invoice_credited_in_full_is_not_credited_again_and_the_refusal_names_its_memo(shipped_access):  # noqa: F811
    invoice, _item_ = _invoice()
    _person, client = _client('sales')
    memo, _out = _memo(client, invoice)
    response = run(client, 'invoice', invoice.pk, 'credit_memo')
    said = _refused(response, 'nothing_to_credit')
    assert (memo.ida or f'#{memo.pk}') in said and 'by hand' in said


def test_a_memo_typed_down_leaves_the_rest_for_a_second_and_a_voided_memo_credits_nothing(shipped_access):  # noqa: F811
    invoice, _item_ = _invoice()
    _person, client = _client('sales')
    first, _out = _memo(client, invoice)
    line = _lines(first)[0]
    save_record(Actor.system(), {'id': first.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': -1}}]},
                model_key='invoice')
    second, out = _memo(client, invoice)
    assert [(l.line_number, l.quantity['active']) for l in _lines(second)] == [(10, -2)]
    assert any('2 of 3 credited here' in text for text in out['messages'])
    Invoice.objects.filter(pk__in=[first.pk, second.pk]).update(status='void')
    third, _out = _memo(client, invoice)
    assert [l.quantity['active'] for l in _lines(third)] == [-3, -2, -1]


def test_a_voided_invoice_has_nothing_to_credit(shipped_access):  # noqa: F811
    invoice, _item_ = _invoice()
    Invoice.objects.filter(pk=invoice.pk).update(status='void')
    response = run(_client('sales')[1], 'invoice', invoice.pk, 'credit_memo')
    _refused(response, 'source_ended')


def test_the_memo_of_an_invoice_made_from_an_order_is_for_the_same_order_line_and_the_order_has_it_left_again(shipped_access):  # noqa: F811
    from apps.orgs.models import Customer
    from apps.transactions.models import Order, OrderLine
    _terms()
    item = _item('AE-ORD')
    buyer = Customer.objects.create(company='Order Memo Co')
    order = Order.objects.create(customer_id=buyer.pk, terms='N30', status='released', security_level=1, finance={'sales_tax_rate': 0})
    order_line = OrderLine.objects.create(order=order, item={'item_id': item.pk, 'ida_item': item.ida, 'description': item.name},
                                          item_fk=item, quantity={'active': 10}, price={'unit': 9.0, 'is_fixed': True, 'precision': 2},
                                          cost={'unit': 4.0}, security_level=1)
    made = run_command(Actor.system(), 'to_invoice', 'order', order.pk, {'lines': [{'line_id': order_line.pk, 'qty': 4}], 'beyond_stock': True})
    invoice = Invoice.objects.get(pk=made['invoice_id'])
    order_line.refresh_from_db()
    assert order_line.quantity['remaining'] == 6
    memo, _out = _memo(_client('superuser')[1], invoice)
    line = memo.lines.get()
    assert (memo.parent_model, memo.parent_id, line.parent_line_id) == ('order', order.pk, order_line.pk)
    assert (line.quantity['active'], line.price['unit']) == (-4, 9.0)
    order_line.refresh_from_db()
    assert order_line.quantity['remaining'] == 10


def test_the_portal_roles_make_no_credit_memo(shipped_access):  # noqa: F811
    invoice, _item_ = _invoice()
    before = Invoice.objects.count()
    for role in ('customer', 'vendor'):
        _person, client = login(role)
        assert run(client, 'invoice', invoice.pk, 'credit_memo').status_code in (403, 404), role
    assert Invoice.objects.count() == before
