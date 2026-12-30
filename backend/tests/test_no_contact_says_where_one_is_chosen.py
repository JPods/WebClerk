"""A document with no contact is not emailed, and the answer says where its contact is chosen (browser pass m21,
defect 13).

The steps: accounting makes an invoice by choosing the customer; bill_to then shows that customer's attention name
and email address, yet the invoice has no contact of its own. Released and emailed from the list it answered
"Invoice <number> was not emailed: it names no contact to send it to." and a new user, looking at a name and an
address on the form, was not told what to press. Choosing the customer fills the bill_to snapshot and never the
document's contact_id (party_fill._take); only the "contact" button beside a person does (party_fill.take_party_from).
"""
import pytest

from apps.core.models import Contact
from apps.orgs.models import Customer
from apps.transactions.models import Invoice
from apps.transactions.services import email_documents
from tests.command_roles import login, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


def _email(client, invoice):
    return client.post('/wcapi/_manage/', {'action': 'email_documents', 'params': {'model': 'invoice', 'ids': [invoice.pk]}},
                       format='json')


def test_an_invoice_made_by_choosing_the_customer_is_told_where_the_contact_is_chosen(shipped_access, chart_of_accounts):  # noqa: F811
    _person, client = login('accounting')
    buyer = Customer.objects.create(company='ZZ M24 No Contact', security_level=1)
    made = client.post('/wcapi/invoice/', {}, format='json')
    assert made.status_code in (200, 201), made.content
    pk = made.json()['data']['record']['id']
    version = Invoice.objects.values_list('version', flat=True).get(pk=pk)
    saved = client.put(f'/wcapi/invoice/{pk}/', {'version': version, 'customer_id': buyer.pk}, format='json')
    assert saved.status_code == 200, saved.content
    invoice = Invoice.objects.get(pk=pk)
    assert invoice.customer_id == buyer.pk and not invoice.contact_id      # the customer is chosen; no contact is
    Invoice.objects.filter(pk=pk).update(status='released')

    answer = _email(client, invoice)

    assert answer.status_code == 200, answer.content
    row, = answer.json()['data']['refused']
    assert row['code'] == 'email_no_contact'
    assert row['message'] == (f'Invoice {invoice.ida or invoice.pk} was not emailed: it names no contact to send it to. '
                              'Open it, press "contacts ▾" beside bill_to, and press "contact" beside the person it goes '
                              'to: that fills contact_id.')


def test_the_words_are_the_forms_own_controls():
    """The refusal names the two controls as PartyContacts.tsx spells them; a renamed button fails here."""
    from pathlib import Path
    form = (Path(__file__).resolve().parents[2]
            / 'frontend/src/apps/transactions/components/detail/PartyContacts.tsx').read_text()
    assert 'contacts ▾' in email_documents.WHERE_THE_CONTACT_IS_CHOSEN and '>contacts ▾</button>' in form
    assert 'press "contact" beside' in email_documents.WHERE_THE_CONTACT_IS_CHOSEN and "contact: 'contact'" in form


def test_one_with_a_contact_is_not_refused_for_it(shipped_access, chart_of_accounts):  # noqa: F811
    _person, client = login('accounting')
    buyer = Contact.objects.create(email='buyer@customer.test', name_first='Real', name_last='Buyer', security_level=1)
    invoice = Invoice.objects.create(customer=Customer.objects.create(company='ZZ M24 Has Contact', security_level=1),
                                     contact_id=buyer.pk, security_level=1)
    Invoice.objects.filter(pk=invoice.pk).update(status='released')
    answer = _email(client, invoice).json()['data']
    assert 'email_no_contact' not in [r['code'] for r in answer['refused']]
