"""A touch's contact is chosen by name on the screen and may be named by ida by a caller; either way the touch stores
the same: contact_id, attention, and the contact's element in refs.links.contact (Bill, Q903, 2026-12-30: "We can save
by contact_ida, but search by contact name and store that contact info in rich .refs.links without a migration").

The element is the house's link element (denorm_registry.link_entry): id, ida, attention and the contact's other
declared facts. No field was added to the touch; ``_contact_ida`` is a signal of the save, not a field."""
import pytest
from rest_framework.test import APIClient

from apps.communications.models import Touch
from apps.core.models import Contact
from apps.orgs.models import Customer
from common.denorm_registry import link_entry
from tests.command_roles import rep_of, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def staff():
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='zz-touch-admin@example.com', role='admin', security_level=1))
    return client


def _contact(ida, first='Ada', last='Lovelace'):
    return Contact.objects.create(ida=ida, name_first=first, name_last=last, attention=f'{first} {last}', security_level=1)


def _send(client, values):
    """As the screen does it: new makes an empty touch, then its values are put."""
    made = client.post('/wcapi/touch/', {}, format='json')
    assert made.status_code in (200, 201), made.content
    touch = Touch.objects.get(pk=(made.json().get('data') or made.json())['id'])
    return touch, client.put(f'/wcapi/touch/{touch.pk}/', {'version': touch.version, **values}, format='json')


def _made(client, values):
    touch, answer = _send(client, values)
    assert answer.status_code == 200, answer.content
    touch.refresh_from_db()
    return touch


def _put(client, touch, **values):
    touch.refresh_from_db()
    return client.put(f'/wcapi/touch/{touch.pk}/', {'version': touch.version, **values}, format='json')


def test_a_picked_contact_is_stored_as_a_link_and_the_columns_follow(staff):
    ada = _contact('ZZ-ADA')
    touch = _made(staff, {'channel': 'call', 'subject': 'Hello', 'contact_id': ada.pk})
    assert touch.contact_id == ada.pk and touch.attention == 'Ada Lovelace'
    assert touch.refs['links']['contact'] == [link_entry(ada, 'contact')]
    first = touch.refs['links']['contact'][0]
    assert (first['id'], first['ida'], first['attention']) == (ada.pk, 'ZZ-ADA', 'Ada Lovelace')


def test_named_by_ida_alone_it_stores_the_same(staff):
    ada = _contact('ZZ-ADA')
    touch = _made(staff, {'channel': 'call', '_contact_ida': 'ZZ-ADA'})
    assert touch.contact_id == ada.pk and touch.attention == 'Ada Lovelace'
    assert touch.refs['links']['contact'] == [link_entry(ada, 'contact')]
    both = _made(staff, {'channel': 'call', '_contact_ida': 'ZZ-ADA', 'contact_id': ada.pk})
    assert both.contact_id == ada.pk


@pytest.mark.parametrize('sent, code, said', [
    ({'_contact_ida': 'ZZ-NOBODY'}, 'contact_ida_not_found', "no contact you can open has the ida 'ZZ-NOBODY'"),
    ({'_contact_ida': ' '}, 'contact_ida_empty', '_contact_ida is empty'),
])
def test_an_ida_that_names_nobody_is_refused_with_what_to_do(staff, sent, code, said):
    _contact('ZZ-ADA')
    touch, answer = _send(staff, {'channel': 'call', **sent})
    assert answer.status_code == 400 and answer.json()['error']['code'] == code, answer.content
    touch.refresh_from_db()
    assert said in answer.json()['message'] and not touch.contact_id


def test_an_ida_and_an_id_of_two_contacts_are_refused(staff):
    ada, bob = _contact('ZZ-ADA'), _contact('ZZ-BOB', 'Bob', 'Stone')
    touch, answer = _send(staff, {'channel': 'call', '_contact_ida': 'ZZ-ADA', 'contact_id': bob.pk})
    assert answer.status_code == 400 and answer.json()['error']['code'] == 'contact_ida_and_id_disagree', answer.content
    touch.refresh_from_db()
    assert f'is contact {ada.pk} and contact_id is {bob.pk}' in answer.json()['message'] and not touch.contact_id


def test_a_touch_from_before_reads_and_saves_and_gains_its_contacts_link(staff):
    ada = _contact('ZZ-ADA')
    old = Touch.objects.create(channel='call', contact_id=ada.pk, subject='Before', security_level=1)
    assert not (old.refs or {}).get('links', {}).get('contact')
    read = staff.get(f'/wcapi/touch/{old.pk}/')
    assert read.status_code == 200, read.content
    assert _put(staff, old, subject='After').status_code == 200
    old.refresh_from_db()
    assert old.subject == 'After' and old.contact_id == ada.pk
    assert old.refs['links']['contact'] == [link_entry(ada, 'contact')]


def test_a_touch_with_no_contact_saves_with_no_link(staff):
    touch = _made(staff, {'channel': 'visit', 'subject': 'Walk-in'})
    assert not touch.contact_id and not (touch.refs or {}).get('links', {}).get('contact')


def test_changing_the_contact_changes_its_element_and_keeps_the_other_people(staff):
    ada, bob, cy = _contact('ZZ-ADA'), _contact('ZZ-BOB', 'Bob', 'Stone'), _contact('ZZ-CY', 'Cy', 'Young')
    touch = _made(staff, {'channel': 'call', 'direction': 'out', 'contact_id': ada.pk, 'logged_by': 7, 'refs': {
        'links': {'contact': [{'id': ada.pk, 'purpose': 'primary'}, {'id': cy.pk, 'purpose': 'cc'}]}}})
    assert touch.refs['links']['contact'] == [{'purpose': 'primary', **link_entry(ada, 'contact')}, {'id': cy.pk, 'purpose': 'cc'}]
    assert _put(staff, touch, contact_id=bob.pk).status_code == 200
    touch.refresh_from_db()
    assert touch.contact_id == bob.pk and touch.attention == 'Bob Stone'
    assert touch.refs['links']['contact'] == [link_entry(bob, 'contact'), {'id': cy.pk, 'purpose': 'cc'}]
    assert (touch.direction, touch.logged_by) == ('out', 7)          # our side of it: who logged it, and which way it went


def test_a_rep_cannot_name_by_ida_a_contact_it_may_not_read(shipped_access):  # noqa: F811
    rep = rep_of(Customer.objects.create(company='ZZ M28 Repped', security_level=1))[1]
    hidden = Contact.objects.create(ida='ZZ-HIDDEN', name_first='Hid', name_last='Den', attention='Hid Den', security_level=5)
    mine = Touch.objects.create(channel='call', security_level=1)
    answer = rep.put(f'/wcapi/touch/{mine.pk}/', {'version': mine.version, '_contact_ida': 'ZZ-HIDDEN'}, format='json')
    assert answer.status_code in (400, 403, 404), answer.content
    assert not Touch.objects.filter(contact_id=hidden.pk).exists()
    assert 'Hid Den' not in str(answer.content)
