"""Clone, as the owner ruled it (Bill, 2026-12-30).

Q885: "when a transaction is cloned users should be asked if comments are to be cloned. Costs and
lines are set as if being entered."
Q891: "update the cost and price and keep the discount. Users can remove it if desired."

Before: a superuser's copy carried the source's comments and an employee's did not (the role's edit
list decided); every role's copy carried the source lines' cost as it stood; a price marked fixed
stayed the source's; a superuser's copy carried the source's events; and a document with a discount
or a charge of its own (allocations) could not be cloned at all.
"""
from collections import Counter

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact, Pending
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from tests.command_roles import login, shipped_access  # noqa: F401
from tests.utils import sign_in

pytestmark = pytest.mark.django_db

COMMENTS = {'public': [{'mgs': 'Leave at the side door', 'user': 'Sam Sales', 'user_id': 7, 'time': 'Dec 1, 2026, 09:00 AM UTC'}],
            'private': [{'mgs': 'Slow payer', 'user': 'Ann Admin', 'user_id': 8, 'time': 'Dec 2, 2026, 09:00 AM UTC'},
                        {'mgs': 'Emailed to the buyer', 'user': 'system', 'user_id': None, 'time': 'Dec 3, 2026, 09:00 AM UTC',
                         'source': 'email'}]}
#: The comments a copy carries: every channel, each entry as it was, but the line that says the source was emailed.
CARRIED = {'public': COMMENTS['public'], 'private': COMMENTS['private'][:1]}
ROLES = ('superuser', 'sales')


def _client(role):
    """A signed-in client for the role, and the person."""
    if role == 'superuser':
        owner = Contact.objects.create_superuser(email=f'owner-{Contact.objects.count()}@example.fake',
                                                 name_first='Olive', name_last='Owner')
        return owner, sign_in(APIClient(), owner)
    return login(role)


def _item(ida='AE-1', cost=4.0, price=10.0):
    from apps.products.models import Item
    item = Item.objects.create(name='Widget', ida=ida, quantity={'on_hand': 500})
    _reprice_item(item, cost, price)
    return item


def _reprice_item(item, cost, price):
    type(item).objects.filter(pk=item.pk).update(cost={**(item.cost or {}), 'standard': cost, 'avg': cost, 'last': cost},
                                                 price={**(item.price or {}), 'base': price})
    item.refresh_from_db()


def _source(model_key='order', item=None, **header):
    """A document as it stood when written: its item cost 4 and sold at 10. Line 10 has 10% off its price and 5% off its
    cost; line 20 has a price a person fixed at 8 with 2.00 off the line; line 30 is a freight charge with no item."""
    from apps.orgs.models import Customer
    from apps.transactions.models import Invoice, InvoiceLine, Order, OrderLine, Quote, QuoteLine
    header_cls, line_cls = {'order': (Order, OrderLine), 'invoice': (Invoice, InvoiceLine), 'quote': (Quote, QuoteLine)}[model_key]
    item = item or _item()
    customer = Customer.objects.create(company='Entered Co')
    doc = header_cls.objects.create(customer_id=customer.pk, security_level=1, status='released', terms='N30',
                                    finance={'sales_tax_rate': 8.0})
    held = {'item_id': item.pk, 'ida_item': item.ida, 'description': 'Widget, as the customer calls it'}
    line_cls.objects.create(**{model_key: doc}, line_number=10, item=dict(held), item_fk=item, quantity={'active': 3},
                            price={'unit': 10.0, 'discount_percent': 10.0, 'precision': 2},
                            cost={'unit': 4.0, 'discount_percent': 5.0, 'shipping': 1.5})
    line_cls.objects.create(**{model_key: doc}, line_number=20, item=dict(held), item_fk=item, quantity={'active': 2},
                            price={'unit': 8.0, 'is_fixed': True, 'discount_amount': 2.0, 'precision': 2}, cost={'unit': 4.0})
    line_cls.objects.create(**{model_key: doc}, line_number=30, line_type='shipping', item={'description': 'Freight'},
                            quantity={'active': 1}, price={'unit': 25.0})
    if header:
        header_cls.objects.filter(pk=doc.pk).update(**header)
    doc.refresh_from_db()
    return doc, item


def _clone(client, doc, **body):
    return client.post(f'/wcapi/{doc._meta.model_name}/{doc.pk}/clone/', {'include_children': True, **body}, format='json')


def _copy(response, doc):
    assert response.status_code == 200, response.content
    result = response.json()['data']['result']
    return type(doc).objects.get(pk=result['clone_id']), result


