"""What was previewed and approved is what is imported: the one rule (review of fix/w13, P3 and P1).

bundle_import.pinned() is what a preview and each approval are of: the rows as read (so the payload and
payload_path), the bundle's direction, its Connection and that Connection's role and scope. standing_hash
pins what the rows meet in the database. The route a bundle is imported by (rows, or a type) is kept too. The approvals are signed. One test tries each: after the preview
and both approvals something is changed beneath the door, and the import is refused. And a stored bundle's
direction and Connection are changed by nobody's save.
"""
import uuid

import pytest
from django.core.exceptions import ValidationError
from django.db.models import F

from apps.core.models import Contact
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.orgs.models import Customer
from apps.sync.models import Bundle, Connection
from apps.sync.services import bundle_import
from tests.test_bundle_rows_are_held import (_approve_both, _boss, _cmd, _customer_row, _grant, _received,  # noqa: F401
                                             agents, two_customers)
from tests.utils import sign_in, sign_out

pytestmark = pytest.mark.django_db


def _rows(bundle, rows):
    Bundle.objects.filter(pk=bundle.pk).update(payload={'records': rows})


def _other_rows(bundle, mine, other):
    _rows(bundle, [_customer_row(mine, company='zz Changed after approval')])


def _payload_path(bundle, mine, other):
    elsewhere = Bundle.objects.create(connection=bundle.connection, direction='pull', model_name='customer')
    elsewhere.save_payload_to_disk({'records': [_customer_row(mine, company='zz From another file')]})
    Bundle.objects.filter(pk=bundle.pk).update(config={**bundle.config, 'payload_path': elsewhere.config['payload_path']})


def _direction(bundle, mine, other):
    Bundle.objects.filter(pk=bundle.pk).update(direction='push')


def _connection(bundle, mine, other):
    twin = Connection.objects.create(name='Twin', type='api', status='active', role='sales', scope={'customer': [mine.pk]})
    Bundle.objects.filter(pk=bundle.pk).update(connection=twin)


def _scope(bundle, mine, other):
    Connection.objects.filter(pk=bundle.connection_id).update(scope={'customer': [mine.pk, other.pk]})


def _role(bundle, mine, other):
    _grant('customer', 'support', {'view': ['id', 'uuid', 'company'], 'edit': ['company'],
                                   'scope': {'id__in': '$user.org_ids.customer'}})
    Connection.objects.filter(pk=bundle.connection_id).update(role='support')


def _kind(bundle, mine, other):
    Bundle.objects.filter(pk=bundle.pk).update(payload={'type': 'po_to_so', 'records': bundle.payload['records']})


def _stored_type(bundle, mine, other):
    Bundle.objects.filter(pk=bundle.pk).update(config={**bundle.config, 'type': 'po_to_so'})


def _the_record(bundle, mine, other):
    Customer.objects.filter(pk=mine.pk).update(version=F('version') + 1)       # edited here since the preview


def _an_approval_written_by_hand(bundle, mine, other):
    run = dict(bundle.config['import_run'])
    run['approvals'] = {**run['approvals'], 'athena': {**run['approvals']['athena'], 'by': 'zz-someone@example.com'}}
    Bundle.objects.filter(pk=bundle.pk).update(config={**bundle.config, 'import_run': run})


@pytest.mark.parametrize('change, code', [
    (_other_rows, 'approval_required'), (_payload_path, 'approval_required'), (_direction, 'approval_required'),
    (_connection, 'approval_required'), (_scope, 'approval_required'), (_role, 'approval_required'),
    (_an_approval_written_by_hand, 'approval_required'), (_the_record, 'changed_since_preview'), (_kind, 'route_changed'), (_stored_type, 'route_changed'),
], ids=lambda v: getattr(v, '__name__', v))
def test_nothing_changes_after_the_approvals_and_is_still_imported(client, django_user_model, two_customers, tmp_path,
                                                                    settings, change, code):
    settings.WORK_DIR = tmp_path
    mine, other = two_customers
    b = _received([_customer_row(mine)], mine)
    _boss(client, django_user_model)
    assert _cmd(client, b, 'preview')[0] == 200
    boss = Contact.objects.get(is_superuser=True)
    _approve_both(client, django_user_model, b)
    sign_out(client)
    sign_in(client, boss)
    b.refresh_from_db()

    change(b, mine, other)
    status, _, body = _cmd(client, b, 'import')

    assert status == 409 and body['error']['code'] == code, body
    mine.refresh_from_db()
    assert mine.company == 'zz Theirs'


