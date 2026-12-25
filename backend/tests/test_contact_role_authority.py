"""Who may give which role (Bill, 2026-12-25, Q649; "superusers are limited").

Only an admin sets a role, to a value in access.LOGIN_ROLES; nobody changes their own. Only a
superuser writes is_superuser or is_staff, on another contact (Q654: owners set up superusers as
they see fit); the last superuser stays one; and an admin does not take over a superuser's login
by changing its email, password, role or active tick-box. Before this an
admin could save role 'superuser' or is_superuser on any contact, their own included."""
import secrets
import uuid

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services import invitation
from tests.utils import sign_in

pytestmark = pytest.mark.django_db


def _person(role, **fields):
    return Contact.objects.create(email=f'{role}-{uuid.uuid4().hex[:8]}@example.com', role=role, **fields)


def _as(who):
    return sign_in(APIClient(), who)


def _make(admin, role='sales'):
    """As the contact form does: new, then the first save with name, email and role."""
    client = _as(admin)
    made = client.post('/wcapi/contact/', {}, format='json')
    assert made.status_code == 200, made.content
    rid = made.json()['data']['id']
    saved = client.put(f'/wcapi/contact/{rid}/', {'name_first': 'Pat', 'name_last': 'Lee', 'role': role,
                                                  'email': f'pat-{uuid.uuid4().hex[:8]}@example.com'}, format='json')
    assert saved.status_code == 200, saved.content
    return Contact.objects.get(pk=rid)


def test_an_admin_gives_an_employee_role_or_admin_and_nothing_higher():
    admin = _person('admin')
    pat = _make(admin, 'sales')
    client = _as(admin)
    assert client.put(f'/wcapi/contact/{pat.pk}/', {'role': 'admin'}, format='json').status_code == 200
    for body in ({'role': 'superuser'}, {'role': 'no-such-role'}, {'role[0]': 'admin'},
                 {'is_superuser': True}, {'is_staff': True}):
        refused = client.put(f'/wcapi/contact/{pat.pk}/', body, format='json')
        assert refused.status_code == 403 and 'contact_account_guard' in str(refused.content), (body, refused.content)
    pat.refresh_from_db()
    assert pat.role == 'admin' and not pat.is_superuser and not pat.is_staff
    # the form sends back what is stored: that is no write
    assert client.put(f'/wcapi/contact/{pat.pk}/', {'is_superuser': False, 'is_staff': False, 'role': 'admin',
                                                    'title': 'Buyer'}, format='json').status_code == 200


def test_a_superuser_grants_and_removes_superuser_on_another_contact():
    """Bill, 2026-12-25, Q654: "setup superusers as they see fit"."""
    boss = _person('admin', is_superuser=True, is_staff=True)
    pat = _make(boss, 'sales')
    client = _as(boss)
    assert client.put(f'/wcapi/contact/{pat.pk}/', {'is_superuser': True, 'is_staff': True}, format='json').status_code == 200
    pat.refresh_from_db()
    assert pat.is_superuser and pat.is_staff
    assert client.put(f'/wcapi/contact/{pat.pk}/', {'is_superuser': False}, format='json').status_code == 200
    pat.refresh_from_db()
    assert not pat.is_superuser
    # superuser is the tick-box, never a value of role
    assert client.put(f'/wcapi/contact/{pat.pk}/', {'role': 'superuser'}, format='json').status_code == 403


def test_nobody_changes_their_own_superuser_tick_box_or_role():
    boss, other = (_person('admin', is_superuser=True, is_staff=True) for _ in range(2))
    client = _as(boss)
    for body in ({'is_superuser': False}, {'role': 'sales'}):
        refused = client.put(f'/wcapi/contact/{boss.pk}/', body, format='json')
        assert refused.status_code == 403 and 'contact_account_guard' in str(refused.content), body
    boss.refresh_from_db()
    assert boss.is_superuser and boss.role == 'admin' and other.is_superuser


