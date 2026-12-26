"""A received bundle's rows are saved through the door as the Connection they came over (review of
fix/w13, M3: they were saved as the superuser who imports, so a customer's Connection set its own
price where the door refused the same line from that customer's login).

The door's own authority decides: the role's edit list, its scope, the server's prices and totals.
A field the role may not change is left out of the row and named (Bill, 2026-12-26, Q680; before that
ruling it refused the row); nothing is dropped unsaid.
"""
import uuid

import pytest
from django.core.management import call_command

from apps.core.models import Contact
from apps.core.services import access
from apps.core.services.door import Actor
from apps.orgs.models import Customer
from apps.products.models import Item
from apps.sync.models import Bundle, Connection
from apps.sync.services import bundle_import
from apps.transactions.models import Order
from tests.test_bundle_rows_are_held import (_approve_both, _boss, _cmd, _customer_row, _received,  # noqa: F401
                                             agents, two_customers)
from tests.utils import sign_in, sign_out

pytestmark = pytest.mark.django_db


def test_who_saves_a_bundles_rows(two_customers):
    mine, _ = two_customers
    received = _received([_customer_row(mine)], mine)
    person = Actor(user=Contact.objects.create(email='zz-boss@wc.test', is_superuser=True, role='admin'))
    sender = bundle_import.writer(person, received)
    assert (sender.kind, sender.connection) == ('sync', received.connection)
    made_here = Bundle.objects.create(connection=received.connection, direction='push', payload={'records': []})
    assert bundle_import.writer(person, made_here) is person


def test_a_field_outside_the_roles_edit_list_is_left_out_by_name(client, django_user_model, two_customers):
    mine, _ = two_customers
    b = _received([_customer_row(mine, attention='zz not theirs to set')], mine)     # the role edits company only
    _boss(client, django_user_model)

    status, result, body = _cmd(client, b, 'preview')

    assert status == 200, body
    [row] = result['rows']
    assert (row['action'], row['fields']) == ('update', ['company']), row
    [left] = row['left_out']
    assert left['fields'] == ['attention'] and left['list'] == 'edit' and left['role'] == 'sales'
    assert 'zz not theirs' not in str(result), 'names, never values'
    _import(client, django_user_model, b)
    mine.refresh_from_db()
    assert mine.company == 'zz Theirs Ltd' and not mine.attention


def _import(client, django_user_model, bundle):
    boss = Contact.objects.get(is_superuser=True)
    _approve_both(client, django_user_model, bundle)
    sign_out(client)
    sign_in(client, boss)
    status, result, body = _cmd(client, bundle, 'import')
    assert status == 200, body
    return result


def test_what_the_role_may_edit_is_imported(client, django_user_model, two_customers):
    mine, _ = two_customers
    b = _received([_customer_row(mine)], mine)
    _boss(client, django_user_model)
    status, result, body = _cmd(client, b, 'preview')
    assert status == 200 and result['rows'][0]['action'] == 'update', body
    boss = Contact.objects.get(is_superuser=True)
    _approve_both(client, django_user_model, b)
    sign_out(client)
    sign_in(client, boss)

    status, result, body = _cmd(client, b, 'import')

    assert status == 200 and result['updated'] == 1, body
    mine.refresh_from_db()
    assert mine.company == 'zz Theirs Ltd'


@pytest.fixture
def a_customers_connection():
    call_command('narrow_portal_access', '--apply')
    access.clear_cache()
    mine = Customer.objects.create(company='zz Buyer', security_level=1)
    item = Item.objects.create(name='zz Widget', sku='ZZ-W1', security_level=1, price={'base': 10.0, 'retail': 10.0})
    conn = Connection.objects.create(name='Buyer', type='api', status='active', role='customer',
                                     scope={'customer': [mine.pk]})
    yield mine, item, conn
    access.clear_cache()


def _order(mine, item, **line):
    # No customer is named: the door sets a customer's order to the customer its Connection is scoped to.
    return {'model_name': 'order', 'uuid': str(uuid.uuid4()),
            'lines': [{'uuid': str(uuid.uuid4()), '_points_to': {'item': str(item.uuid)}, 'quantity': {'active': 5}, **line}]}


@pytest.mark.parametrize('price, named', [({'unit': 0.01, 'is_fixed': True}, ['lines[0].price.is_fixed', 'lines[0].price.unit']),
                                          ({'unit': 10, 'discount': 99}, ['lines[0].price.discount', 'lines[0].price.unit'])])
