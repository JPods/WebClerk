"""balance_checker — does inventory and cash balance, and which event broke it?

Bill, 2026-09-21: *"A dedicated function for Alice of balance_checker"*, *"pending records
should be powerful for this"*, and *"a running log of every cash and inventory event and
if it is properly balanced."*

The checks are invariants and independent axes, never the writer's formula run twice: a
bucket against Σ its applied Pendings, on_hand against Σ its layers.
"""
import json

import pytest

pytestmark = pytest.mark.django_db




def _complete_vendor():
    """A purchase names its vendor and terms, or the money steps refuse it (the team, 2026-11-06)."""
    from apps.accounts.models import Term
    from apps.orgs.models import Vendor
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    return Vendor.objects.create(company='Complete Vendor')
def _received(qty=7, ordered=10):
    from apps.products.models import Item, Warehouse
    from apps.transactions.models import Purchase, PurchaseLine
    from apps.core.services.door import Actor
    from apps.core.services.verbs import run_command
    item = Item.objects.create(name='Widget', quantity={'on_hand': 0, 'on_po': 0, 'on_rc': 0,
                                                        'allocated': 0, 'available': 0})
    Warehouse.objects.create(code='WH1', name='Main')   # the default warehouse stock lands in
    po = Purchase.objects.create(ida='PO-BAL', vendor_id=_complete_vendor().pk, terms='N30')
    pol = PurchaseLine.objects.create(
        purchase=po, item={'item_id': item.pk, 'id_num': item.pk, 'description': 'Widget'},
        quantity={'active': ordered, 'staged': ordered}, cost={'unit': 4.00})
    out = run_command(Actor.system(), 'to_receipt', 'purchase', po.pk,
                      {'lines': [{'line_id': pol.pk, 'qty': qty}]})
    # Saving the receipt put the goods on the shelf (Bill, 2026-11-11, R1).
    return item


def _checks(result):
    return {f['check'] for f in result['findings']}


def test_stock_received_through_the_path_balances():
    from apps.core.services.balance_checker import check_balances
    item = _received()
    result = check_balances(scope=('inventory', 'pending'), item_id=item.pk)
    assert result['balanced'], result['findings']


def test_on_hand_written_without_a_pending_is_caught_on_two_axes():
    from apps.core.services.balance_checker import check_balances
    from apps.products.models import Item
    item = _received(qty=7)
    Item.objects.filter(pk=item.pk).update(
        quantity={**item.__class__.objects.get(pk=item.pk).quantity, 'on_hand': 100, 'available': 100})
    result = check_balances(scope=('inventory',), item_id=item.pk)
    assert not result['balanced']
    assert {'inventory.pending_journal', 'inventory.layers'} <= _checks(result)
    journal = next(f for f in result['findings'] if f['check'] == 'inventory.pending_journal')
    assert (journal['field'], journal['have'], journal['expect']) == ('on_hand', 100.0, 7.0)


def test_available_must_be_on_hand_less_allocated():
    from apps.core.services.balance_checker import check_balances
    from apps.products.models import Item
    item = _received(qty=7)
    q = Item.objects.get(pk=item.pk).quantity
    Item.objects.filter(pk=item.pk).update(quantity={**q, 'available': 3})
    assert 'inventory.available' in _checks(check_balances(scope=('inventory',), item_id=item.pk))


def test_a_layer_that_issued_more_than_it_received_is_out_of_range():
    from apps.core.services.balance_checker import check_balances
    from apps.products.models.inventory_layer import InventoryLayer
    item = _received(qty=7)
    layer = InventoryLayer.objects.get(item_id=item.pk)
    InventoryLayer.objects.filter(pk=layer.pk).update(quantity={**layer.quantity, 'issued': 9})
    assert 'inventory.layer_range' in _checks(check_balances(scope=('inventory',), item_id=item.pk))


