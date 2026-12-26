"""serial~assign tells a portal customer nothing about our contacts (review change 8).

A customer placing a unit they hold typed an email address and was told that contact's id and
role and why no invitation went; one of our own people's addresses got its own refusal; and the
name we hold for the contact was written on the unit, where the customer reads it. The person
needed no tie to that customer. Now the answer is the same whatever the address is.
"""
from datetime import datetime, timedelta, timezone

import pytest
from rest_framework.test import APIClient

from apps.core.models import Action, Contact
from tests.command_roles import login, result, run, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


def _ms(when):
    return int(when.timestamp() * 1000)


def _unit(customer, number):
    from apps.products.models import Item, Serial
    item = Item.objects.create(name='Pump', ida=f'PUMP-{number}')
    sold = datetime.now(timezone.utc) - timedelta(days=30)
    by = sold + timedelta(days=90)
    serial = Serial.objects.create(
        item_id=item.pk, item_ida=item.ida, serial_ida=f'SN-{number}', status='issued', security_level=1,
        warranty={'days': 365, 'dt_start': _ms(by), 'dt_end': _ms(by + timedelta(days=365)),
                  'started_by': 'shelf-life',
                  'shelf_life': {'days': 90, 'dt_start': _ms(sold), 'dt_end': _ms(by)}})
    serial.set_sale_links(customer=customer.pk)
    serial.save()
    return serial


@pytest.fixture
def portal(shipped_access):
    from apps.orgs.models import Customer
    customer = Customer.objects.create(company='Riverside', security_level=1)
    buyer = Contact.objects.create(email='buyer@riverside.example', role='customer', customer_id=customer.pk,
                                   security_level=1)
    client = APIClient()
    client.force_authenticate(user=buyer)
    return customer, client


def _strangers():
    from apps.orgs.models import Vendor
    supplier = Vendor.objects.create(company='A Supplier')
    return {
        'a vendor': Contact.objects.create(email='sam@supplier.example', role='vendor', vendor_id=supplier.pk,
                                           name_first='Samuel', name_last='Stored-Name'),
        'one of ours': Contact.objects.create(email='wendy@seller.example', role='warehouse', is_employee=True,
                                              name_first='Wendy', name_last='Stored-Name'),
        'nobody yet': None,
    }


def _place(client, serial, email):
    return run(client, 'serial', serial.pk, 'assign', {'email': email, 'name_first': 'Typed', 'name_last': 'Name'})


def test_the_answer_is_the_same_whether_or_not_the_address_is_a_contact(portal):
    customer, client = portal
    emails = {'a vendor': 'sam@supplier.example', 'one of ours': 'wendy@seller.example',
              'nobody yet': 'new.person@example.com'}
    strangers = _strangers()
    answers = {}
    for n, (who, email) in enumerate(emails.items()):
        serial = _unit(customer, n)
        response = _place(client, serial, email)
        answer = result(response)
        assert answer.pop('serial_id') == serial.pk
        warranty = answer.pop('warranty')
        assert set(warranty) == {'dt_start', 'dt_end'}                   # what their read of the unit shows
        answers[who] = answer
        said = response.content.decode()
        assert 'Stored-Name' not in said and 'vendor' not in said and 'warehouse' not in said, who
        known = strangers[who]
        assert known is None or f'"contact_id": {known.pk}' not in said

    assert answers['a vendor'] == answers['one of ours'] == answers['nobody yet'] == {'warranty_started': True}


def test_the_unit_shows_the_name_typed_and_is_not_attached_to_a_stranger(portal):
    customer, client = portal
    vendor = _strangers()['a vendor']
    serial = _unit(customer, 7)

    result(_place(client, serial, 'sam@supplier.example'))

    serial.refresh_from_db()
    assert serial.site == {'contact': 'Typed Name'}                      # not 'Samuel Stored-Name', and no id
    assert not serial.refs['links'].get('contact')
    vendor.refresh_from_db()
    assert vendor.role == 'vendor'                                       # nothing about them changed
    read = client.get(f'/wcapi/serial/{serial.pk}/').json()['data']['record']
    assert read['site'] == {'contact': 'Typed Name'}
    asked = Action.objects.filter(refs__links__serial__contains=[{'id': serial.pk}])
    assert asked.count() == 1 and f'contact {vendor.pk}' in asked.get().description['en']
    assert not asked.get().refs['links'].get('customer')                 # staff's to read, not the portal's
    assert client.get('/wcapi/action/').json()['data']['results'] == []


