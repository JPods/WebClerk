"""A link sent as an empty text names no record. A contact sent so was stored as contact 0, which is nobody, and
broke the foreign key."""
import pytest
from django.db import connection

from apps.communications.models import Email
from apps.core.models import Action, Contact
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.orgs.models import Customer
from apps.transactions.models import Invoice, TimeEntry

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin(django_user_model):
    return Actor(user=django_user_model.objects.create_superuser(
        email='links@example.com', password=None, name_first='Li', name_last='Nks', username=''), kind='user')


@pytest.fixture
def person():
    return Contact.objects.create(email='person@example.com', name_first='Per', name_last='Son')


@pytest.mark.parametrize('empty', ['', '  '])
@pytest.mark.parametrize('key', ['contact_id', 'contact'])
def test_a_new_email_with_an_empty_contact_has_none(admin, key, empty):
    saved = save_record(admin, {'email': 'loose@example.com', key: empty}, model_key='email').obj
    connection.check_constraints()
    assert Email.objects.get(pk=saved.pk).contact_id is None


def test_emptying_the_contact_of_an_email_unlinks_it(admin, person):
    email = Email.objects.create(email='second@example.com', contact=person)
    save_record(admin, {'id': email.pk, 'contact_id': ''}, model_key='email')
    connection.check_constraints()
    email.refresh_from_db()
    assert email.contact_id is None


@pytest.mark.parametrize('key', ['customer_id', 'contact_id'])
def test_every_link_of_a_record_is_read_so(admin, person, key):
    invoice = Invoice.objects.create(customer=Customer.objects.create(company='Linked'), contact=person)
    save_record(admin, {'id': invoice.pk, key: ''}, model_key='invoice')
    connection.check_constraints()
    invoice.refresh_from_db()
    assert getattr(invoice, key) is None


@pytest.mark.parametrize('text', ['nobody', '-5', '1.5'])
def test_text_that_is_no_id_is_refused(admin, text):
    with pytest.raises(Refused) as refused:
        save_record(admin, {'email': 'loose@example.com', 'contact_id': text}, model_key='email')
    assert refused.value.code == 'invalid_field' and 'not the id of a record' in str(refused.value.details)
    assert not Email.objects.filter(email='loose@example.com').exists()


def test_a_link_the_record_must_have_is_refused_empty(admin):
    with pytest.raises(Refused) as refused:
        save_record(admin, {'contact_id': ''}, model_key='time_entry')
    assert refused.value.code == 'invalid_field' and 'must name one' in str(refused.value.details)
    assert not TimeEntry.objects.exists()


def test_an_actions_parent_is_still_named_by_its_uuid(admin):
    parent = Action.objects.create(action={'en': 'Parent'})
    child = Action.objects.create(action={'en': 'Child'})
    save_record(admin, {'id': child.pk, 'parent_action_id': str(parent.uuid)}, model_key='action')
    child.refresh_from_db()
    assert child.parent_action_id == parent.uuid