def _said(comments):
    """The comments people wrote, by channel: not the lines the server's own commands add (channel process)."""
    return {channel: entries for channel, entries in (comments or {}).items() if channel != 'process' and entries}


# ── (a) the comments are the person's answer, whoever they are ──

@pytest.mark.parametrize('role', ROLES)
def test_yes_copies_the_comments_for_every_role(role, shipped_access):  # noqa: F811
    doc, _item_ = _source(comments=COMMENTS)
    _person, client = _client(role)
    copy, result = _copy(_clone(client, doc, include_comments=True), doc)
    assert _said(copy.comments) == CARRIED                      # who wrote each and when, as they were
    assert result['comments_cloned'] == 2
    assert not [path for path in result['not_saved'] if path.startswith('comments')]


@pytest.mark.parametrize('role', ROLES)
@pytest.mark.parametrize('body', [{'include_comments': False}, {}], ids=['no', 'not-said'])
def test_no_or_nothing_said_copies_no_comments_for_every_role(role, body, shipped_access):  # noqa: F811
    doc, _item_ = _source(comments=COMMENTS)
    _person, client = _client(role)
    copy, result = _copy(_clone(client, doc, **body), doc)
    assert _said(copy.comments) == {}
    assert result['comments_cloned'] == 0
    # Not dropped by the role's list and then reported: they were never offered.
    assert not [path for path in result['not_saved'] if path.startswith('comments')]
    doc.refresh_from_db()
    assert _said(doc.comments) == COMMENTS                      # the source keeps its own


# Bill, 2026-12-30, Q898 ("yes"): with yes, the comments on each line come along too; with no, neither kind.

LINE_COMMENTS = {'public': [{'mgs': 'Blue, not green', 'user': 'Sam Sales', 'user_id': 7, 'time': 'Dec 4, 2026, 09:00 AM UTC'}],
                 'private': [{'mgs': 'Substitute allowed', 'user': 'Ann Admin', 'user_id': 8, 'time': 'Dec 5, 2026, 09:00 AM UTC'}]}


def _with_line_comments(model_key='order'):
    doc, _item_ = _source(model_key, comments=COMMENTS)
    line = doc.lines.get(line_number=20)
    type(line).objects.filter(pk=line.pk).update(comments=LINE_COMMENTS)
    return doc


def _line_said(copy):
    return {line.line_number: _said(line.comments) for line in copy.lines.order_by('line_number')}


@pytest.mark.parametrize('model_key', ['quote', 'order', 'invoice'])
@pytest.mark.parametrize('role', ROLES)
def test_yes_copies_the_comments_on_the_lines_too_for_every_role(role, model_key, shipped_access):  # noqa: F811
    doc = _with_line_comments(model_key)
    _person, client = _client(role)
    copy, result = _copy(_clone(client, doc, include_comments=True), doc)
    assert _line_said(copy) == {10: {}, 20: LINE_COMMENTS, 30: {}}      # on its own line, who wrote each and when as they were
    assert _said(copy.comments) == CARRIED
    assert (result['comments_cloned'], result['line_comments_cloned']) == (4, 2)
    assert not [path for path in result['not_saved'] if 'comments' in path]
    assert _said(doc.lines.get(line_number=20).comments) == LINE_COMMENTS       # the source keeps its own


@pytest.mark.parametrize('role', ROLES)
@pytest.mark.parametrize('body', [{'include_comments': False}, {}], ids=['no', 'not-said'])
def test_no_copies_neither_the_documents_comments_nor_its_lines(role, body, shipped_access):  # noqa: F811
    doc = _with_line_comments()
    _person, client = _client(role)
    copy, result = _copy(_clone(client, doc, **body), doc)
    assert _line_said(copy) == {10: {}, 20: {}, 30: {}} and _said(copy.comments) == {}
    assert (result['comments_cloned'], result['line_comments_cloned']) == (0, 0)


def test_the_copys_lines_keep_todays_figures_when_their_comments_come_along(shipped_access):  # noqa: F811
    """The comments go to the lines in a save of their own: it moves no price, cost or quantity."""
    doc = _with_line_comments()
    _person, client = _client('sales')
    with_them, _r = _copy(_clone(client, doc, include_comments=True), doc)
    without, _r = _copy(_clone(client, doc), doc)
    assert _figures(with_them) == _figures(without)
    assert [line.quantity['active'] for line in with_them.lines.order_by('line_number')] == [3, 2, 1]