def test_a_pending_that_never_applied_is_stuck():
    from apps.core.models import Pending
    from apps.core.services.balance_checker import check_balances
    item = _received()
    p = Pending.objects.create(model_name='item', record_id=str(item.pk),
                               purpose='inventory-qty-change', dt_processed=1,
                               changes={'on_so': 1})
    Pending.objects.filter(pk=p.pk).update(dt_processed=0, dt_created=1)
    result = check_balances(scope=('pending',), item_id=item.pk)
    assert [f['record_id'] for f in result['findings'] if f['check'] == 'pending.stuck'] == [p.pk]


def test_every_event_is_logged_with_whether_it_still_balances(settings, tmp_path,
                                                                django_capture_on_commit_callbacks):
    from apps.core.models import Pending
    from apps.products.models import Item
    settings.BALANCE_EVENT_LOG = True
    settings.BALANCE_EVENT_LOG_PATH = tmp_path / 'balance-events.jsonl'
    with django_capture_on_commit_callbacks(execute=True):
        item = _received(qty=7)
    lines = [json.loads(x) for x in settings.BALANCE_EVENT_LOG_PATH.read_text().splitlines()]
    assert lines and all(x['balanced'] for x in lines if x['applied'])
    assert any(x['changes'].get('on_hand') == 7 for x in lines)

    # A write that skips the path: the next event on that item names the break.
    q = Item.objects.get(pk=item.pk).quantity
    Item.objects.filter(pk=item.pk).update(quantity={**q, 'on_hand': 50, 'available': 50})
    with django_capture_on_commit_callbacks(execute=True):
        Pending.objects.create(model_name='item', record_id=str(item.pk),
                               purpose='inventory-qty-change', changes={'on_so': 1})
    last = json.loads(settings.BALANCE_EVENT_LOG_PATH.read_text().splitlines()[-1])
    assert last['applied'] and not last['balanced']
    assert {f['check'] for f in last['findings']} >= {'inventory.pending_journal', 'inventory.layers'}


def test_the_log_is_off_unless_asked(settings, tmp_path, django_capture_on_commit_callbacks):
    settings.BALANCE_EVENT_LOG = False
    settings.BALANCE_EVENT_LOG_PATH = tmp_path / 'balance-events.jsonl'
    with django_capture_on_commit_callbacks(execute=True):
        _received()
    assert not settings.BALANCE_EVENT_LOG_PATH.exists()


# ── Lines stored at no cost (final review 7) ─────────────────────────────────

def _line_at(doc_key, unit, item, status='released', **line_fields):
    from apps.transactions import models as tx
    Doc, Line = {'purchase': (tx.Purchase, tx.PurchaseLine), 'order': (tx.Order, tx.OrderLine),
                 'quote': (tx.Quote, tx.QuoteLine), 'workorder': (tx.WorkOrder, tx.WorkOrderLine)}[doc_key]
    doc = Doc.objects.create(ida=f'{doc_key[:2].upper()}-ZERO-{Doc.objects.count()}', status=status)
    cost = {} if unit is None else {'unit': unit}
    return Line.objects.create(**{doc_key: doc}, line_number=10, item_fk=item,
                               item={'item_id': item.pk, 'ida_item': item.ida}, quantity={'active': 2},
                               cost=cost, **line_fields)


