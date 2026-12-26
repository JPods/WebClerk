"""A Connection may bring a new contact already linked to a customer in its scope (Bill, 2026-12-26, Q708: "yes").

Before: the door's contact guard refused the customer pointer and the whole bundle stopped. A customer outside the
scope leaves the contact out and is told (Q680); a contact already here is not moved by a file; and the address the
sender gave opens no login at that customer until an employee confirms it (Q678)."""
import uuid

import pytest
from django.core import mail

from apps.communications.models import Email
from apps.communications.services import login_address
from apps.core.models import Contact
from apps.core.services import invitation
from apps.orgs.models import Customer
from tests.test_bundle_rows_are_held import (_approve_both, _boss, _cmd, _customer_row, _grant, _received,  # noqa: F401
                                             agents, two_customers)
from tests.test_sign_up import _sign_up, mail_set_up, own_cache  # noqa: F401
from tests.utils import sign_in, sign_out

pytestmark = pytest.mark.django_db
FIELDS = ['name_first', 'email', 'customer_id']


@pytest.fixture
def contacts_allowed(two_customers):  # noqa: F811
    _grant('contact', 'sales', {'view': ['id', 'uuid', *FIELDS], 'edit': FIELDS, 'create': True,
                                'scope': {'customer_id__in': '$user.org_ids.customer'}})
    return two_customers


def _person(customer_uuid, **kw):
    return {'model_name': 'contact', 'uuid': str(uuid.uuid4()), 'name_first': 'Zz Una',
            '_points_to': {'customer': str(customer_uuid)}, **kw}


def _imported(client, django_user_model, bundle):
    _boss(client, django_user_model)
    status, shown, body = _cmd(client, bundle, 'preview')
    assert status == 200, body
    boss = Contact.objects.get(is_superuser=True)
    _approve_both(client, django_user_model, bundle)
    sign_out(client)
    sign_in(client, boss)
    status, result, body = _cmd(client, bundle, 'import')
    assert status == 200, body
    return shown, result


def test_a_new_contact_at_a_customer_in_scope_comes_in_linked_and_one_outside_is_left_out(
        client, django_user_model, contacts_allowed, mail_set_up):  # noqa: F811
    mine, other = contacts_allowed
    good, bad = _person(mine.uuid, email='zz-una@example.com'), _person(other.uuid)
    shown, result = _imported(client, django_user_model, _received([good, bad], mine))

    assert [r['action'] for r in shown['rows']] == ['new', 'left_out']
    [said] = shown['left_out']
    assert "_points_to.customer names a customer outside this Connection's scope" in said
    assert (result['created'], result['left_out_rows']) == (1, 1)
    made = Contact.objects.get(uuid=good['uuid'])
    assert (made.customer_id, made.email, invitation.has_login(made)) == (mine.pk, 'zz-una@example.com', False)
    assert not Contact.objects.filter(uuid=bad['uuid']).exists()

    mark = Email.objects.get(pk=made.email_id).metadata['history']['address']
    assert (mark['contact_id'], mark['role'], mark['confirmed']) == (None, 'sales', False)
    assert not login_address.is_confirmed(made)
    _sign_up('zz-una@example.com')
    assert not mail.outbox, 'the sender does not sign up into the customer with the address it sent'


def test_the_customer_may_be_an_earlier_row_of_the_same_file(client, django_user_model, two_customers):  # noqa: F811
    mine, _ = two_customers
    b = _received([], mine)
    for model, fields in (('customer', ['company']), ('contact', FIELDS)):
        _grant(model, 'sales', {'view': ['id', 'uuid', *fields], 'edit': fields, 'create': True, 'scope': {}})
    new = {'model_name': 'customer', 'uuid': str(uuid.uuid4()), 'company': 'zz New Co'}
    person = _person(new['uuid'])
    b.payload = {'records': [new, person]}
    b.save()
    _shown, result = _imported(client, django_user_model, b)
    assert (result['created'], result['left_out_rows']) == (2, 0)
    assert Contact.objects.get(uuid=person['uuid']).customer_id == Customer.objects.get(uuid=new['uuid']).pk


def test_a_customer_left_out_takes_its_new_person_with_it(client, django_user_model, contacts_allowed):
    mine, _ = contacts_allowed                                # the role makes no customer
    new = {'model_name': 'customer', 'uuid': str(uuid.uuid4()), 'company': 'zz New Co'}
    b = _received([new, _person(new['uuid']), _customer_row(mine)], mine)
    shown, result = _imported(client, django_user_model, b)
    assert [r['action'] for r in shown['rows']] == ['left_out', 'left_out', 'update']
    assert (result['created'], result['updated'], result['left_out_rows']) == (0, 1, 2)


def test_a_contact_already_here_is_not_moved_to_another_customer(client, django_user_model, contacts_allowed):
    mine, other = contacts_allowed
    here = Contact.objects.create(name_first='Zz Per', customer_id=mine.pk, security_level=1)
    b = _received([_person(other.uuid, uuid=str(here.uuid))], mine, scope={'customer': [mine.pk, other.pk]})
    _boss(client, django_user_model)
    status, shown, body = _cmd(client, b, 'preview')
    assert status == 200 and shown['summary']['refused'] == 1, body      # and no approval is taken of it
    assert 'contact_account_guard' in str(shown['rows'][0]), shown['rows']
    here.refresh_from_db()
    assert here.customer_id == mine.pk
