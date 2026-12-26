"""A text that names a record is judged like any pointer (review of fix/w13, P4).

An action's ``config.billable.ida`` names a real order by its ida, and ``project_name`` a real project
by its name: the door looks each up and copies the order's customer, contact and rate onto the action.
In a received bundle the record so named is one the Connection's role and scope reach, or the row
is left out and told (Bill, 2026-12-26, Q680; the bundle was refused before that ruling). And the preview hashes the rows as they were read, not as the door left them, so such a
bundle can be approved at all.
"""
import uuid

import pytest

from apps.core.models import Contact
from apps.core.services import access
from apps.orgs.models import Customer
from apps.sync.models import Bundle, Connection
from apps.transactions.models import Order, Project
from tests.test_bundle_rows_are_held import ALICE, _boss, _client, _cmd, _grant, _split, agents  # noqa: F401
from tests.utils import sign_out

pytestmark = pytest.mark.django_db
SEES_ALL = {'view': ['id', 'ida'], 'edit': [], 'scope': {}}


@pytest.fixture
def an_order():
    customer = Customer.objects.create(company='zz Buyer', security_level=1)
    order = Order.objects.create(customer_id=customer.pk, security_level=1, ida='ZZ-SO-17')
    yield order
    access.clear_cache()


def _action(**kw):
    return {'model_name': 'action', 'uuid': str(uuid.uuid4()), 'action': 'zz time on the job', **kw}


def _received(records):
    _grant('action', 'sales', {'view': ['id', 'ida', 'action.en', 'project_name'], 'edit': ['action.en', 'project_name'], 'create': True, 'scope': {}})
    conn = Connection.objects.create(name='Partner', type='api', status='active', role='sales')
    return Bundle.objects.create(connection=conn, direction='pull', model_name='action', payload={'records': records})


def test_an_order_named_by_its_ida_outside_the_connections_reach_leaves_its_row_out(an_order):
    row = _action(config={'billable': {'ida': an_order.ida}})
    b = _received([row])                                         # role sales holds no order block here
    writes, [left] = _split(b)
    assert writes == [None] and left['whole'] and left['uuid'] == row['uuid'] and left['list'] == 'scope'
    assert 'config.billable.ida names a order outside' in left['why']


def test_an_order_named_by_its_ida_inside_the_connections_reach_passes(an_order):
    _grant('order', 'sales', SEES_ALL)
    b = _received([_action(config={'billable': {'ida': an_order.ida.lower()}})])
    writes, left = _split(b)
    assert writes[0] is not None and not any(e['whole'] for e in left)      # config is not in this role's edit list


def test_a_project_named_by_its_name_outside_the_connections_reach_leaves_its_row_out():
    Project.objects.create(name='zz Bridge', security_level=1)
    row = _action(project_name='ZZ bridge')
    writes, [left] = _split(_received([row]))
    assert writes == [None] and left['whole'] and 'project_name' in left['why']


def test_a_project_inside_reach_and_a_name_that_is_no_projects_pass():
    Project.objects.create(name='zz Bridge', security_level=1)
    _grant('project', 'sales', SEES_ALL)
    writes, _left = _split(_received([_action(project_name='zz Bridge'), _action(project_name='zz nobody has this')]))
    assert [w['project_name'] for w in writes] == ['zz Bridge', 'zz nobody has this']


def test_an_action_billed_to_an_order_can_be_approved(client, django_user_model, an_order):
    """The door fills config.billable in during the preview; the hash is of the rows as read."""
    conn = Connection.objects.create(name='Outside cleanup', type='manual')
    b = Bundle.objects.create(connection=conn, direction='push', model_name='action',
                              payload={'records': [_action(config={'billable': {'ida': an_order.ida}})]})
    _boss(client, django_user_model)
    status, result, body = _cmd(client, b, 'preview')
    assert status == 200 and result['rows'][0]['action'] == 'new', body
    sign_out(client)
    _client(client, django_user_model, ALICE, role='agent')

    status, _, body = _cmd(client, b, 'approve')

    assert status == 200, body