def test_their_own_person_and_a_new_person_are_still_attached_and_invited(portal):
    customer, client = portal
    own = Contact.objects.create(email='olive@riverside.example', role='user', name_first='Olive',
                                 name_last='Stored-Name',
                                 refs={'links': {'customer': [{'id': customer.pk}]}})
    first, second = _unit(customer, 8), _unit(customer, 9)

    result(_place(client, first, 'olive@riverside.example'))
    result(_place(client, second, 'new.person@example.com'))

    first.refresh_from_db(); second.refresh_from_db(); own.refresh_from_db()
    made = Contact.objects.get(email='new.person@example.com')
    assert [l['id'] for l in first.refs['links']['contact']] == [own.pk] and own.role == 'assignee'
    assert [l['id'] for l in second.refs['links']['contact']] == [made.pk] and made.role == 'assignee'
    assert first.site == {'contact': 'Typed Name', 'contact_id': own.pk}
    assert not Action.objects.filter(refs__links__serial__contains=[{'id': first.pk}]).exists()


def test_staff_still_get_the_whole_answer(portal):
    customer, _client = portal
    vendor = _strangers()['a vendor']
    serial = _unit(customer, 10)

    answer = result(_place(login('support')[1], serial, 'sam@supplier.example'))

    assert (answer['contact_id'], answer['role'], answer['invited'], answer['not_invited_because']) == (
        vendor.pk, 'vendor', False, 'has_another_role')
    serial.refresh_from_db()
    assert serial.site['contact'] == 'Samuel Stored-Name'


def test_a_unit_moved_to_a_stranger_leaves_the_person_who_had_it(portal, django_capture_on_commit_callbacks):
    customer, client = portal
    _strangers()
    serial = _unit(customer, 11)
    with django_capture_on_commit_callbacks(execute=True):
        result(_place(client, serial, 'first.person@example.com'))
    first = Contact.objects.get(email='first.person@example.com')
    had_it = APIClient()
    had_it.force_authenticate(user=first)
    assert had_it.get(f'/wcapi/serial/{serial.pk}/').json()['data']['record']['id'] == serial.pk
    serial.refresh_from_db()
    began = serial.warranty['dt_start']

    result(_place(client, serial, 'sam@supplier.example'))

    serial.refresh_from_db()
    assert not serial.refs['links'].get('contact') and 'contact_id' not in serial.site
    assert serial.warranty['dt_start'] == began                          # the warranty does not start again
    assert had_it.get(f'/wcapi/serial/{serial.pk}/').json()['data']['record'] is None
    assert had_it.get('/wcapi/serial/').json()['data']['results'] == []
    assert run(had_it, 'serial', serial.pk, 'claim').status_code in (403, 404)
    assert not Action.objects.filter(action_type='claim', refs__links__serial__contains=[{'id': serial.pk}]).exists()


def test_a_strangers_second_address_waits_for_staff_like_their_first(portal):
    """Final review 5: a contact's secondary address (an Email record that is not the login) was
    not looked up, so a new contact was made with it and refused 409 email_in_use, naming the
    contact that has it by number. Now it is one more known address: the same answer, and staff
    finish the placement."""
    from apps.communications.models import Email
    customer, client = portal
    vendor = _strangers()['a vendor']
    Email.objects.create(contact=vendor, email='sam.home@elsewhere.example')
    serial = _unit(customer, 12)

    response = _place(client, serial, 'Sam.Home@elsewhere.example')

    answer = result(response)
    assert answer.pop('serial_id') == serial.pk and set(answer.pop('warranty')) == {'dt_start', 'dt_end'}
    assert answer == {'warranty_started': True}                          # as for any address
    said = response.content.decode()
    assert f'#{vendor.pk}' not in said and f'"contact_id": {vendor.pk}' not in said and 'email_in_use' not in said
    serial.refresh_from_db()
    assert not serial.refs['links'].get('contact')
    asked = Action.objects.filter(refs__links__serial__contains=[{'id': serial.pk}])
    assert asked.count() == 1 and f'contact {vendor.pk}' in asked.get().description['en']
    assert not Contact.objects.filter(email__iexact='sam.home@elsewhere.example').exclude(pk=vendor.pk).exists()