@pytest.mark.parametrize('answer', ['yes', 1, None, 'true'])
def test_an_answer_that_is_not_true_or_false_is_refused_and_nothing_is_made(answer):
    doc, _item_ = _source(comments=COMMENTS)
    _person, client = _client('superuser')
    before = type(doc).objects.count()
    response = _clone(client, doc, include_comments=answer)
    assert response.status_code == 400 and response.json()['error']['code'] == 'include_comments_not_a_boolean'
    assert 'true to copy the comments or false to leave them' in response.json()['message']
    assert type(doc).objects.count() == before


def test_the_manage_action_passes_the_answer_on():
    doc, _item_ = _source('invoice', comments=COMMENTS)
    _person, client = _client('superuser')
    response = client.post('/wcapi/_manage/', {'action': 'clone_record', 'params': {
        'model_name': 'invoice', 'record_id': doc.pk, 'include_children': True, 'include_comments': True}}, format='json')
    assert response.status_code == 200, response.content
    data = response.json()['data']
    result = data.get('result', data)
    assert _said(type(doc).objects.get(pk=result['clone_id']).comments) == CARRIED


def test_an_action_is_asked_the_same_way():
    """Clone is registered on an action too: its comments follow the same answer."""
    from apps.core.models.action import Action
    action = Action.objects.create(purpose='general', status='open', action={'en': 'Call back'}, security_level=1,
                                   comments=COMMENTS)
    _person, client = _client('superuser')
    without = Action.objects.get(pk=_clone(client, action).json()['data']['result']['clone_id'])
    with_them = Action.objects.get(pk=_clone(client, action, include_comments=True).json()['data']['result']['clone_id'])
    assert _said(without.comments) == {} and _said(with_them.comments) == CARRIED


# ── (b) the lines are as if entered today ──

def _entered_today(actor, doc, item, model_key):
    """The same lines typed into a new document today, through the save every screen uses: the item, the quantity
    and the discount are sent, with the price the line editor asks the server for (price_answer); no cost is sent."""
    from apps.products.services.price_resolver import price_answer
    def priced(qty):
        return float(price_answer(actor, item.pk, customer_id=doc.customer_id, qty=qty, level=doc.price_level)['price'])
    held = {'item_id': item.pk, 'ida_item': item.ida, 'description': 'Widget, as the customer calls it'}
    return save_record(actor, {
        'customer': doc.customer_id, 'lines': [
            {'line_number': 10, 'item': dict(held), 'quantity': {'active': 3},
             'price': {'unit': priced(3), 'discount_percent': 10.0}, 'cost': {'discount_percent': 5.0}},
            {'line_number': 20, 'item': dict(held), 'quantity': {'active': 2}, 'price': {'unit': priced(2), 'discount_amount': 2.0}},
            {'line_number': 30, 'line_type': 'shipping', 'item': {'description': 'Freight'}, 'quantity': {'active': 1},
             'price': {'unit': 25.0}}]}, model_key=model_key).obj


FIGURES = ('amount', 'discount', 'taxable', 'tax', 'tax_rate', 'cost', 'margin', 'shipping', 'total', 'discounted_unit')


def _figures(doc):
    return [(line.line_number, line.price.get('unit'), line.price.get('discount_percent'), line.price.get('discount_amount'),
             bool(line.price.get('is_fixed')), line.cost.get('unit'), line.cost.get('discount_percent'), line.cost.get('shipping'),
             {k: line.totals.get(k) for k in FIGURES}) for line in doc.lines.order_by('line_number')]


