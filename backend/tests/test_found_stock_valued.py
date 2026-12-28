"""item~value_found: found stock that came in at a cost of 0 on live data is given its cost once, and the
stock, the sales already made from it and the journal take it (Bill, 2026-12-28, Q797: "In real data, we
should report these to users to clean up"; review of fix/rulings2, R4: adjusting out and in after a part sale
opened a shortage and left the sale at 0)."""
import pytest

from apps.core.models import Contact
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from tests.command_roles import shipped_access  # noqa: F401
from tests.test_stock_count_workorder import _layer_unit, _never_bought, _saved_through_the_door, _told
from tests.test_stock_layers_follow_sales import (_balanced, _consumed, _invoice, _line, _on_hand, _open_deficit,
                                                  _set)

pytestmark = pytest.mark.django_db
COGS, INVENTORY = '5000-cost_of_goods_sold', '1200'


@pytest.fixture
def books(chart_of_accounts, shipped_access):  # noqa: F811
    return Actor(user=Contact.objects.create(email='books@example.com', role='accounting', is_staff=True))


def _part_sold(found=4, sold=3):
    item = _never_bought()
    line, _said = _saved_through_the_door(item, 'adjust', found)
    invoice = _invoice(status='released', terms='N30')
    return item, line, invoice, _line(invoice, item, sold)


def _run_as(actor, verb, model, pk, body=None):
    """The command, on records at the level the company's own people see."""
    from apps.products.models import Item
    from apps.transactions.models import Invoice, WorkOrder
    for made in (Item, Invoice, WorkOrder):
        made.objects.update(security_level=1)
    return run_command(actor, verb, model, pk, body or {})


def _value(actor, item, unit_cost=6, **more):
    return _run_as(actor, 'value_found', 'item', item.pk, {'unit_cost': unit_cost, **more})


def _rows(document):
    from apps.accounts.models import GlJournal
    return list(GlJournal.objects.filter(source_id=document.pk, source_model__startswith=document._meta.model_name)
                .order_by('id').values('id', 'account', 'debit', 'credit', 'source_model', 'reversal_of', 'dt_document'))


def _net(document, account):
    return sum((r['debit'] or 0) - (r['credit'] or 0) for r in _rows(document) if r['account'].startswith(account))


def test_a_part_sale_takes_the_cost_and_opens_no_shortage(books):
    item, line, _invoice_, sale = _part_sold()
    [action] = _told(item)
    assert 'Value Found Stock' in action.description['en'] and 'item~value_found' in action.description['en']
    done = _value(books, item)
    line.refresh_from_db(); item.refresh_from_db()
    assert line.cost['unit'] == _layer_unit(line) == item.cost['avg'] == 6
    [consumed] = _consumed(sale)
    assert (consumed['cost'], consumed['layers'][0]['unit_cost'], consumed['layers'][0]['unit_cost_was']) == (18, 6, 0)
    assert (_on_hand(item), _open_deficit(item)) == (1, 0) and _balanced(item)
    assert done['action_completed'] and not _told(item)
    assert (done['posted_again'], done['left_for_accounting']) == ([], [])
    action.refresh_from_db()
    assert action.status == 'complete' and any('valued' in e['mgs'] for e in action.comments['process'])
    _set(sale, 1)                                                 # a later return comes back at the same cost
    assert sum(c['cost'] for c in _consumed(sale)) == 6 and _balanced(item)


def test_a_sale_not_posted_yet_posts_at_the_cost(books):
    item, line, invoice, _sale = _part_sold()
    _value(books, item)
    _run_as(books, 'journalize', 'invoice', invoice.pk, {})
    assert _net(invoice, COGS) == 18
    _run_as(books, 'journalize', 'workorder', line.workorder_id, {})
    assert _net(line.workorder, INVENTORY) == 24


