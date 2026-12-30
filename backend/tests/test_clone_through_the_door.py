"""<any>~clone: the copy made through the door as the person acting (the lead, 2026-11-29)."""
from unittest import mock

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.models.log import Log
from tests.command_roles import login, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


def _client(role='admin'):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def order():
    from apps.orgs.models import Customer
    from apps.products.models import Item
    from apps.transactions.models import Order, OrderLine
    customer = Customer.objects.create(company='Clone Co')
    item = Item.objects.create(name='Widget', ida='CL-1', quantity={'on_hand': 50, 'on_so': 0})
    o = Order.objects.create(customer_id=customer.pk, security_level=1, status='complete', terms='N30')
    OrderLine.objects.create(order=o, line_number=10, item={'item_id': item.pk, 'ida': 'CL-1'}, item_fk=item,
                             quantity={'active': 3, 'is_complete': True},
                             price={'unit': 10.0, 'precision': 2, 'is_fixed': True})
    Order.objects.filter(pk=o.pk).update(dt_journaled=123)          # journalized after its lines
    o.refresh_from_db()
    item.refresh_from_db()
    item.quantity = {**(item.quantity or {}), 'on_so': 0}
    item.save()
    return o, item


def test_a_clone_is_a_fresh_document_with_its_lines_through_the_door(order):
    o, item = order
    from apps.core.services.behaviours import behaviour_for
    cls = type(behaviour_for('order'))
    with mock.patch.object(cls, 'before_clone', create=True) as before, \
         mock.patch.object(cls, 'after_clone', create=True) as after:
        response = _client().post(f'/wcapi/order/{o.pk}/clone/', {}, format='json')
    assert response.status_code == 200, response.content
    assert before.call_count == 1 and after.call_count == 1
    result = response.json()['data']['result']
    from apps.transactions.models import Order
    copy = Order.objects.get(pk=result['clone_id'])
    # Who it is for comes along; its terms are what a new order for that customer gets, not the source's N30
    # (Bill, 2026-12-30; tests/test_clone_header_as_entered.py). This customer has none, nor has the company here.
    assert copy.pk != o.pk and copy.customer_id == o.customer_id and not copy.terms
    assert copy.status == 'planned' and copy.dt_journaled == 0 and not copy.parent_id
    from apps.transactions.services.validate_status import TRANSITIONS
    assert 'released' in TRANSITIONS['order'][copy.status]                 # its lifecycle goes on from there
    assert copy.refs['cloned_from'] == {'model': 'order', 'id': o.pk, 'ida': o.ida or ''}
    [line] = list(copy.lines.all())
    assert line.quantity['active'] == 3 and line.quantity['remaining'] == 3 and not line.quantity.get('is_complete')
    # Priced as a line entered today is, a price fixed on the source included (Bill, Q885 and Q891).
    from apps.products.services.price_resolver import resolve_price
    today = float(resolve_price(item, customer_id=copy.customer_id, qty=3, level=copy.price_level).price)
    assert line.price['unit'] == today != 10.0 and not line.price.get('is_fixed')
    item.refresh_from_db()
    assert item.quantity['on_so'] == 3                                     # the new line commits, as a person's would
    assert Log.objects.filter(purpose='audit', model_name__iexact='order', record_id=copy.pk).exists()


def test_what_the_role_may_not_write_is_named_not_copied(order):
    """A document's header now takes only who it is for from its source, so the case is the document's own discount,
    which a role that may not write allocations does not get, and is told."""
    from tests.test_order_commands import _grant
    from apps.transactions.models import Order
    o, _item = order
    Order.objects.filter(pk=o.pk).update(allocations={'discount_percent': 5.0})
    _grant('order', 'sales', {'view': ['@all'], 'edit': ['customer_id', 'status', 'terms'],
                              'scope': {}, 'create': True})
    response = _client('sales').post(f'/wcapi/order/{o.pk}/clone/', {'include_children': False}, format='json')
    assert response.status_code == 200, response.content
    result = response.json()['data']['result']
    copy = Order.objects.get(pk=result['clone_id'])
    assert copy.customer_id == o.customer_id and not (copy.allocations or {}).get('discount_percent')
    assert result['not_saved'] == ['allocations.discount_percent']         # named, not silent


