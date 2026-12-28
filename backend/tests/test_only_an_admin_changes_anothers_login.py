"""Bill, 2026-12-28, Q812: only an admin or a superuser changes another login's sign-in address or password. A
warehouse login moved a bookkeeper's address, asked for a new password at the new one and was the bookkeeper."""
import uuid

import pytest
from django.core import mail
from django.utils.crypto import get_random_string

from apps.communications.models import Email
from apps.core.models import Contact
from apps.core.services.access import EMPLOYEE_ROLES
from tests.test_nobody_becomes_an_agent import _as, _person, _row, shipped_access  # noqa: F401
from tests.test_staff_invitation import mail_set_up, own_cache  # noqa: F401

pytestmark = pytest.mark.django_db
STAFF = [r for r in EMPLOYEE_ROLES if r not in ('superuser', 'admin')]


def _login(role, **fields):
    person = _person(role, **fields)
    person.set_password(get_random_string(20))
    person.save()
    Email.objects.filter(contact=person).update(security_level=1)
    return Contact.objects.get(pk=person.pk)


def _new():
    return f'new-{uuid.uuid4().hex[:8]}@example.com'


@pytest.mark.parametrize('target', STAFF + ['admin', 'agent', 'rep', 'customer', 'vendor'])
@pytest.mark.parametrize('role', STAFF)
def test_no_employee_takes_over_another_login(role, target):
    """The whole chain, each road to the address, then the password and the link at the new address."""
    from apps.core.services.invitation import request_reset
    thief, owner, thiefs_box = _login(role), _login(target), _new()
    client, path, row = _as(thief), f'/wcapi/contact/{owner.pk}/', _row(owner)
    spare = Email.objects.create(contact_id=thief.pk, email=_new(), security_level=1)
    for answer in (client.put(path, {'email': thiefs_box}, format='json'),
                   client.put(path, {'email': {'mode': 'update', 'value': thiefs_box}}, format='json'),
                   client.put(path, {'email': ''}, format='json'),
                   client.put(path, {'email_id': spare.pk}, format='json'),
                   client.put(path, {'password': get_random_string(20)}, format='json'),
                   client.put(f'/wcapi/email/{row.pk}/', {'email': thiefs_box}, format='json'),
                   client.put(f'/wcapi/email/{row.pk}/', {'contact_id': thief.pk}, format='json')):
        assert answer.status_code == 403, answer.content
        assert 'ask' in answer.json()['message'].lower(), answer.content
    assert client.delete(f'/wcapi/email/{row.pk}/').status_code == 403
    after = Contact.objects.get(pk=owner.pk)
    assert (after.email, after.password, after.email_id) == (owner.email, owner.password, owner.email_id)
    assert Email.objects.filter(pk=row.pk, contact_id=owner.pk, email=owner.email).exists()
    assert request_reset(thiefs_box) is False


@pytest.mark.parametrize('role', STAFF)
def test_staff_edit_the_rest_of_the_contact_and_their_own_sign_in(role):
    me, colleague = _login(role), _login('sales')
    client = _as(me)
    same = {'email': colleague.email, 'title': 'Lead', 'name_last': 'Lee'}               # the form sends the address back
    assert client.put(f'/wcapi/contact/{colleague.pk}/', same, format='json').status_code == 200
    assert client.put(f'/wcapi/email/{_row(colleague).pk}/', {'name': 'office'}, format='json').status_code == 200
    no_login = _person('customer')
    assert client.put(f'/wcapi/contact/{no_login.pk}/', {'email': _new()}, format='json').status_code == 200
    mine = _new()
    assert client.put(f'/wcapi/contact/{me.pk}/', {'email': mine}, format='json').status_code == 200
    assert Contact.objects.get(pk=me.pk).email == mine


def test_an_agent_a_rep_and_a_connection_move_none_either():
    from apps.core.views.save_view import login_address_denial
    owner = _login('customer')
    for who in (_login('agent'), _login('rep'), _login('vendor'), None):
        assert 'ask an admin' in login_address_denial(who, owner)


@pytest.mark.parametrize('road', ['contact', 'email row'])
def test_an_admin_does_and_the_old_address_is_told(mail_set_up, django_capture_on_commit_callbacks, road):
    owner = _login('accounting')
    old, new = owner.email, _new()
    admin = _as(_login('admin'))
    path = f'/wcapi/contact/{owner.pk}/' if road == 'contact' else f'/wcapi/email/{_row(owner).pk}/'
    with django_capture_on_commit_callbacks(execute=True):
        assert admin.put(path, {'email': new}, format='json').status_code == 200
    assert Contact.objects.get(pk=owner.pk).email == new
    [told] = mail.outbox
    assert told.to == [old] and 'was changed' in told.subject and new not in told.body


def test_nobody_is_told_with_no_mail_connection_or_when_it_is_no_login_or_their_own(
        django_capture_on_commit_callbacks, request):
    admin = _as(_login('admin'))
    with django_capture_on_commit_callbacks(execute=True):
        owner = _login('sales')
        assert admin.put(f'/wcapi/contact/{owner.pk}/', {'email': _new()}, format='json').status_code == 200
    assert not mail.outbox
    request.getfixturevalue('mail_set_up')
    with django_capture_on_commit_callbacks(execute=True):
        for who, target in ((admin, _person('customer')), (_as(owner), owner)):
            assert who.put(f'/wcapi/contact/{target.pk}/', {'email': _new()}, format='json').status_code == 200
        assert admin.put(f'/wcapi/contact/{owner.pk}/', {'password': get_random_string(20)}, format='json').status_code == 200
    assert not mail.outbox


