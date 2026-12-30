"""Export vCard answers for the contact that is open, active or not (browser walk 2026-12-30, defect 27).

Sales opened a contact marked not active (19 of the demo's are; they are on the contact list and open like any other),
pressed Report, EXPORTS, Export vCard, and read "Error: Contact 23 not found"."""
import pytest

from apps.core.models import Contact
from tests.command_roles import login, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


def _export(client, action, params):
    answer = client.post('/wcapi/_manage/', {'action': action, 'params': params}, format='json')
    assert answer.status_code == 200, answer.content
    return answer.json()['data']


def test_a_contact_that_is_not_active_exports(shipped_access):  # noqa: F811
    person = Contact.objects.create(name_first='Ines', name_last='Past', email='ines@customer.test', security_level=1,
                                    is_active=False)
    out = _export(login('sales')[1], 'export_vcard', {'contact_id': person.pk})
    assert 'error' not in out, out
    assert 'Ines' in out['vcard'] and out['filename'].startswith('Ines_Past_')


def test_chosen_from_the_list_with_an_active_one_both_export(shipped_access):  # noqa: F811
    gone = Contact.objects.create(name_first='Ines', name_last='Past', email='ines@customer.test', security_level=1, is_active=False)
    here = Contact.objects.create(name_first='Vera', name_last='Card', email='vera@customer.test', security_level=1)
    out = _export(login('sales')[1], 'export_vcards', {'contact_ids': [gone.pk, here.pk]})
    assert out['count'] == 2 and 'Ines' in out['vcard'] and 'Vera' in out['vcard']


def test_an_id_nobody_has_is_still_not_found(shipped_access):  # noqa: F811
    out = _export(login('sales')[1], 'export_vcard', {'contact_id': 99999999})
    assert out.get('error') == 'Contact 99999999 not found'
