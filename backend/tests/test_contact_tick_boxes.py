"""A contact's is_superuser, is_staff and is_active take true or false and nothing else, and the
guard judges what the save will store (review of fix/w9, change 1; Q654: escalation stays closed).

Before this the guard read the payload its own way: "t" was false to the guard and true to the
field, so an admin became a superuser; a {mode, value} envelope was true to the guard and false to
the field, so the last superuser was demoted or made inactive."""
import uuid

import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from tests.utils import sign_in

pytestmark = pytest.mark.django_db

#: Everything Django's BooleanField reads as true, and what a person might type for it.
TRUE_SPELLINGS = ('t', 'True', '1', 'true', 'TRUE', 'yes', 'on', ' t ', 1, 1.0)
#: Everything it reads as false, what a person might type, and nothing at all.
FALSE_SPELLINGS = ('f', 'False', '0', 'false', 'FALSE', 'no', 'off', '', 0, 0.0, None)


def _checkbox(value):
    """As the form sends a checkbox, and the same with the older key: judged as the value inside."""
    return ({'mode': 'update', 'value': value}, {'task': 'update', 'value': value})


def _envelopes(value):
    """Every wrapped shape: the two the door reads as this value, and the ones it reads otherwise."""
    return _checkbox(value) + _not_a_checkbox(value)


def _not_a_checkbox(value):
    return ({'mode': 'insert', 'value': value}, {'mode': 'delete'}, {'mode': 'delete', 'value': value},
            {'value': value}, {'mode': 'update'}, [value])


def _person(role, **fields):
    return Contact.objects.create(email=f'{role}-{uuid.uuid4().hex[:8]}@example.com', role=role, **fields)


def _put(who, target, body):
    return sign_in(APIClient(), who).put(f'/wcapi/contact/{target.pk}/', body, format='json')


def _flags(contact):
    return tuple(Contact.objects.values_list('is_superuser', 'is_staff', 'is_active').get(pk=contact.pk))


@pytest.mark.parametrize('field', ['is_superuser', 'is_staff'])
def test_an_admin_raises_nobody_by_any_spelling_of_true(field):
    admin, pat = _person('admin'), _person('sales')
    for target in (admin, pat):
        for value in TRUE_SPELLINGS + _envelopes(True) + _envelopes('t'):
            answer = _put(admin, target, {field: value})
            assert answer.status_code in (400, 403), (target.role, value, answer.content)
            assert _flags(target) == (False, False, True), (target.role, value)


@pytest.mark.parametrize('key', ['is_superuser.x', 'is_superuser[0]', 'is_staff.value', 'is_active.x'])
def test_a_tick_box_is_sent_under_its_own_name(key):
    boss, pat = _person('admin', is_superuser=True, is_staff=True), _person('sales')
    answer = _put(boss, pat, {key: True})
    # A bracket that is no list[key=value] selector is refused one step earlier, by the one parser
    # of payload keys (L9-020, save._plain_key): still 400, by name, and nothing written.
    code = 'unknown_field' if '[' in key else 'not_a_boolean'
    assert answer.status_code == 400 and answer.json()['error']['code'] == code, answer.content
    assert key.split('.')[0].split('[')[0] in answer.json()['message']
    assert _flags(pat) == (False, False, True)