@pytest.mark.parametrize('doc_key', ['purchase', 'order', 'quote', 'workorder'])
def test_an_open_line_stored_at_no_cost_on_an_item_that_has_one_is_listed_for_the_users(doc_key):
    """Stored at 0 by the code before the fill, such a line is received or built at 0 and the
    layer and the average follow. Nothing rewrites it (a typed 0 looks the same): it is listed."""
    from apps.core.services.balance_checker import check_balances
    from apps.products.models import Item
    costed = Item.objects.create(name='Costed', ida='ZC-1', cost={'standard': 40, 'last': 45})
    free = Item.objects.create(name='Free', ida='ZC-2')
    zero = _line_at(doc_key, 0, costed)
    unset = _line_at(doc_key, None, costed)
    _line_at(doc_key, 12, costed)                               # has a cost
    _line_at(doc_key, 0, free)                                  # the item costs nothing either
    _line_at(doc_key, 0, costed, status='complete')             # closed: it flows nowhere now
    _line_at(doc_key, 0, costed, status='canceled')
    done = _line_at(doc_key, 0, costed)
    type(done).objects.filter(pk=done.pk).update(quantity={'active': 2, 'is_complete': True})

    result = check_balances(scope=('inventory',))

    listed = [f for f in result['findings'] if f['check'] == 'line_cost_zero']
    assert sorted(f['record_id'] for f in listed) == sorted([zero.pk, unset.pk])
    one = next(f for f in listed if f['record_id'] == zero.pk)
    assert one['model'] == f'{doc_key}_line' and one['field'] == 'cost.unit'
    assert (one['have'], one['expect']) == (0.0, 45.0) and one['ida'] in one['message']
    assert 'ZC-1 costs 45' in one['message'] and 'Set the cost' in one['message']      # it coaches
    assert result['counts']['line_cost_zero'] == 2 and result['checked']['line_costs']['lines'] >= 5
    zero.refresh_from_db()
    assert zero.cost == {'unit': 0} or not zero.cost.get('unit')                      # read-only: nothing rewritten


def _advised():
    from apps.core.services.balance_checker import check_balances
    return [f['record_id'] for f in check_balances(scope=('inventory',))['findings'] if f['check'] == 'line_cost_zero']


@pytest.mark.parametrize('line_type, active', [('count', 14), ('count', 15), ('adjust', -1)])
def test_a_correction_that_found_no_stock_needs_no_cost(line_type, active, chart_of_accounts):
    """What it took out is valued from the layers, and its save gives it no cost. Workorder 1012-wo took 1 out, posted at
    4.50, and was advised to have a cost set on a line nobody can change (live test 2027-01-01)."""
    from apps.accounts.models import GlJournal
    from apps.accounts.services.journalize import journalize_workorder
    from tests.test_stock_count_workorder import _count, _count_wo
    from tests.test_stock_layers_follow_sales import _stocked
    item, _ = _stocked()                                        # 15 on hand, the oldest at 1.00
    wo = _count_wo(status='released')
    line = _count(wo, item, active, line_type=line_type, cost=0, reason='One is broken')
    line.refresh_from_db()
    assert not line.cost.get('unit') and _advised() == []
    journalize_workorder(wo.pk)
    posted = sorted(float(r.debit or 0) for r in GlJournal.objects.filter(source_model='workorder', source_id=wo.pk))
    assert posted == ([] if active == 15 else [0, 1]) and _advised() == []


def test_a_correction_that_found_stock_at_no_cost_is_still_listed():
    from apps.transactions.models import WorkOrderLine
    from tests.test_stock_count_workorder import _count, _count_wo
    from tests.test_stock_layers_follow_sales import _stocked
    item, _ = _stocked()
    found = [_count(_count_wo(status='released'), item, 18), _count(_count_wo(status='released'), item, 2, line_type='adjust', reason='Found')]
    assert _advised() == []                                 # each came in at a cost
    WorkOrderLine.objects.filter(pk__in=[l.pk for l in found]).update(cost={'unit': 0})
    assert sorted(_advised()) == sorted(l.pk for l in found)


def test_lines_at_no_cost_are_data_to_fix_and_no_imbalance():
    from apps.core.services.balance_checker import check_balances
    from apps.products.models import Item
    costed = Item.objects.create(name='Costed', ida='ZC-3', cost={'standard': 40, 'last': 45})
    _line_at('quote', 0, costed)
    result = check_balances(scope=('inventory',), item_id=costed.pk)
    assert [f['check'] for f in result['findings']] == ['line_cost_zero'] and result['balanced'] is True


# ── the faults found while making the check a report (m18, round 2) ──

def _void_invoice(customer, ida='ZZ-VOID'):
    """A void invoice, not journalized, that still shows 30.00 as its balance: ended before the rule."""
    from apps.transactions.models import Invoice
    void = Invoice.objects.create(ida=ida, customer_id=customer.pk, totals={'total': 30, 'balance': 30})
    Invoice.objects.filter(pk=void.pk).update(status='void')
    return void