def test_a_clone_needs_the_create_right_and_leaves_nothing_when_refused(order):
    from tests.test_order_commands import _grant
    from apps.transactions.models import Order
    o, _item = order
    before = Order.objects.count()
    _grant('order', 'support', {'view': ['@all'], 'edit': ['status'], 'scope': {}, 'create': False})
    response = _client('support').post(f'/wcapi/order/{o.pk}/clone/', {}, format='json')
    assert response.status_code == 403 and 'create_not_permitted' in str(response.content)
    assert Order.objects.count() == before


def test_an_action_clone_is_not_born_complete():
    from apps.core.models.action import Action
    a = Action.objects.create(purpose='general', status='complete', action={'en': 'Call back'}, security_level=1)
    response = _client().post(f'/wcapi/action/{a.pk}/clone/', {}, format='json')
    assert response.status_code == 200, response.content
    copy = Action.objects.get(pk=response.json()['data']['result']['clone_id'])
    from apps.core.services.record_clone import first_status
    assert copy.action == {'en': 'Call back'} and copy.status != 'complete'
    assert copy.status == (first_status('action') or copy.status)


def test_a_copy_that_would_lack_a_required_value_is_refused_and_nothing_is_made(order):
    from tests.test_order_commands import _grant
    from apps.transactions.models import Order
    from apps.core.services import record_clone
    o, _item = order
    before = Order.objects.count()
    _grant('order', 'sales', {'view': ['@all'], 'edit': ['status', 'terms'], 'scope': {}, 'create': True})
    with mock.patch.object(record_clone, '_required', return_value={'customer_id'}):
        response = _client('sales').post(f'/wcapi/order/{o.pk}/clone/', {'include_children': False}, format='json')
    assert response.status_code == 403 and 'clone_incomplete' in str(response.content)
    assert 'customer_id' in response.json()['message']
    assert Order.objects.count() == before                                 # the record `new` made is gone too


def test_an_item_with_stock_is_copied_without_what_is_counted():
    from decimal import Decimal

    from apps.products.models import Item
    item = Item.objects.create(name='Bolt', ida='BOLT-1', uom='EA')
    Item.objects.filter(pk=item.pk).update(
        quantity={'on_hand': 7, 'available': 7}, annual_turns=Decimal('3.50'), margin_velocity=Decimal('1.2500'),
        velocity_category='star',
        cost={**item.cost, 'standard': 2.0, 'avg': 2.5, 'last': 2.6, 'history': [{'avg': 2.5}]},
        price={**item.price, 'base': 9.0})
    from apps.core.services.door import Actor
    from apps.core.services.record_clone import clone
    admin = Contact.objects.create(email='copier@example.com', role='admin')
    item.refresh_from_db()
    copy = Item.objects.get(pk=clone(Actor(user=admin, kind='user'), 'item', item)['clone_id'])
    assert copy.name == 'Bolt' and copy.uom == 'EA'
    assert copy.price['base'] == 9.0 and copy.cost['standard'] == 2.0       # what a person sets is kept
    assert not any(copy.quantity.get(k) for k in ('on_hand', 'available'))
    assert not copy.cost.get('avg') and not copy.cost.get('last')
    assert {'avg': 2.5} not in copy.cost['history']                         # its history is its own
    assert copy.annual_turns == 0 and copy.margin_velocity == 0 and not copy.velocity_category
    item.refresh_from_db()
    assert item.quantity['on_hand'] == 7


@pytest.mark.parametrize('model_key', ['purchase', 'workorder'])
def test_a_buy_side_document_whose_line_has_an_item_is_cloned(model_key):
    """Its lines carry a cost and no selling price: the copy is not priced for a customer
    (review of fix/w11: both answered 500, and nothing was made). Its cost is the item's today, as a
    line entered today gets, not the source line's (Bill, Q885)."""
    from apps.orgs.models import Vendor
    from apps.products.models import Item
    from apps.transactions.models import Purchase, PurchaseLine, WorkOrder, WorkOrderLine
    item = Item.objects.create(name='Bought part', ida=f'CL-{model_key}', quantity={'on_hand': 5})
    Item.objects.filter(pk=item.pk).update(cost={**item.cost, 'standard': 3.0, 'avg': 3.0, 'last': 3.0})
    held = {'item_id': item.pk, 'ida_item': item.ida, 'description': item.name}
    if model_key == 'purchase':
        source = Purchase.objects.create(vendor_id=Vendor.objects.create(company='Clone Supplier').pk,
                                         security_level=1, terms='N30')
        PurchaseLine.objects.create(purchase=source, line_number=10, item=held, item_fk=item,
                                    quantity={'active': 4}, cost={'unit': 2.5})
    else:
        source = WorkOrder.objects.create(security_level=1)
        WorkOrderLine.objects.create(workorder=source, line_number=10, item=held, item_fk=item,
                                     quantity={'active': 4}, cost={'unit': 2.5})

    response = _client().post(f'/wcapi/{model_key}/{source.pk}/clone/', {}, format='json')

    assert response.status_code == 200, response.content
    result = response.json()['data']['result']
    assert result['lines_cloned'] == 1 and result['repriced'] == []
    copy = type(source).objects.get(pk=result['clone_id'])
    [line] = list(copy.lines.all())
    from apps.products.services.price_resolver import resolve_cost
    assert copy.pk != source.pk and line.quantity['active'] == 4
    assert line.cost['unit'] == float(resolve_cost(item.pk).unit) == 3.0


