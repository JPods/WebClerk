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


# ── What is left to credit counts every memo that credits the invoice (browser walk 2026-12-31, defect 33) ──
# An invoice credited in full from its ORDER (To Invoice again, quantity -4, journalized) was credited again in full
# by Workflow, Credit Memo: only memos made by the command were counted. The order then had 14 left of 10 ordered.

def _ordered(quantity=10, code='AE-N19'):
    from apps.orgs.models import Customer
    from apps.transactions.models import Order, OrderLine
    _terms()
    item = _item(code)
    buyer = Customer.objects.create(company=f'{code} Buyer')
    order = Order.objects.create(customer_id=buyer.pk, terms='N30', status='released', security_level=1, finance={'sales_tax_rate': 0})
    order_line = OrderLine.objects.create(order=order, item={'item_id': item.pk, 'ida_item': item.ida, 'description': item.name},
                                          item_fk=item, quantity={'active': quantity}, price={'unit': 7.03, 'is_fixed': True, 'precision': 2},
                                          cost={'unit': 4.0}, security_level=1)
    return order, order_line, item


def _to_invoice(order, order_line, quantity):
    """Workflow, To Invoice on the order; a quantity below zero is typed on the new invoice's line, as a person does
    (the conversion takes only a quantity above zero): the credit memo made from the order."""
    made = run_command(Actor.system(), 'to_invoice', 'order', order.pk,
                       {'lines': [{'line_id': order_line.pk, 'qty': 1 if quantity < 0 else quantity}], 'beyond_stock': True})
    invoice = Invoice.objects.get(pk=made['invoice_id'])
    if quantity < 0:
        line = invoice.lines.get()
        save_record(Actor.system(), {'id': invoice.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': quantity}}]},
                    model_key='invoice')
        invoice.refresh_from_db()
    return invoice


def _remaining(order_line):
    order_line.refresh_from_db()
    return order_line.quantity['remaining']


def test_n19_an_invoice_credited_in_full_from_its_order_is_not_credited_again(shipped_access):  # noqa: F811
    """The walk's case, step for step: 10 ordered, 4 invoiced and journalized, credited from the order (-4,
    journalized), then Workflow, Credit Memo on the first invoice."""
    order, order_line, _item_ = _ordered()
    invoice = _to_invoice(order, order_line, 4)
    _journalize(invoice)
    assert _remaining(order_line) == 6
    from_the_order = _to_invoice(order, order_line, -4)
    _journalize(from_the_order)
    assert from_the_order.totals['total'] == -invoice.totals['total']
    assert not from_the_order.lines.get().refs.get('credits')          # it names the order line, not the invoice
    assert _remaining(order_line) == 10

    before = Invoice.objects.count()
    response = run(_client('accounting')[1], 'invoice', invoice.pk, 'credit_memo')
    said = _refused(response, 'nothing_to_credit')
    assert f'invoice {invoice.ida} has nothing left to credit' in said
    assert f'It was credited by {from_the_order.ida}.' in said
    assert response.json()['error']['details'] == {'invoice': invoice.pk, 'memos': [from_the_order.ida]}
    assert Invoice.objects.count() == before
    assert _remaining(order_line) == 10                                 # never more than was ordered
    # The books after it, on stock received properly: test_a_credit_memo_returns_goods_at_the_invoices_cost.py
    # (test_j1_credited_from_the_order_then_credit_memo_is_refused_and_the_books_balance).


def test_part_credited_from_the_order_the_command_credits_only_what_is_left(shipped_access):  # noqa: F811
    order, order_line, _item_ = _ordered(code='AE-N19P')
    invoice = _to_invoice(order, order_line, 4)
    _journalize(invoice)
    from_the_order = _to_invoice(order, order_line, -1)
    _journalize(from_the_order)
    assert _remaining(order_line) == 7

    client = _client('accounting')[1]
    memo, out = _memo(client, invoice)
    line = memo.lines.get()
    assert line.quantity['active'] == -3
    assert line.refs['credits'] == {'invoice_id': invoice.pk, 'invoice_line_id': invoice.lines.get().pk}
    assert memo.totals['total'] == round(-3 * 7.03, 2)
    said = ' '.join(out['messages'])
    assert 'Line 10: 3 of 4 credited here; the rest was credited before.' in said
    assert f'Credited before by {from_the_order.ida}.' in said
    assert _remaining(order_line) == 10

    said = _refused(run(client, 'invoice', invoice.pk, 'credit_memo'), 'nothing_to_credit')
    assert f'It was credited by {from_the_order.ida}, {memo.ida}.' in said
    assert _remaining(order_line) == 10


def test_a_memo_from_the_order_is_counted_against_the_order_lines_invoices_oldest_first(shipped_access):  # noqa: F811
    """Two invoices of one order line, 4 and 3, and 5 credited from the order: the first invoice has nothing left, the
    second 2. Whatever is then credited by the command, the order never has more left than was ordered."""
    order, order_line, _item_ = _ordered(code='AE-N19T')
    first, second = _to_invoice(order, order_line, 4), _to_invoice(order, order_line, 3)
    from_the_order = _to_invoice(order, order_line, -5)
    assert _remaining(order_line) == 8

    client = _client('accounting')[1]
    said = _refused(run(client, 'invoice', first.pk, 'credit_memo'), 'nothing_to_credit')
    assert f'It was credited by {from_the_order.ida}.' in said
    memo, out = _memo(client, second)
    assert memo.lines.get().quantity['active'] == -2
    assert any('Line 10: 2 of 3 credited here' in text for text in out['messages'])
    assert _remaining(order_line) == 10
    _refused(run(client, 'invoice', second.pk, 'credit_memo'), 'nothing_to_credit')
    assert _remaining(order_line) == 10


def test_the_commands_own_memo_and_one_from_the_order_are_counted_together(shipped_access):  # noqa: F811
    """The other order: the command first (typed down to 1), then 2 from the order; 1 is left, then nothing."""
    order, order_line, _item_ = _ordered(code='AE-N19B')
    invoice = _to_invoice(order, order_line, 4)
    client = _client('accounting')[1]
    by_command, _out = _memo(client, invoice)
    line = by_command.lines.get()
    save_record(Actor.system(), {'id': by_command.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': -1}}]},
                model_key='invoice')
    from_the_order = _to_invoice(order, order_line, -2)
    assert _remaining(order_line) == 9
    last, out = _memo(client, invoice)
    assert last.lines.get().quantity['active'] == -1
    assert any(f'Credited before by {by_command.ida}, {from_the_order.ida}.' == text for text in out['messages'])
    assert _remaining(order_line) == 10
    _refused(run(client, 'invoice', invoice.pk, 'credit_memo'), 'nothing_to_credit')


def test_a_voided_memo_from_the_order_credits_nothing(shipped_access):  # noqa: F811
    order, order_line, _item_ = _ordered(code='AE-N19V')
    invoice = _to_invoice(order, order_line, 4)
    from_the_order = _to_invoice(order, order_line, -4)
    Invoice.objects.filter(pk=from_the_order.pk).update(status='void')
    memo, out = _memo(_client('accounting')[1], invoice)
    assert memo.lines.get().quantity['active'] == -4
    assert not any('credited before' in text.lower() for text in out['messages'])


def test_a_memo_typed_by_hand_names_nothing_so_it_is_not_counted_and_the_answer_says_so(shipped_access):  # noqa: F811
    """A hand-typed memo for the same customer and item may or may not be for this invoice: nothing is guessed. The
    command credits all that the counted memos leave, names the memo it could not count, and says what to do."""
    from apps.transactions.models import InvoiceLine
    order, order_line, item = _ordered(code='AE-N19H')
    invoice = _to_invoice(order, order_line, 4)
    client = _client('accounting')[1]
    memo, out = _memo(client, invoice)                               # no memo by hand yet: nothing is said of one
    assert not any('by hand' in text for text in out['messages'])
    Invoice.objects.filter(pk=memo.pk).update(status='void')

    by_hand = Invoice.objects.create(customer_id=invoice.customer_id, terms='N30', status='planned', security_level=1,
                                     finance={'sales_tax_rate': 0})
    InvoiceLine.objects.create(invoice=by_hand, item={'item_id': item.pk, 'ida_item': item.ida, 'description': item.name},
                               item_fk=item, quantity={'active': -4}, price={'unit': 7.03, 'is_fixed': True, 'precision': 2},
                               cost={'unit': 4.0}, security_level=1)
    by_hand.refresh_from_db()
    name = by_hand.ida or f'#{by_hand.pk}'

    memo, out = _memo(client, invoice)
    assert memo.lines.get().quantity['active'] == -4                 # not counted: nothing says it is for this invoice
    [note] = [text for text in out['messages'] if 'Not counted' in text]
    assert note == (f'Not counted: {name}, a credit memo entered by hand for this customer and an item of this invoice. '
                    f'A memo entered by hand names no invoice, so WebClerk cannot tell whether it credits this one. '
                    f'If one does, lower the quantities on this memo before it is journalized.')

    other_item = _item('AE-N19X')                                    # a memo by hand for another item is not named
    InvoiceLine.objects.filter(invoice=by_hand).update(item={'item_id': other_item.pk, 'ida_item': other_item.ida}, item_fk=other_item)
    Invoice.objects.filter(pk=memo.pk).update(status='void')
    _memo2, out = _memo(client, invoice)
    assert not any('Not counted' in text for text in out['messages'])


def test_one_reading_says_what_a_memo_line_credits_for_the_count_and_for_the_cost(shipped_access):  # noqa: F811
    """credit_memo._credited counts by line_door.credited_lines, the reading the return's cost uses (Q884)."""
    from apps.transactions.services import credit_memo, line_door
    order, order_line, _item_ = _ordered(code='AE-N19O')
    invoice = _to_invoice(order, order_line, 4)
    from_the_order = _to_invoice(order, order_line, -3)
    sale = invoice.lines.get()
    assert line_door.credited_lines(from_the_order.lines.get()) == [sale.pk]
    assert credit_memo.credited_so_far(invoice) == {sale.pk: 3}
    by_command, _out = _memo(_client('accounting')[1], invoice)
    assert line_door.credited_lines(by_command.lines.get()) == [sale.pk]
    assert credit_memo.credited_so_far(invoice) == {sale.pk: 4}
