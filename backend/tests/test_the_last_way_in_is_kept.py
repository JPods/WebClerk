"""The last superuser, or the only admin, does not remove their own sign-in address, and add_owner finds a contact whose
address was removed (review of release/next-20261228, S2)."""
import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from rest_framework.test import APIClient

from apps.communications.models import Email
from apps.core.models import Contact
from tests.test_nobody_becomes_an_agent import _as, _row, shipped_access  # noqa: F401
from tests.test_only_an_admin_changes_anothers_login import _login

pytestmark = pytest.mark.django_db
BOTH = pytest.mark.parametrize('flags', [{'is_superuser': True}, {}], ids=['superuser', 'admin'])
ROADS = pytest.mark.parametrize('how', ['blank', 'delete row', 'blank row'])


def _remove(api, contact, how):
    row = _row(contact)
    if how == 'blank':
        return api.put(f'/wcapi/contact/{contact.pk}/', {'email': ''}, format='json')
    if how == 'delete row':
        return api.delete(f'/wcapi/email/{row.pk}/')
    return api.put(f'/wcapi/email/{row.pk}/', {'email': ''}, format='json')


@pytest.fixture
def alone(shipped_access):  # noqa: F811
    Contact.objects.all().delete()


@BOTH
@ROADS
def test_the_only_way_in_is_not_removed(alone, flags, how):
    boss = _login('admin', **flags)
    address, row = boss.email, _row(boss).pk
    _login('agent')                                              # an agent's login is no way in for a person
    Contact.objects.create(email='zz-new@example.com', role='admin', **flags)       # nor one that never chose a password
    answer = _remove(_as(boss), boss, how)
    assert answer.status_code == 409 and answer.json()['error']['code'] == 'last_sign_in_address', answer.content
    assert 'type the new address in its place' in answer.json()['message']
    boss.refresh_from_db()
    assert (boss.email, boss.email_id) == (address, row) and Email.objects.get(pk=row).contact_id == boss.pk


@BOTH
@ROADS
def test_with_another_who_can_sign_in_it_goes(alone, flags, how):
    boss, _ = _login('admin', **flags), _login('admin', **flags)
    answer = _remove(_as(boss), boss, how)
    assert answer.status_code == 200, answer.content
    boss.refresh_from_db()
    assert not boss.email


def test_an_admin_is_no_way_in_as_a_superuser_and_a_superuser_is_one_as_an_admin(alone):
    owner, admin = _login('admin', is_superuser=True), _login('admin')
    assert _remove(_as(owner), owner, 'blank').status_code == 409
    assert _remove(_as(owner), admin, 'blank').status_code == 200


@BOTH
def test_the_address_is_changed_all_the_same(alone, flags):
    boss = _login('admin', **flags)
    assert _as(boss).put(f'/wcapi/email/{_row(boss).pk}/', {'email': 'zz-moved@example.com'}, format='json').status_code == 200
    boss.refresh_from_db()
    assert boss.email == 'zz-moved@example.com'


def _add_owner(address):
    out = io.StringIO()
    call_command('add_owner', '--email', address, '--first', 'Pat', '--last', 'Lee', '--link', stdout=out)
    return out.getvalue()


def test_add_owner_gives_back_the_address_that_was_blanked(alone, settings):
    settings.PORTAL_URL = 'https://zz.example.com'
    boss = _login('admin', is_superuser=True)
    address, old = boss.email, boss.password
    Contact.objects.filter(pk=boss.pk).update(email=None, email_id=None)          # blanked before this was refused
    said = _add_owner(address)
    boss.refresh_from_db()
    assert boss.email == address and boss.is_superuser and boss.email_id == _row(boss).pk
    assert 'is it again' in said and f'/accept?c={boss.pk}&t=' in said
    assert boss.password != old and not boss.has_usable_password()
    assert Contact.objects.filter(is_superuser=True).count() == 1

    link = next(line for line in said.splitlines() if '/accept?' in line)
    chosen = 'zz-Quite-long-7731'
    done = APIClient().post('/wcapi/accept/', {'c': str(boss.pk), 't': link.rsplit('t=', 1)[1], 'password': chosen}, format='json')
    assert done.status_code == 200, done.content
    assert APIClient().post('/wcapi/login/', {'email': address, 'password': chosen}, format='json').status_code == 200


def test_add_owner_names_the_login_of_a_contact_found_by_another_address(alone, settings):
    settings.PORTAL_URL = 'https://zz.example.com'
    boss = _login('admin')
    Email.objects.create(contact=boss, email='zz-second@example.com')
    with pytest.raises(CommandError, match=f'signs in as {boss.email}'):
        _add_owner('zz-second@example.com')
    assert not Contact.objects.get(pk=boss.pk).is_superuser