def test_posted_documents_are_reversed_and_posted_again(books):
    item, line, invoice, _sale = _part_sold()
    _run_as(books, 'journalize', 'invoice', invoice.pk, {})
    _run_as(books, 'journalize', 'workorder', line.workorder_id, {})
    before, revenue = _rows(invoice), _net(invoice, '4000')
    assert _net(invoice, COGS) == 0 and not _rows(line.workorder)
    done = _value(books, item)
    assert len(done['posted_again']) == 2 and not done['left_for_accounting'], done
    after = _rows(invoice)
    assert after[:len(before)] == before, 'a posted row is never edited'
    assert {r['reversal_of'] for r in after if r['reversal_of']} == {r['id'] for r in before}
    assert (_net(invoice, COGS), _net(invoice, '4000')) == (18, revenue)
    assert _net(line.workorder, INVENTORY) == 24
    invoice.refresh_from_db(); line.workorder.refresh_from_db()
    assert invoice.dt_journaled and line.workorder.dt_journaled
    assert not _told(item)


@pytest.mark.parametrize('held', ['locked', 'closed'])
def test_a_document_locked_or_in_a_closed_period_is_left_and_named(books, held, monkeypatch):
    from apps.core.services.verbs import open_admin_actions
    item, _line_, invoice, sale = _part_sold()
    _run_as(books, 'journalize', 'invoice', invoice.pk, {})
    if held == 'locked':
        boss = Actor(user=Contact.objects.create(email='boss@example.com', role='admin', is_staff=True))
        _run_as(boss, 'lock', 'invoice', invoice.pk, {'reason': 'audited'})
    else:
        from apps.accounts.services import period_close
        last = max(r['dt_document'] for r in _rows(invoice))
        monkeypatch.setattr(period_close, 'closed_through', lambda: last)
    before = _rows(invoice)
    done = _value(books, item)
    [left] = done['left_for_accounting']
    assert (invoice.ida or str(invoice.pk)) in left and ('locked by hand' if held == 'locked' else 'period is closed') in left
    assert _rows(invoice) == before, 'nothing of it was posted'
    assert _consumed(sale)[0]['cost'] == 18 and not _told(item)
    [action] = open_admin_actions(refs__found_cost_to_post__item_id=item.pk)
    assert left in action.description['en'] and any('Left for accounting' in m for m in done['messages'])


def test_a_build_from_the_stock_is_named_not_changed(books):
    from tests.test_workorder_build import _bom, _item, _layer_cost, _run, _wo
    item, cart = _never_bought(), _item('Cart')
    _saved_through_the_door(item, 'adjust', 4)
    _bom(cart, item, '3')
    wo, built = _wo(cart, 1)
    _run('expand', wo, line_id=built.pk, depth=1)
    _run('complete', wo)
    was = _layer_cost(built)
    [left] = _value(books, item)['left_for_accounting']
    assert (wo.ida or str(wo.pk)) in left and 'keeps its cost' in left
    assert _layer_cost(built) == was


def test_two_finds_worth_different_costs_are_valued_line_by_line(books):
    item = _never_bought()
    first, _said = _saved_through_the_door(item, 'adjust', 2)
    second, _said = _saved_through_the_door(item, 'adjust', 3)
    done = _value(books, item, 4, line=first.pk)
    assert (_layer_unit(first), _layer_unit(second)) == (4, 0)
    assert not done['action_completed'] and len(_told(item)) == 1
    assert _value(books, item, 7)['action_completed']
    assert (_layer_unit(first), _layer_unit(second)) == (4, 7)
    refused = _refused(books, item, 9)
    assert refused.code == 'nothing_at_zero' and (_layer_unit(first), _layer_unit(second)) == (4, 7)


def _refused(actor, item, unit_cost):
    with pytest.raises(Refused) as refused:
        _value(actor, item, unit_cost)
    return refused.value


def test_a_cost_above_zero_from_accounting_or_an_admin(books):
    item = _never_bought()
    line, _said = _saved_through_the_door(item, 'adjust', 2)
    assert {_refused(books, item, bad).code for bad in (0, -1, None, 'six', 'NaN', 'Infinity', 0.00001)} == {'unit_cost_needed'}
    for role in ('sales', 'warehouse'):
        who = Actor(user=Contact.objects.create(email=f'{role}@example.com', role=role, is_staff=True))
        assert _refused(who, item, 6).status == 403
    assert _layer_unit(line) == 0