def test_an_invoice_is_cloned_and_writes_what_its_clone_declares():
    from apps.orgs.models import Customer
    from apps.products.models import Item
    from apps.transactions.models import Invoice, InvoiceLine
    item = Item.objects.create(name='Billed part', ida='CL-INV', quantity={'on_hand': 9})
    source = Invoice.objects.create(customer_id=Customer.objects.create(company='Clone Buyer').pk,
                                    security_level=1, terms='N30')
    InvoiceLine.objects.create(invoice=source, line_number=10, item_fk=item, quantity={'active': 2},
                               item={'item_id': item.pk, 'ida_item': item.ida},
                               price={'unit': 12.0, 'precision': 2, 'is_fixed': True})

    response = _client().post(f'/wcapi/invoice/{source.pk}/clone/', {}, format='json')

    assert response.status_code == 200, response.content
    copy = Invoice.objects.get(pk=response.json()['data']['result']['clone_id'])
    [line] = list(copy.lines.all())
    from apps.products.services.price_resolver import resolve_price
    today = float(resolve_price(item, customer_id=copy.customer_id, qty=2, level=copy.price_level).price)
    assert copy.pk != source.pk and line.quantity['active'] == 2 and line.price['unit'] == today


def test_an_owner_clones_an_order_that_holds_what_the_door_gives_every_order(order):
    """Browser pass 2026-12-26, defect 3: Clone answered 403 for the owner on every order and quote.
    A superuser's edit list names each field whole, so the copy offered prefs and shipping as they
    stood, and the check of a document saved with its lines read the role block's leaves alone:
    prefs.search, shipping.ship_to and the like are under no leaf. The earlier tests clone as role
    admin, whose list is leaves, so the same values were left out before the check saw them."""
    from tests.utils import sign_in
    from apps.transactions.models import Order
    o, _item = order
    Order.objects.filter(pk=o.pk).update(
        prefs={'tags': [], 'pinned': False, 'search': [], 'userdefined': {}},
        shipping={'packages': [], 'ship_to': {'company': 'Clone Co', 'city_state_zip': 'Tulsa, OK 74112'}})
    owner = Contact.objects.create_superuser(email='owner-clone@example.fake', name_first='O', name_last='Owner')
    client = sign_in(APIClient(), owner)
    response = client.post(f'/wcapi/order/{o.pk}/clone/', {}, format='json')
    assert response.status_code == 200, response.content
    copy = Order.objects.get(pk=response.json()['data']['result']['clone_id'])
    # It is made, with its line. Its shipping is a new order's, not the source's (Bill, 2026-12-30).
    assert copy.lines.count() == 1 and (copy.shipping or {}).get('ship_to', {}).get('company') != 'Clone Co'


def test_a_superuser_saves_with_its_lines_what_it_saves_without_them(order):
    """The one list: what the door keeps for a superuser (every field, whole) is what the check of
    a document saved with its lines admits. A line's own fields are still its listed leaves."""
    from apps.core.services.door import Actor
    from apps.transactions.views.wcapi import _not_enumerated
    owner = Actor(user=Contact.objects.create_superuser(email='owner-save@example.fake', name_first='O', name_last='Owner'))
    admin = Actor(user=Contact.objects.create(email='admin-save@example.fake', role='admin'))
    header = {'prefs': {'search': [], 'userdefined': {}}, 'shipping': {'ship_to': {}}}
    assert _not_enumerated(owner, 'order', header) == []
    assert _not_enumerated(admin, 'order', header) == ['prefs.search', 'prefs.userdefined', 'shipping.ship_to']
    assert _not_enumerated(owner, 'order', {'no_such': {'leaf': 1}}, prefix='lines.') == ['lines.no_such.leaf']
