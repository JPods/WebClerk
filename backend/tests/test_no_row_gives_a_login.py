"""No row of a bundle gives authority or a login (bundle door review B1).

A contact row that names a password, the tick-boxes, a role, is_active, or the address an existing
login signs in with stops the bundle when it is read: at the preview, at each approval and at the
import. The values here are stand-ins that open nothing.
"""
import uuid

import pytest

from apps.core.models import Contact
from apps.sync.models import Bundle, Connection
from apps.sync.services import bundle_import
from apps.sync.services.bundle_import import Refused

pytestmark = pytest.mark.django_db
STAND_IN = 'zz-not-a-password'


def _bundle(records):
    conn = Connection.objects.create(name='Outside cleanup', type='manual')
    return Bundle.objects.create(connection=conn, direction='push', model_name='contact', payload={'records': records})


def _row(contact=None, **fields):
    return {'model_name': 'contact', 'uuid': str(contact.uuid if contact else uuid.uuid4()), **fields}


def _refusal(records):
    with pytest.raises(Refused) as refused:
        bundle_import._records(_bundle(records))
    return refused.value


@pytest.mark.parametrize('field, value', [
    ('password', STAND_IN), ('is_active', True), ('is_superuser', True), ('is_staff', True), ('role', 'customer'),
    ('groups', [1]), ('user_permissions', [1]), ('security_level', 9), ('refs', {'roles': ['admin']}),
    ('metadata', {'zz': 1}),
])
def test_a_contact_row_with_a_way_in_stops_the_bundle(field, value):
    person = Contact.objects.create(email='zz-b1@example.com', name_first='Zz')
    refusal = _refusal([_row(name_first='Other'), _row(person, **{field: value})])
    assert refusal.code == 'authority_fields' and refusal.status == 409
    assert f'Row 1 (contact {person.uuid})' in refusal.message and field in refusal.message
    assert STAND_IN not in refusal.message and 'Row 0' not in refusal.message


def test_the_form_a_checkbox_sends_is_judged_the_same():
    refusal = _refusal([_row(**{'is_superuser': {'mode': 'update', 'value': True}})])
    assert refusal.code == 'authority_fields'


def test_the_address_of_a_login_is_not_moved_by_a_file():
    person = Contact.objects.create(email='zz-login@example.com', name_first='Zz')
    person.set_password(STAND_IN + '-1A!')
    person.save()
    refusal = _refusal([_row(person, email='zz-elsewhere@example.com')])
    assert refusal.code == 'authority_fields' and 'signs in' in refusal.message
    assert len(bundle_import._records(_bundle([_row(person, email='ZZ-Login@example.com', name_first='Same')]))) == 1


def test_the_address_of_an_admin_not_yet_signed_in_is_not_moved_either():
    admin = Contact.objects.create(email='zz-admin@example.com', role='admin')
    assert _refusal([_row(admin, email='zz-elsewhere@example.com')]).code == 'authority_fields'


def test_a_new_person_and_an_address_for_someone_with_no_login_come_in():
    nobody = Contact.objects.create(email='', name_first='Zz')
    rows = bundle_import._records(_bundle([_row(email='zz-new@example.com', name_first='New'),
                                           _row(nobody, email='zz-first@example.com')]))
    assert len(rows) == 2


def test_a_row_of_another_model_carries_no_authority_either():
    refusal = _refusal([{'model_name': 'item', 'uuid': str(uuid.uuid4()), 'name': 'zz', 'security_level': 9}])
    assert refusal.code == 'authority_fields'
