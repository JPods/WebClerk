"""No save types a stock figure, and no save or delete rewrites the Pendings that explain one
(Bill, 2026-12-17, Q306).

The agent role may edit every field of an item and of a Pending, so an agent login could set
quantity.on_hand or cost.avg with nothing recorded, rewrite what an applied Pending said, or
delete it. The stock services write past the door and keep working.
"""
import pytest

from apps.core.models import Contact, Pending
from apps.core.services.delete import delete_record
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.products.models import Item
from tests.test_stock_count_workorder import _count, _count_wo
from tests.test_stock_layers_follow_sales import _balanced, _on_hand, _stocked

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_client(client, admin_user):
    """pytest-django's admin, signed in by token: the API knows no browser session (Q563)."""
    from tests.utils import sign_in
    return sign_in(client, admin_user)


@pytest.fixture(params=['agent', 'admin', 'superuser'])
def actor(request):
    user = Contact.objects.create(email=f'stock-{request.param}@example.com', role=request.param)
    return Actor(user=user, kind='user')


def _save(actor, record, model, **payload):
    type(record).objects.filter(pk=record.pk).update(security_level=1)      # an agent sees level 1 up
    record.refresh_from_db()
    return save_record(actor, payload, model_key=model, record_id=record.pk, expected_version=record.version)


@pytest.mark.parametrize('payload, named', [
    ({'quantity': {'on_hand': 500}}, 'quantity.on_hand'),
    ({'quantity.on_hand': 500}, 'quantity.on_hand'),
    ({'quantity': {'allocated': 3}}, 'quantity.allocated'),
    ({'quantity': {'on_po': 40}}, 'quantity.on_po'),
    ({'cost': {'avg': 0.01}}, 'cost.avg'),
])
def test_a_stock_figure_typed_on_an_item_is_refused(actor, payload, named):
    item, _ = _stocked()
    before = Item.objects.values('quantity', 'cost').get(pk=item.pk)
    pendings = Pending.objects.count()
    if actor.role == 'agent' and named.startswith('cost.'):
        # An agent's lists name no cost (Q628): the figure is not read from the payload at all.
        _save(actor, item, 'item', **payload)
    else:
        with pytest.raises(Refused) as refused:
            _save(actor, item, 'item', **payload)
        assert refused.value.code == 'stock_changes_with_movements'
        assert refused.value.details['fields'] == [named]
        assert 'count workorder' in refused.value.message
    assert Item.objects.values('quantity', 'cost').get(pk=item.pk) == before
    assert Pending.objects.count() == pendings


def test_a_new_item_is_not_born_with_stock(actor):
    with pytest.raises(Refused) as refused:
        save_record(actor, {'name': 'Born stocked', 'quantity': {'on_hand': 100}}, model_key='item')
    assert refused.value.code == 'stock_changes_with_movements'


def test_what_a_person_does_set_on_an_item_still_saves(actor):
    """The form sends a changed JSON field whole, stock figures included: an echo is no change."""
    item, _ = _stocked()
    item.refresh_from_db()
    echoed = {**item.quantity, 'on_hand': str(item.quantity['on_hand']), 'min': 5, 'max': 50}
    _save(actor, item, 'item', quantity=echoed, cost={**item.cost, 'standard': 4.25})
    item.refresh_from_db()
    assert (item.quantity['min'], item.quantity['max'], item.quantity['on_hand']) == (5, 50, 15)
    # The standard cost is set by someone who views cost; an agent's lists name none (Q628).
    assert item.cost.get('standard') == (None if actor.role == 'agent' else 4.25)


def _applied():
    item, _ = _stocked()
    _count(_count_wo(), item, 12)
    pending = Pending.objects.filter(model_name='item', record_id=str(item.pk)).order_by('-pk').first()
    assert pending.dt_processed and _on_hand(item) == 12
    return item, pending


@pytest.mark.parametrize('payload', [
    {'changes': {'on_hand': -1}}, {'dt_processed': 0}, {'purpose': 'log-write'}, {'record_id': '999999'},
])
def test_a_stock_pending_is_not_rewritten(actor, payload):
    _item, pending = _applied()
    before = Pending.objects.values('changes', 'dt_processed', 'purpose', 'record_id').get(pk=pending.pk)
    with pytest.raises(Refused) as refused:
        _save(actor, pending, 'pending', **payload)
    # dt_processed is a system field: the door refuses it on every record, before the hooks.
    assert refused.value.code in ('stock_pending_is_the_record', 'system_field')
    assert Pending.objects.values('changes', 'dt_processed', 'purpose', 'record_id').get(pk=pending.pk) == before


def test_a_stock_pending_is_not_made_by_hand(actor):
    item, _ = _stocked()
    with pytest.raises(Refused) as refused:
        save_record(actor, {'purpose': 'inventory-qty-change', 'record_id': str(item.pk),
                            'changes': {'on_hand': 100}}, model_key='pending')
    assert refused.value.code == 'stock_pending_is_the_record'
    assert _on_hand(item) == 15


def test_a_pending_is_not_deleted(actor):
    _item, pending = _applied()
    with pytest.raises(Refused) as refused:
        delete_record(actor, 'pending', pending.pk)
    assert refused.value.code in ('pending_is_permanent', 'delete_not_permitted')
    assert Pending.objects.filter(pk=pending.pk).exists()


def test_the_stock_services_still_move_stock():
    item, _pending = _applied()
    assert _balanced(item)
    item.refresh_from_db()
    assert item.cost['avg'] > 0


def test_the_api_answers_with_the_way_to_do_it(admin_client):
    item, _ = _stocked()
    item.refresh_from_db()
    answer = admin_client.put(f'/wcapi/item/{item.pk}/', {'quantity': {'on_hand': 500}},
                              content_type='application/json')
    assert answer.status_code == 409, answer.content
    assert answer.json()['error']['code'] == 'stock_changes_with_movements'
    assert _on_hand(item) == 15