@pytest.mark.parametrize('model_key', ['quote', 'order', 'invoice'])
@pytest.mark.parametrize('role', ROLES)
def test_a_copys_lines_are_what_the_same_lines_entered_today_are(role, model_key, shipped_access):  # noqa: F811
    doc, item = _source(model_key)
    _reprice_item(item, cost=6.0, price=12.0)                   # the item costs and sells for more now
    person, client = _client(role)
    copy, result = _copy(_clone(client, doc), doc)
    admin = Actor(user=Contact.objects.create_superuser(email='enters@example.fake', name_first='En', name_last='Ters'))
    fresh = _entered_today(admin, doc, item, model_key)
    assert _figures(copy) == _figures(fresh)
    assert {k: copy.totals.get(k) for k in ('amount', 'discount', 'tax', 'cost', 'total', 'balance')} == \
           {k: fresh.totals.get(k) for k in ('amount', 'discount', 'tax', 'cost', 'total', 'balance')}
    by_number = {line.line_number: line for line in copy.lines.all()}
    # Today's cost and price, on the line whose price a person had fixed too; each line's discount kept (Q891).
    assert by_number[10].cost['unit'] == 6.0 and by_number[10].price['unit'] == 12.0
    assert by_number[10].price['discount_percent'] == 10.0 and by_number[10].cost['discount_percent'] == 5.0
    assert by_number[20].cost['unit'] == 6.0 and by_number[20].price['unit'] == 12.0 and not by_number[20].price.get('is_fixed')
    assert by_number[20].price['discount_amount'] == 2.0
    assert by_number[10].totals['amount'] == 32.4               # 3 at 12.00 less 10%
    assert by_number[20].totals['amount'] == 22.0               # 2 at 12.00 less 2.00
    # The tax is the customer's today, not the 8% typed on the source (tests/test_clone_header_as_entered.py).
    assert by_number[10].totals['tax'] == fresh.lines.get(line_number=10).totals['tax'] != 2.59
    assert by_number[30].price['unit'] == 25.0                  # a charge with no item is what was typed
    # What the person typed on the line goes with it.
    assert by_number[10].item['description'] == 'Widget, as the customer calls it' and by_number[10].quantity['active'] == 3
    assert [(e['line_number'], e['old'], e['new']) for e in result['repriced']] == [(10, 10.0, 12.0), (20, 8.0, 12.0)]
    assert any("today's costs and prices" in m and 'discount was kept' in m for m in result['messages'])
    doc.refresh_from_db()
    assert [line.price['unit'] for line in doc.lines.order_by('line_number')] == [10.0, 8.0, 25.0]   # the source is as it was


@pytest.mark.parametrize('model_key', ['quote', 'order', 'invoice'])
def test_a_clone_makes_the_pendings_that_entering_the_document_makes(model_key):
    doc, item = _source(model_key)
    admin = Actor(user=Contact.objects.create_superuser(email='counts@example.fake', name_first='Co', name_last='Unts'))

    def made(act):
        last = Pending.objects.order_by('-pk').values_list('pk', flat=True).first() or 0
        made_doc = act()
        return Counter(Pending.objects.filter(pk__gt=last).exclude(model_name=model_key, record_id=str(doc.pk))
                       .values_list('model_name', 'purpose')), made_doc

    by_clone, _ = made(lambda: run_command(admin, 'clone', model_key, doc.pk, {}))
    by_entry, _ = made(lambda: _entered_today(admin, doc, item, model_key))
    assert by_clone == by_entry


def test_a_purchase_lines_cost_is_the_items_today_and_its_discount_is_kept():
    from apps.orgs.models import Vendor
    from apps.products.services.price_resolver import resolve_cost
    from apps.transactions.models import Purchase, PurchaseLine
    item = _item('AE-BUY', cost=4.0)
    source = Purchase.objects.create(vendor_id=Vendor.objects.create(company='Entered Supplier').pk, security_level=1, terms='N30')
    PurchaseLine.objects.create(purchase=source, line_number=10, item_fk=item, quantity={'active': 5},
                                item={'item_id': item.pk, 'ida_item': item.ida}, cost={'unit': 3.5, 'discount_percent': 10.0})
    _reprice_item(item, cost=6.0, price=12.0)
    _person, client = _client('superuser')
    copy, _result = _copy(_clone(client, source), source)
    [line] = list(copy.lines.all())
    assert line.cost['unit'] == float(resolve_cost(item.pk).unit) == 6.0 and line.cost['discount_percent'] == 10.0
    assert line.totals['cost'] == 27.0                          # 5 at 6.00 less 10%


# ── (c) nothing of what happened to the source ──

