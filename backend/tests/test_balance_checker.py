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


def test_lines_at_no_cost_are_data_to_fix_and_no_imbalance():
    from apps.core.services.balance_checker import check_balances
    from apps.products.models import Item
    costed = Item.objects.create(name='Costed', ida='ZC-3', cost={'standard': 40, 'last': 45})
    _line_at('quote', 0, costed)
    result = check_balances(scope=('inventory',), item_id=costed.pk)
    assert [f['check'] for f in result['findings']] == ['line_cost_zero'] and result['balanced'] is True