def test_a_mail_server_that_refuses_does_not_undo_the_change(mail_set_up, monkeypatch, django_capture_on_commit_callbacks):
    from common import outbound_mail

    def refuses(**k):
        raise OSError('refused')
    monkeypatch.setattr(outbound_mail, 'send', refuses)
    owner, new = _login('sales'), _new()
    with django_capture_on_commit_callbacks(execute=True):
        assert _as(_login('admin')).put(f'/wcapi/contact/{owner.pk}/', {'email': new}, format='json').status_code == 200
    assert Contact.objects.get(pk=owner.pk).email == new


# ── a sign-in address never moves by itself ──────────────────────────────

def _add(client, owner, address):
    rid = client.post('/wcapi/email/', {}, format='json').json()['data']['id']
    return rid, client.put(f'/wcapi/email/{rid}/', {'contact_id': owner.pk, 'email': address}, format='json')


def _left(owner):
    from apps.core.services.verbs import open_admin_actions
    now = Contact.objects.get(pk=owner.pk)
    assert not now.email and now.email_id is None, (now.email, now.email_id)
    return open_admin_actions(refs__no_sign_in_address__contact_id=owner.pk).count()


@pytest.mark.parametrize('road', ['deleted', 'given to another contact'])
@pytest.mark.parametrize('role', ['accounting', 'customer'])
def test_the_login_does_not_pass_to_an_address_staff_added(role, road):
    """The probe: a warehouse login added its own address to a colleague's contact, which is ordinary work; an
    admin then deleted the first one, and the login passed to the added one."""
    owner, thief, admin, planted = _login(role), _as(_login('warehouse')), _as(_login('admin')), _new()
    first = _row(owner)
    rid, added = _add(thief, owner, planted)
    assert added.status_code == 200 and Contact.objects.get(pk=owner.pk).email == owner.email
    if road == 'deleted':
        answer = admin.delete(f'/wcapi/email/{first.pk}/')
    else:
        answer = admin.put(f'/wcapi/email/{first.pk}/', {'contact_id': _person('vendor').pk, 'email': _new()}, format='json')
    assert answer.status_code == 200, answer.content
    said = answer.content.decode()
    assert 'now has no sign-in address' in said and 'An admin' in said, said
    assert _left(owner) == 1
    # nor later, by any ordinary save, nor by staff retyping it or adding another
    assert thief.put(f'/wcapi/email/{rid}/', {'name': 'office'}, format='json').status_code == 200
    assert thief.put(f'/wcapi/contact/{owner.pk}/', {'title': 'Lead'}, format='json').status_code == 200
    assert admin.put(f'/wcapi/contact/{owner.pk}/', {'title': 'Head'}, format='json').status_code == 200
    assert admin.put(f'/wcapi/email/{rid}/', {'name': 'billing'}, format='json').status_code == 200
    assert thief.put(f'/wcapi/email/{rid}/', {'email': _new()}, format='json').status_code == 403
    assert _add(thief, owner, _new())[1].status_code == 403
    assert _left(owner) == 1


@pytest.mark.parametrize('road', ['on the contact', 'one it has', 'a new email record', 'by the person'])
def test_an_admin_or_the_person_chooses_the_next_one(road):
    owner, admin, new = _login('sales'), _as(_login('admin')), _new()
    other = _new()
    assert _add(admin, owner, other)[1].status_code == 200
    assert admin.delete(f'/wcapi/email/{_row(owner).pk}/').status_code == 200
    path = f'/wcapi/contact/{owner.pk}/'
    if road == 'a new email record':
        answer = _add(admin, owner, new)[1]
    else:
        new = other if road == 'one it has' else new
        answer = (_as(Contact.objects.get(pk=owner.pk)) if road == 'by the person' else admin).put(path, {'email': new}, format='json')
    assert answer.status_code == 200, answer.content
    now = Contact.objects.get(pk=owner.pk)
    assert now.email == new and Email.objects.get(pk=now.email_id).email == new


def test_a_contact_that_is_no_login_still_takes_its_next_address():
    person, admin, second = _person('customer'), _as(_login('admin')), _new()
    assert _add(admin, person, second)[1].status_code == 200
    answer = admin.delete(f'/wcapi/email/{_row(person).pk}/')
    assert answer.status_code == 200 and 'messages' not in answer.json()['data']
    assert Contact.objects.get(pk=person.pk).email == second


@pytest.mark.parametrize('ours', [{'role': 'sales'}, {'role': 'user', 'is_employee': True}, {'role': 'user', 'is_staff': True}])
def test_an_invited_employee_with_no_password_yet_is_guarded_as_a_login(ours):
    fields = dict(ours)
    invited, clerk, admin = _person(fields.pop('role'), **fields), _as(_login('warehouse')), _as(_login('admin'))
    row = _row(invited)
    Email.objects.filter(pk=row.pk).update(security_level=1)
    for answer in (clerk.put(f'/wcapi/contact/{invited.pk}/', {'email': _new()}, format='json'),
                   clerk.put(f'/wcapi/email/{row.pk}/', {'email': _new()}, format='json')):
        assert answer.status_code == 403 and 'ask an admin' in answer.json()['message'], answer.content
    assert _add(clerk, invited, _new())[1].status_code == 200
    assert admin.delete(f'/wcapi/email/{row.pk}/').status_code == 200 and _left(invited) == 1