def test_what_is_pinned_is_named_in_one_place(two_customers):
    mine, _ = two_customers
    b = _received([_customer_row(mine)], mine)
    rows = bundle_import._records(b)
    assert set(bundle_import.pinned(b, rows, [])) == {'connection', 'direction', 'route', 'role', 'scope', 'records', 'left_out'}


def test_an_approval_is_not_given_once_a_record_has_moved(client, django_user_model, two_customers):
    mine, _ = two_customers
    b = _received([_customer_row(mine)], mine)
    _boss(client, django_user_model)
    assert _cmd(client, b, 'preview')[0] == 200
    _the_record(b, mine, None)
    sign_out(client)
    sign_in(client, django_user_model.objects.create_user(email=bundle_import.settings.ALICE_WC_EMAIL, password='x',
                                                          username='', role='agent', config={'agent': {'key': 'alice'}}))
    status, _, body = _cmd(client, b, 'approve')
    assert status == 409 and body['error']['code'] == 'changed_since_preview', body


@pytest.mark.parametrize('field, value', [('direction', 'push'), ('connection', None)])
def test_nobodys_save_changes_a_stored_bundles_direction_or_connection(two_customers, field, value):
    mine, _ = two_customers
    b = _received([_customer_row(mine)], mine)
    other = Connection.objects.create(name='Another', type='manual')
    value = value or other.pk
    boss = Actor(user=Contact.objects.create(email='zz-boss@wc.test', is_superuser=True, role='admin'))

    with pytest.raises(Refused) as refused:
        save_record(boss, {'model_name': 'bundle', 'id': b.pk, field: value})
    assert field in str(refused.value.details) and 'kept once a bundle is stored' in str(refused.value.details)

    setattr(b, 'connection_id' if field == 'connection' else field, value)
    with pytest.raises(ValidationError):
        b.save()
    b.refresh_from_db()
    assert (b.direction, b.connection.name) == ('pull', 'Partner')


def test_a_stored_bundle_is_still_saved_otherwise(two_customers):
    mine, _ = two_customers
    b = _received([_customer_row(mine)], mine)
    b.status = 'success'
    b.save()
    b.save(update_fields=['status'])
    assert Bundle.objects.get(pk=b.pk).status == 'success'


def test_nobodys_save_changes_the_route_a_stored_bundle_takes(two_customers):
    mine, _ = two_customers
    b = _received([_customer_row(mine)], mine)
    assert b.route == ''
    boss = Actor(user=Contact.objects.create(email='zz-boss@wc.test', is_superuser=True, role='admin'))
    with pytest.raises(Refused) as refused:
        save_record(boss, {'model_name': 'bundle', 'id': b.pk, 'config': {'type': 'po_to_so'}})
    assert 'config.type' in str(refused.value.details)
    b.config = {**(b.config or {}), 'type': 'po_to_so'}
    with pytest.raises(ValidationError):
        b.save()
    assert Bundle.objects.get(pk=b.pk).route == ''


def test_a_received_order_whose_payload_no_longer_says_so_is_refused_by_name(client, django_user_model, two_customers):
    mine, _ = two_customers
    conn = Connection.objects.create(name='Buyer', type='api', status='active')
    b = Bundle.objects.create(connection=conn, direction='pull', config={'type': 'po_to_so'},
                              payload={'records': [_customer_row(mine)]})
    _boss(client, django_user_model)
    for verb in ('preview', 'import'):
        status, _, body = _cmd(client, b, verb)
        assert status == 409 and body['error']['code'] == 'route_changed', body
        assert 'po_to_so' in str(body) and 'rows' in str(body)