def test_a_superuser_is_told_by_name_what_is_not_a_boolean_and_true_still_works():
    boss, pat = _person('admin', is_superuser=True, is_staff=True), _person('sales')
    for field in ('is_superuser', 'is_staff', 'is_active'):
        for value in (TRUE_SPELLINGS + FALSE_SPELLINGS + _not_a_checkbox(True) + _not_a_checkbox(False)
                      + _checkbox('t') + _checkbox('f') + _checkbox(1) + _checkbox(0) + _checkbox(None)):
            if value == 'on' or value == 'off':
                continue        # the HTML checkbox words: the view makes them true and false
            answer = _put(boss, pat, {field: value})
            assert answer.status_code == 400 and 'not_a_boolean' in str(answer.content), (field, value, answer.content)
            assert field in answer.json()['message'] and 'true or false' in answer.json()['message']
            assert _flags(pat) == (False, False, True), (field, value)
    assert _put(boss, pat, {'is_superuser': True, 'is_staff': True}).status_code == 200
    assert _flags(pat) == (True, True, True)
    assert _put(boss, pat, {'is_superuser': False, 'is_active': False}).status_code == 200
    assert _flags(pat) == (False, True, False)
    # the form's checkbox shape carries the same true and false
    assert _put(boss, pat, {'is_superuser': {'mode': 'update', 'value': True},
                            'is_active': {'mode': 'update', 'value': True}}).status_code == 200
    assert _flags(pat) == (True, True, True)


@pytest.mark.parametrize('field', ['is_superuser', 'is_active'])
def test_the_last_superuser_stays_by_any_spelling_of_false(field):
    boss, admin = _person('admin', is_superuser=True, is_staff=True), _person('admin')
    for who in (boss, admin):
        for value in FALSE_SPELLINGS + _envelopes(False) + _envelopes('f') + _envelopes(None):
            answer = _put(who, boss, {field: value})
            assert answer.status_code in (400, 403), (who.role, value, answer.content)
            assert _flags(boss) == (True, True, True), (who.role, value)
    plain = _put(boss, boss, {field: False})
    assert plain.status_code == 403 and 'contact_account_guard' in str(plain.content)


def test_nobody_changes_their_own_superuser_tick_box_by_an_envelope():
    boss, _other = (_person('admin', is_superuser=True, is_staff=True) for _ in range(2))
    for value in FALSE_SPELLINGS + _envelopes(False):
        assert _put(boss, boss, {'is_superuser': value}).status_code in (400, 403), value
        assert _flags(boss) == (True, True, True)


def test_an_underscore_key_is_a_signal_and_writes_no_tick_box():
    admin = _person('admin')
    _put(admin, admin, {'_is_superuser': True, '_is_staff': 't', 'title': 'Buyer'})
    assert _flags(admin) == (False, False, True)


def test_a_new_contact_is_born_with_no_authority_from_an_admin():
    admin = _person('admin')
    client = sign_in(APIClient(), admin)
    for body in ({'is_superuser': True}, {'is_superuser': 't'}, {'is_staff': {'mode': 'update', 'value': True}}):
        before = Contact.objects.count()
        made = client.post('/wcapi/contact/', body, format='json')
        assert made.status_code in (400, 403), (body, made.content)
        assert Contact.objects.count() == before
    assert not Contact.objects.filter(is_superuser=True).exists()


def test_our_own_code_is_held_to_true_or_false_too():
    pat = _person('sales')
    for value in ('t', 1, {'mode': 'update', 'value': 't'}, {'mode': 'delete'}):
        with pytest.raises(Refused) as refused:
            save_record(Actor.system(), {'is_superuser': value}, model_key='contact', record_id=pat.pk)
        assert refused.value.status == 400 and refused.value.code == 'not_a_boolean'
    assert _flags(pat) == (False, False, True)


def test_the_guard_judges_what_will_be_stored_not_the_payload():
    """The second line: whatever put it there, a value on the record that is not a boolean, or
    that differs from the stored one, is judged before the write."""
    from apps.core.views.save_view import contact_tick_box_denial
    admin, pat = _person('admin'), _person('sales')
    was = {'is_superuser': False, 'is_staff': False, 'is_active': True, 'role': 'sales'}
    for value in ('t', 1, True):
        pat.is_superuser = value
        field, why = contact_tick_box_denial(admin, pat, was, True)
        assert field == 'is_superuser' and why
    pat.is_superuser = False
    assert contact_tick_box_denial(admin, pat, was, True) is None