def test_the_last_superuser_is_not_demoted_made_inactive_or_deleted():
    boss = _person('admin', is_superuser=True, is_staff=True)
    idle = _person('admin', is_superuser=True, is_staff=True, is_active=False)   # does not count
    client = _as(boss)
    off = client.put(f'/wcapi/contact/{boss.pk}/', {'is_active': False}, format='json')
    assert off.status_code == 403 and 'last superuser' in off.json()['message']
    gone = client.delete(f'/wcapi/contact/{boss.pk}/')
    assert gone.status_code == 409 and 'last_superuser' in str(gone.content)
    boss.refresh_from_db()
    assert boss.is_superuser and boss.is_active

    second = _person('admin', is_superuser=True, is_staff=True)
    assert _as(second).put(f'/wcapi/contact/{boss.pk}/', {'is_superuser': False}, format='json').status_code == 200
    # now `second` is the last one: an inactive superuser cannot be the reason it may go
    assert _as(second).put(f'/wcapi/contact/{second.pk}/', {'is_active': False}, format='json').status_code == 403
    assert idle.is_superuser


def test_a_new_contact_takes_no_authority_from_the_new_verb():
    admin = _person('admin')
    made = _as(admin).post('/wcapi/contact/', {'is_superuser': True, 'is_staff': True, 'role': 'superuser'},
                           format='json')
    if made.status_code == 200:
        born = Contact.objects.get(pk=made.json()['data']['id'])
        assert not born.is_superuser and not born.is_staff and born.role != 'superuser'
    else:
        assert made.status_code in (400, 403), made.content


def test_nobody_raises_their_own_role():
    for role, wanted in (('sales', 'admin'), ('admin', 'superuser'), ('admin', 'accounting'), ('customer', 'sales')):
        me = _person(role)
        refused = _as(me).put(f'/wcapi/contact/{me.pk}/', {'role': wanted}, format='json')
        assert refused.status_code == 403, (role, wanted, refused.content)
        me.refresh_from_db()
        assert me.role == role
    me = _person('admin')
    assert _as(me).put(f'/wcapi/contact/{me.pk}/', {'is_superuser': True}, format='json').status_code == 403
    me.refresh_from_db()
    assert not me.is_superuser


def test_a_role_that_is_not_admin_sets_no_role_on_anyone():
    pat = _person('user')
    for role in ('sales', 'accounting', 'support', 'agent'):
        refused = _as(_person(role)).put(f'/wcapi/contact/{pat.pk}/', {'role': 'sales'}, format='json')
        assert refused.status_code in (403, 404), (role, refused.content)
    pat.refresh_from_db()
    assert pat.role == 'user'


def test_an_admin_does_not_take_over_a_superusers_login():
    admin = _person('admin')
    boss = _person('admin', is_superuser=True, is_staff=True)
    was = boss.email
    client = _as(admin)
    for body in ({'password': secrets.token_urlsafe(16)}, {'email': 'other@example.com'}, {'role': 'sales'},
                 {'is_active': False}):
        refused = client.put(f'/wcapi/contact/{boss.pk}/', body, format='json')
        assert refused.status_code == 403, (body, refused.content)
    boss.refresh_from_db()
    assert boss.email == was and boss.role == 'admin' and boss.is_active and not invitation.has_login(boss)


def test_a_role_is_stored_as_the_door_reads_it():
    """Review of fix/w9, item 9: "ADMIN " read as admin and was stored as typed, and every later
    request from that login answered 401 "Invalid role in token"."""
    admin, other, pat = _person('admin'), _person('admin'), _person('sales')
    assert _as(admin).put(f'/wcapi/contact/{admin.pk}/', {'role': 'ADMIN ', 'title': 'Owner'}, format='json').status_code == 200
    assert _as(other).put(f'/wcapi/contact/{pat.pk}/', {'role': ' Warehouse'}, format='json').status_code == 200
    admin.refresh_from_db(), pat.refresh_from_db()
    assert admin.role == 'admin' and pat.role == 'warehouse'
