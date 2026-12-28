"""A rep may fill in a missing email address for a person at their own customer (Bill, 2026-12-26, Q678: "yes
they may"), and that address is no way into the person's login until an employee confirms it.

Before: 99cc1ef6 refused the rep, because public sign-up for the address given would have been sent the link to
choose that person's password. The way in is closed at the other end now: sign-up and every invitation ask who
gave the address (communications/services/login_address.py)."""
import re
import uuid

import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.communications.models import Email
from apps.communications.services import login_address
from apps.core.models import Contact
from apps.core.services import invitation
from apps.orgs.models import Customer, Rep
from tests.test_login_address_guard import _add_address, _as, _login, _person, _refused, shipped_roles  # noqa: F401
from tests.test_sign_up import _sign_up, mail_set_up, own_cache  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def desk(shipped_roles, mail_set_up):  # noqa: F811
    """A rep, a person with no address at the rep's customer, and one at another rep's."""
    mine, theirs = Rep.objects.create(company='Northern Reps'), Rep.objects.create(company='Southern Reps')
    rep = _person('rep', rep_id=mine.pk, security_level=1)
    people = []
    for org, first in ((mine, 'Ola'), (theirs, 'Per')):
        customer = Customer.objects.create(company=f'{first} Works', rep_id=org.pk, security_level=1)
        people.append(Contact.objects.create(email=None, role='customer', name_first=first,
                                             customer_id=customer.pk, security_level=1))
    return rep, people[0], people[1]


def _give(who, contact, address=None):
    address = address or f'given-{uuid.uuid4().hex[:8]}@example.com'
    return address, _as(who).put(f'/wcapi/contact/{contact.pk}/', {'email': address}, format='json')


def _mark(contact):
    record = Email.objects.get(pk=Contact.objects.get(pk=contact.pk).email_id)
    return record, record.metadata['history'].get('address')


def test_a_rep_gives_the_address_and_sign_up_does_not_reach_the_login(desk):
    rep, person, _ = desk
    address, saved = _give(rep, person)
    assert saved.status_code == 200, saved.content
    assert _login(person) == address and 'opens no login until' in str(saved.content)
    record, mark = _mark(person)
    assert (mark['contact_id'], mark['role'], mark['confirmed']) == (rep.pk, 'rep', False)
    [said] = [c for c in record.comments['process'] if c.get('source') == 'login_address']
    assert 'role rep' in said['mgs'] and said['user_id'] == rep.pk

    contacts = Contact.objects.count()
    answer = _sign_up(address)

    assert answer.status_code == 202                  # a stranger is told nothing by it
    assert not mail.outbox and Contact.objects.count() == contacts
    assert not invitation.has_login(Contact.objects.get(pk=person.pk))


def _confirm_by_invite(clerk, person, record):
    sent = _as(clerk).post(f'/wcapi/contact/{person.pk}/invite/', {}, format='json')
    assert sent.status_code == 200, sent.content
    assert mail.outbox.pop().to == [record.email]


def _confirm_by_tick(clerk, person, record):
    ticked = _as(clerk).put(f'/wcapi/email/{record.pk}/', {'is_verified': True}, format='json')
    assert ticked.status_code == 200, ticked.content


@pytest.mark.parametrize('confirm', [_confirm_by_invite, _confirm_by_tick])
def test_once_an_employee_confirms_the_address_sign_up_does_as_before(desk, confirm):
    rep, person, _ = desk
    address, _saved = _give(rep, person)
    clerk = _person('sales')

    confirm(clerk, person, _mark(person)[0])

    _record, mark = _mark(person)
    assert mark['confirmed'] is True and mark['confirmed_by'] == clerk.pk and mark['contact_id'] == rep.pk
    assert _sign_up(address).status_code == 202
    assert mail.outbox[-1].to == [address]
    assert int(re.search(r'/accept\?c=(\d+)&t=', mail.outbox[-1].body).group(1)) == person.pk