def _ended(result):
    return [f['record_id'] for f in result['findings'] if f['check'] == 'document.ended_but_counted']


def test_ended_documents_are_checked_by_a_money_run_and_once_by_the_whole_run():
    from apps.core.services.balance_checker import check_balances
    from apps.orgs.models import Customer
    void = _void_invoice(Customer.objects.create(company='zz Ended'))
    for scope in (('cash', 'gl'), ('cash',), ('gl',), ('inventory',)):
        assert _ended(check_balances(scope=scope)) == [void.pk], scope
    assert _ended(check_balances()) == [void.pk]                               # once
    assert 'ended_documents' not in check_balances(scope=('packages', 'pending'))['checked']


def test_a_figure_that_cannot_be_read_is_a_finding_and_never_zero():
    from apps.core.models import Pending
    from apps.core.services import balance_checker as bc
    from apps.products.models import Item
    assert bc._d(None) == 0 and bc._d('') == 0 and bc._d('12.50') == bc.Decimal('12.50')
    for unreadable in ('abc', 'NaN', 'Infinity', True):
        with pytest.raises(bc.Unreadable):
            bc._d(unreadable)
    assert bc.COULD_NOT_READ not in bc.ADVISORY and bc.COULD_NOT_READ in bc.EXPLAINED
    bad, off = Item.objects.create(name='zz unreadable', ida='ZZ-BAD'), Item.objects.create(name='zz off', ida='ZZ-OFF')
    Item.objects.filter(pk=bad.pk).update(quantity={'on_hand': 'abc', 'available': 0})
    Item.objects.filter(pk=off.pk).update(quantity={'on_hand': 5, 'available': 5})
    result = bc.check_balances(scope=('inventory',))
    unread, = [f for f in result['findings'] if f['check'] == bc.COULD_NOT_READ]
    assert not result['balanced'] and (unread['model'], unread['record_id'], unread['ida']) == ('item', bad.pk, 'ZZ-BAD')
    assert "'abc'" in unread['message'] and not [f for f in result['findings'] if f['record_id'] == bad.pk and f is not unread]
    assert {f['check'] for f in result['findings'] if f['record_id'] == off.pk} >= {'inventory.pending_journal'}   # the next item is still read
    # a figure inside a sum: the sum is not known, so its area says it could not run
    stuck = Pending.objects.create(model_name='item', record_id=str(off.pk), purpose='inventory-qty-change', dt_processed=1, changes={'on_hand': 1})
    Pending.objects.filter(pk=stuck.pk).update(changes={'on_hand': 'xyz'})
    result = bc.check_balances(scope=('inventory',))
    stopped, = [f for f in result['findings'] if f['check'] == bc.COULD_NOT_RUN]
    assert stopped['model'] == 'inventory' and "'xyz'" in stopped['message'] and not result['balanced']


def test_stored_aging_is_judged_as_of_the_companys_day(monkeypatch):
    from datetime import date
    from apps.accounts.services import ledger_balance
    from apps.core.models import Setting
    from apps.core.services.balance_checker import check_stored_balances
    from apps.orgs.models import Customer
    company = Setting.objects.get(purpose='wc:company_profile')
    Setting.objects.filter(pk=company.pk).update(config={**(company.config or {}), 'regional': {'timezone': 'Pacific/Kiritimati'}})   # UTC+14
    customer = Customer.objects.create(company='zz Aged')
    Customer.objects.filter(pk=customer.pk).update(financial={'summary': {'dt_computed': '2026-12-30T12:00:00Z', 'receivable': 5}})
    asked = []
    worked_out = ledger_balance.work_out_balances
    monkeypatch.setattr(ledger_balance, 'work_out_balances', lambda org, as_of=None: asked.append(as_of) or worked_out(org, as_of))
    check_stored_balances(customer.pk)
    assert asked == [date(2026, 12, 31)]                    # noon UTC on the 30th is the 31st there, whatever zone the server keeps