def test_a_customers_connection_does_not_set_its_own_price(client, django_user_model, a_customers_connection, price, named):
    """The review's order of 50.00 that was stored as 0.05 and as 0.50: the price is left out, never applied."""
    mine, item, conn = a_customers_connection
    row = _order(mine, item, price=price)
    b = Bundle.objects.create(connection=conn, direction='pull', model_name='order', payload={'records': [row]})
    _boss(client, django_user_model)

    status, result, body = _cmd(client, b, 'preview')

    assert status == 200, body
    [shown] = result['rows']
    assert shown['action'] == 'new' and [e['fields'] for e in shown['left_out']] == [named], shown
    assert not any('price' in name for name in shown['fields'])
    assert not Order.objects.filter(uuid=row['uuid']).exists()
    assert _import(client, django_user_model, b)['created'] == 1
    order = Order.objects.get(uuid=row['uuid'])
    line = order.lines.get()
    assert float(line.price['unit']) == 10.0 and not line.price.get('is_fixed') and not float(line.price.get('discount') or 0)
    assert float(order.totals['total']) == 50.0, order.totals


def test_a_price_on_an_order_already_here_is_left_out(client, django_user_model, a_customers_connection):
    """Review, M3, third row: a line of an order in scope sent again at 0.01."""
    mine, item, conn = a_customers_connection
    row = _order(mine, item)
    b = Bundle.objects.create(connection=conn, direction='pull', model_name='order', payload={'records': [row]})
    _boss(client, django_user_model)
    assert _cmd(client, b, 'preview')[0] == 200
    _import(client, django_user_model, b)
    again = {**row, 'lines': [{**row['lines'][0], 'price': {'unit': 0.01, 'is_fixed': True}, '_dirty': True}]}
    b2 = Bundle.objects.create(connection=conn, direction='pull', model_name='order', payload={'records': [again]})
    status, result, body = _cmd(client, b2, 'preview')
    assert status == 200, body
    assert result['rows'][0]['action'] == 'update' and result['rows'][0]['left_out'], result
    _import(client, django_user_model, b2)
    order = Order.objects.get(uuid=row['uuid'])
    assert float(order.lines.get().price['unit']) == 10.0 and float(order.totals['total']) == 50.0


def test_a_customers_connection_orders_at_the_servers_price(client, django_user_model, a_customers_connection):
    mine, item, conn = a_customers_connection
    row = _order(mine, item)
    b = Bundle.objects.create(connection=conn, direction='pull', model_name='order', payload={'records': [row]})
    _boss(client, django_user_model)
    status, result, body = _cmd(client, b, 'preview')
    assert status == 200 and result['rows'][0]['action'] == 'new', result['rows'][0]
    boss = Contact.objects.get(is_superuser=True)
    _approve_both(client, django_user_model, b)
    sign_out(client)
    sign_in(client, boss)

    status, result, body = _cmd(client, b, 'import')

    assert status == 200 and result['created'] == 1, body
    order = Order.objects.get(uuid=row['uuid'])
    assert order.customer_id == mine.pk, 'set by the server from the Connection, not by the file'
    assert float(order.lines.get().price['unit']) == 10.0


def test_the_customer_a_customers_connection_names_is_the_servers_to_set(client, django_user_model, a_customers_connection):
    """Its own customer: the name is left out and the server sets the same one. Another's: the whole row
    stays out, for it was not an order of this customer's."""
    mine, item, conn = a_customers_connection
    other = Customer.objects.create(company='zz Other buyer', security_level=1)
    rows = [{**_order(mine, item), '_points_to': {'customer': str(c.uuid)}} for c in (mine, other)]
    b = Bundle.objects.create(connection=conn, direction='pull', model_name='order', payload={'records': rows})
    _boss(client, django_user_model)
    status, result, body = _cmd(client, b, 'preview')
    assert status == 200, body
    own, others = result['rows']
    assert own['action'] == 'new' and own['left_out'][0]['fields'] == ['_points_to.customer'], own
    assert others['action'] == 'left_out', others
    _import(client, django_user_model, b)
    assert Order.objects.get(uuid=rows[0]['uuid']).customer_id == mine.pk
    assert not Order.objects.filter(uuid=rows[1]['uuid']).exists()