def test_an_address_an_employee_types_over_the_reps_is_the_employees(desk):
    rep, person, _ = desk
    _give(rep, person)
    address, saved = _give(_person('sales'), person)
    assert saved.status_code == 200, saved.content
    assert _mark(person)[1] is None and login_address.is_confirmed(Contact.objects.get(pk=person.pk))
    _sign_up(address)
    assert mail.outbox[-1].to == [address]


def test_the_rep_sends_no_invitation_to_the_address_it_gave(desk):
    rep, person, _ = desk
    _give(rep, person)
    refused = _as(rep).post(f'/wcapi/contact/{person.pk}/invite/', {}, format='json')
    assert refused.status_code == 409 and refused.json()['error']['code'] == 'address_not_confirmed', refused.content
    assert not mail.outbox and not _mark(person)[1]['confirmed']


def test_placing_a_unit_with_the_person_sends_no_link_to_an_address_that_waits(desk):
    from types import SimpleNamespace
    from apps.products.services.serial.serial_assign import _make_assignee
    rep, person, _ = desk
    Contact.objects.filter(pk=person.pk).update(role='user')
    _give(rep, person)
    login = _make_assignee(Contact.objects.get(pk=person.pk), SimpleNamespace(serial_ida='SN-1'), None)
    assert (login['invited'], login['why']) == (False, 'address_not_confirmed')


def test_a_rep_is_refused_outside_its_scope_on_a_flagged_contact_and_on_a_second_address(desk):
    rep, person, elsewhere = desk
    _address, answer = _give(rep, elsewhere)
    assert answer.status_code == 404 and _login(elsewhere) is None, answer.content
    flagged = Contact.objects.create(email=None, role='user', name_first='Kit', is_staff=True,
                                     customer_id=person.customer_id, security_level=1)
    _address, answer = _give(rep, flagged)
    assert answer.status_code == 403 and _login(flagged) is None, answer.content
    first, answer = _give(rep, person)
    assert answer.status_code == 200
    _address, answer = _give(rep, person)                  # now it is a login: the company's staff correct it
    assert answer.status_code == 403 and _login(person) == first, answer.content


def test_nobody_from_outside_confirms_or_wipes_the_mark(desk):
    rep, person, _ = desk
    _give(rep, person)
    record, mark = _mark(person)
    agent = _as(_person('agent'))                          # the agent role edits every leaf of an Email record
    refused = agent.put(f'/wcapi/email/{record.pk}/', {'is_verified': True}, format='json')
    assert refused.status_code == 403 and refused.json()['error']['code'] == 'address_not_confirmed', refused.content
    for body in ({'metadata': {'history': {'address': {'confirmed': True}}}},
                 {'metadata.history.address.confirmed': True}, {'name': 'office'}):
        agent.put(f'/wcapi/email/{record.pk}/', body, format='json')
        assert _mark(person)[1] == mark, body


def test_a_claimed_record_is_marked_too(desk):
    """The contact's save takes over an Email record nobody owned, by a save that names its fields."""
    rep, person, _ = desk
    address = f'unowned-{uuid.uuid4().hex[:8]}@example.com'
    Email.objects.create(email=address)
    assert _give(rep, person, address)[1].status_code == 200
    assert _mark(person)[1]['confirmed'] is False
    assert not login_address.is_confirmed(Contact.objects.get(pk=person.pk))


def test_a_person_made_with_their_address_is_not_marked(desk):
    """serial~assign makes the contact and the address in one act: there was no login before to reach."""
    from apps.core.services.door import Actor, acts
    from apps.products.services.serial.serial_assign import _new_contact
    buyer = _person('customer')
    made = acts(lambda actor: _new_contact({'email': 'placed@example.com', 'name_first': 'Una'}, None))(Actor(user=buyer))
    assert login_address.is_confirmed(made) and _mark(made)[1] is None