def test_figures_in_a_message_are_written_as_money_not_as_floats():
    from apps.core.services.balance_checker import check_stored_balances
    from apps.orgs.models import Customer
    from apps.transactions.models import Cash
    customer = Customer.objects.create(company='zz Money')
    cash = Cash.objects.create(ida='ZZ-M', customer_id=customer.pk, amount=100, available=100)
    Cash.objects.filter(pk=cash.pk).update(available=40)
    said = ' '.join(f['message'] for f in check_stored_balances(customer.pk))
    assert 'as 100.00; its records say 40.00' in said and '100.0;' not in said and '40.0.' not in said


def _packed(quantity, ordered=3):
    from apps.transactions.models import Order, OrderLine, Package
    order = Order.objects.create(ida=f'ZZ-P{Order.objects.count()}', status='released')
    line = OrderLine.objects.create(order=order, line_number=10, quantity={'active': ordered})
    Package.objects.create(order_id=order.pk, status='closed', contents={'items': [{'line_id': line.pk, 'quantity': quantity}]})
    return line


def test_packages_are_compared_as_the_other_checks_compare():
    from apps.core.services.balance_checker import TOLERANCE, check_packages
    within, over = _packed(3.00005), _packed(3.5)
    assert float(TOLERANCE) > 0.00005
    findings, _ = check_packages()
    found, = findings                                                           # within the tolerance of every check: no finding
    assert (found['record_id'], found['check'], found['have'], found['expect'], found['gap']) == (over.pk, 'package.more_than_ordered', 3.5, 3.0, 0.5)
    assert 'has 3.5 in packages and 3 ordered' in found['message'] and within.pk != over.pk


def test_a_run_narrowed_to_one_customer_says_what_it_did_not_narrow(capsys):
    from django.core.management import call_command
    from apps.core.services.balance_checker import check_balances
    from apps.orgs.models import Customer
    ours, theirs = Customer.objects.create(company='zz Ours'), Customer.objects.create(company='zz Theirs')
    mine, other = _void_invoice(ours, 'ZZ-V1'), _void_invoice(theirs, 'ZZ-V2')
    whole = check_balances()
    assert (whole['narrowed_to'], whole['ran_whole'], whole['not_run']) == ({}, [], []) and _ended(whole) == [mine.pk, other.pk]
    result = check_balances(org_id=ours.pk)
    assert result['narrowed_to'] == {'org_id': ours.pk} and _ended(result) == [mine.pk]             # ended documents are narrowed too
    assert result['ran_whole'] == ['inventory', 'line_costs', 'pending', 'gl'] and result['not_run'] == []
    assert {f['record_id'] for f in result['findings'] if f['model'] == 'org'} <= {ours.pk}
    item = _received()
    result = check_balances(item_id=item.pk)
    assert result['narrowed_to'] == {'item_id': item.pk} and result['ran_whole'] == []
    assert result['not_run'] == ['ended_documents', 'cash', 'gl']
    capsys.readouterr()
    with pytest.raises(SystemExit):
        call_command('check_balances', '--org-id', str(ours.pk))
    said = capsys.readouterr().out
    assert f'for org {ours.pk} only' in said and 'checked whole, not narrowed: inventory, line_costs, pending, gl' in said
    call_command('check_balances', '--item-id', str(item.pk))
    said = capsys.readouterr().out
    assert f'BALANCED for item {item.pk} only' in said and 'not run: ended_documents, cash, gl' in said


def test_stock_on_an_untracked_item_is_written_as_quantities_not_as_floats():
    from apps.core.services.balance_checker import check_inventory
    from apps.products.models import Item
    item = Item.objects.create(name='zz untracked', ida='ZZ-NT', flags={'not_tracked': True})
    Item.objects.filter(pk=item.pk).update(quantity={'on_hand': 5})
    said, = [f['message'] for f in check_inventory(item.pk)[0] if f['check'] == 'inventory.not_tracked_stock']
    assert 'holds on_hand 5 in its buckets and 0 in layers' in said and '5.0' not in said