@pytest.mark.usefixtures('chart_of_accounts')
@pytest.mark.parametrize('role', ROLES)
def test_nothing_of_the_sources_posting_comes_along(role, shipped_access):  # noqa: F811
    from apps.accounts.models import GlJournal
    from apps.accounts.models import Term
    from apps.orgs.models import Customer
    from apps.products.models.serial import Serial
    from apps.transactions.services.line_serials import serials_of
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    admin = Actor(user=Contact.objects.create_superuser(email='posts@example.fake', name_first='Po', name_last='Sts'),
                  kind='user', source='command')
    item = _item('AE-POST', cost=20.0, price=50.0)
    buyer = Customer.objects.create(company='Posted Buyer')
    source = save_record(admin, {
        'customer': buyer.pk, 'terms': 'N30', 'finance': {'sales_tax_rate': 0}, 'status': 'released',
        'lines': [{'item': {'item_id': item.pk, 'ida_item': item.ida}, 'quantity': {'active': 2}, 'price': {'unit': 50}}]},
        model_key='invoice').obj
    [source_line] = list(source.lines.all())
    serial = Serial.objects.create(serial_ida='SN-AE-1', status='available', item_id=item.pk)
    serial.issue_on_invoice(buyer.pk, source.pk, sales_line_ref=source_line.pk)
    cash = save_record(admin, {'type': 'cash-in', 'amount': 100, 'method': 'check', 'customer': buyer.pk,
                               'status': 'released'}, model_key='cash').obj
    run_command(admin, 'apply_balance', 'invoice', source.pk, {'rule': 'cash', 'cash_id': cash.pk, 'amount': '100'})
    run_command(admin, 'journalize', 'invoice', source.pk, {})
    source.refresh_from_db()
    assert source.dt_journaled and float(source.totals['balance']) == 0 and float(source.totals['total']) == 100
    assert source.events and GlJournal.objects.filter(source_model='invoice', source_id=source.pk).exists()
    held = {'totals': dict(source.totals), 'events': list(source.events), 'journal': GlJournal.objects.count(),
            'applied': Pending.objects.filter(changes__cash_id=cash.pk).count()}

    _person, client = _client(role)
    copy, result = _copy(_clone(client, source), source)

    assert copy.status == 'planned' and not copy.dt_journaled and not copy.dt_completed and not copy.dt_approved
    assert not copy.parent_id and not copy.events
    assert float(copy.totals['balance']) == float(copy.totals['total']) == 100
    assert not any(float(copy.totals.get(k) or 0) for k in ('paid', 'received', 'adjusted'))
    assert not GlJournal.objects.filter(source_model='invoice', source_id=copy.pk).exists()
    assert GlJournal.objects.count() == held['journal']
    assert not Pending.objects.filter(changes__invoice_id=copy.pk, changes__cash_id=cash.pk).exists()
    assert Pending.objects.filter(changes__cash_id=cash.pk).count() == held['applied']
    [line] = list(copy.lines.all())
    assert not serials_of(line, 'invoice_line').exists()                       # the unit is the source's
    assert list(serials_of(source_line, 'invoice_line')) == [serial]
    quantity = line.quantity
    assert quantity['active'] == quantity['remaining'] == quantity['staged'] == 2 and not quantity.get('is_complete')
    # Its stock events are its own (an invoice line takes its stock when it is entered), none of them the source's.
    source_line.refresh_from_db()
    theirs = {event.get('id') for event in source_line.events or []}
    assert not line.parent_line_id and theirs and not theirs & {event.get('id') for event in line.events or []}
    assert 'events' not in result['not_saved'] and 'dt_completed' not in result['not_saved']
    source.refresh_from_db()
    assert source.totals == held['totals'] and source.events == held['events'] and source.dt_journaled


def test_what_order_complete_took_off_a_line_is_not_the_copys():
    doc, _item_ = _source('order')
    line = doc.lines.get(line_number=10)
    # 3 were ordered; Complete took the 1 not invoiced off the line.
    type(line).objects.filter(pk=line.pk).update(quantity={**line.quantity, 'active': 2, 'cancel': 1, 'is_complete': True,
                                                           'remaining': 0, 'is_fixed': True})
    _person, client = _client('superuser')
    copy, _result = _copy(_clone(client, doc), doc)
    quantity = copy.lines.get(line_number=10).quantity
    assert quantity['active'] == quantity['remaining'] == 3
    assert not quantity.get('cancel') and not quantity.get('is_complete') and not quantity.get('is_fixed')


# ── a document's own discount goes with it ──

@pytest.mark.parametrize('role', ROLES)
def test_a_document_with_its_own_discount_is_cloned(role, shipped_access):  # noqa: F811
    """Before: 400 allocations_without_product_line for every role, because the header was saved, with its
    discount, before the lines that carry it."""
    doc, _item_ = _source('order', allocations={'discount_percent': 5.0})
    _person, client = _client(role)
    copy, _result = _copy(_clone(client, doc), doc)
    assert copy.allocations.get('discount_percent') == 5.0 and copy.lines.count() == 3
    assert copy.totals['amount'] == round((3 * 10 * 0.9 + (2 * 10 - 2)) * 0.95, 2)     # the item sells at 10 today