def test_their_own_address_changed_by_the_person_is_theirs(desk):
    customer = Customer.objects.create(company='Own Works', security_level=1)
    me = _person('customer', customer_id=customer.pk, security_level=1)
    address, saved = _give(me, me)
    assert saved.status_code == 200, saved.content
    assert _login(me) == address and login_address.is_confirmed(Contact.objects.get(pk=me.pk))


def test_an_older_address_nobody_is_recorded_for_does_not_wait(desk):
    """Bill, 2026-12-26, Q707: "no. again if there are overlaps, staff must clean them up. wc3 should not delay."."""
    _rep, person, _ = desk
    address = f'older-{uuid.uuid4().hex[:8]}@example.com'
    Contact.objects.filter(pk=person.pk).update(email=address)
    Contact.objects.get(pk=person.pk).save()                    # our own code: the Email record, and no mark
    record, mark = _mark(person)
    for metadata in ({}, {'history': {}}, record.metadata):
        Email.objects.filter(pk=record.pk).update(metadata=metadata)
        assert mark is None and login_address.is_confirmed(Contact.objects.get(pk=person.pk))
    assert _sign_up(address).status_code == 202
    assert mail.outbox[-1].to == [address]
    assert int(re.search(r'/accept\?c=(\d+)&t=', mail.outbox[-1].body).group(1)) == person.pk


@pytest.fixture
def merged(desk, tmp_path, monkeypatch):
    """The rep's marked address on a second contact, and the person, who has none, merged by an admin. A merge
    gives nobody a login address, so the one with the address is the winner, as the refusal says."""
    from apps.core.services import record_dedup
    monkeypatch.setattr(record_dedup, 'DEDUP_JOURNAL_DIR', tmp_path)
    rep, person, _ = desk
    twin = Contact.objects.create(email=None, role='customer', name_first='Ola', customer_id=person.customer_id,
                                  security_level=1)
    address, saved = _give(rep, twin)
    assert saved.status_code == 200 and not login_address.is_confirmed(Contact.objects.get(pk=twin.pk)), saved.content
    admin = _as(_person('admin'))

    def merge(winner, loser):
        return admin.post('/wcapi/_manage/', {
            'action': 'merge_records',
            'params': {'model': 'contact', 'winner_id': winner.pk, 'loser_ids': [loser.pk]}}, format='json')
    refused = merge(person, twin)
    assert refused.status_code == 409 and 'make the one with the address the winner' in str(refused.content), refused.content
    assert _login(person) is None
    answer = merge(twin, person)
    assert answer.status_code == 200, answer.content
    assert _login(twin) == address and not Contact.objects.filter(pk=person.pk).exists()
    return rep, twin, address


def test_a_merge_confirms_no_address(merged):
    """Read of fix/w15, M2: the winner's save claims the Email record, and the admin merging was taken for its giver."""
    rep, person, address = merged
    record, mark = _mark(person)
    assert (mark['contact_id'], mark['role'], mark['confirmed']) == (rep.pk, 'rep', False)
    said = [c['mgs'] for c in record.comments['process'] if c.get('source') == 'login_address']
    assert len(said) == 1, said
    _sign_up(address)
    assert not mail.outbox


def test_an_employee_confirms_the_address_after_the_merge(merged):
    _rep, person, address = merged
    clerk = _person('sales')
    _confirm_by_invite(clerk, person, _mark(person)[0])
    assert _mark(person)[1]['confirmed_by'] == clerk.pk
    _sign_up(address)
    assert mail.outbox[-1].to == [address]


def test_a_tick_by_our_own_confirms_as_the_record_changes_hands(desk):
    """No verb acts here, so it is our own code: the owner and the tick in one save."""
    rep, person, _ = desk
    _give(rep, person)
    Email.objects.filter(pk=_mark(person)[0].pk).update(contact=None)
    record = Email.objects.get(pk=_mark(person)[0].pk)
    record.contact_id, record.is_verified = person.pk, True
    record.save()
    assert _mark(person)[1]['confirmed'] is True
