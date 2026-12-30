"""Choosing a document's customer also makes that customer's primary contact the document's contact, for a quote, an
order and an invoice (Bill, 2026-12-30, Q886: "yes").

Before, choosing a customer filled the bill_to snapshot and never the document's contact_id (browser pass m21, defect
13), so an invoice that showed a name and an address under bill_to "names no contact to send it to". The server fills
it (party_fill._take_primary_contact), only when the document names no contact, and never over one a person chose.
The automatic emails go to that person at their own events and no other: the fill itself sends nothing.
"""
import pytest
from django.core import mail

from apps.core.models import Contact, Setting
from apps.core.models.setting_pydantic import AutomaticEmail
from apps.orgs.models import Customer
from apps.transactions.models import Invoice, Order, Quote
from apps.transactions.services import email_documents
from tests.command_roles import login, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db

MODELS = {'quote': Quote, 'order': Order, 'invoice': Invoice}


def _customer(company, person=None):
    """A customer, and its primary contact when ``person`` is a first name."""
    buyer = Customer.objects.create(company=company, security_level=1)
    if person is None:
        return buyer, None
    contact = Contact.objects.create(email=f'{person.lower()}@{company.lower().replace(" ", "")}.test', name_first=person,
                                     name_last='Buyer', attention=f'{person} Buyer', customer_id=buyer.pk, security_level=1)
    Customer.objects.filter(pk=buyer.pk).update(contact_id=contact.pk)
    buyer.refresh_from_db()
    return buyer, contact


def _new(client, model) -> int:
    made = client.post(f'/wcapi/{model}/', {}, format='json')
    assert made.status_code in (200, 201), made.content
    return made.json()['data']['record']['id']


def _choose(client, model, pk, **values):
    version = MODELS[model].objects.values_list('version', flat=True).get(pk=pk)
    saved = client.put(f'/wcapi/{model}/{pk}/', {'version': version, **values}, format='json')
    assert saved.status_code == 200, saved.content
    return [m for m in saved.json()['data'].get('messages', []) if isinstance(m, str)]


@pytest.mark.parametrize('model', MODELS)
def test_choosing_the_customer_sets_its_primary_contact_as_the_documents_contact(shipped_access, chart_of_accounts, model):  # noqa: F811
    client = login('accounting' if model == 'invoice' else 'sales')[1]
    buyer, ann = _customer('ZZ Has Primary', 'Ann')
    pk = _new(client, model)
    said = _choose(client, model, pk, customer_id=buyer.pk)
    document = MODELS[model].objects.get(pk=pk)
    assert document.customer_id == buyer.pk and document.contact_id == ann.pk
    assert "Contact set to Ann Buyer, ZZ Has Primary's primary contact." in said
    # and the form's own read shows it
    record = client.get(f'/wcapi/{model}/{pk}/').json()['data']['record']
    assert record.get('contact_id', record.get('contact')) == ann.pk


def test_a_form_that_sends_the_empty_contact_with_the_customer_is_filled_too(shipped_access, chart_of_accounts):  # noqa: F811
    client = login('sales')[1]
    buyer, ann = _customer('ZZ Has Primary', 'Ann')
    pk = _new(client, 'order')
    _choose(client, 'order', pk, customer_id=buyer.pk, contact_id=None)
    assert Order.objects.get(pk=pk).contact_id == ann.pk


def test_a_contact_a_person_chose_is_never_overwritten(shipped_access, chart_of_accounts):  # noqa: F811
    """Chosen before the customer, with it, or kept through a change of customer: it stays, and a change of customer
    says so when that person is not one of the new customer's."""
    client = login('sales')[1]
    first, ann = _customer('ZZ First', 'Ann')
    second, bob = _customer('ZZ Second', 'Bob')
    chosen = Contact.objects.create(email='cy@zzfirst.test', name_first='Cy', name_last='Other', attention='Cy Other',
                                    customer_id=first.pk, security_level=1)

    with_it = _new(client, 'order')                                    # the contact in the same save as the customer
    said = _choose(client, 'order', with_it, customer_id=first.pk, contact_id=chosen.pk)
    assert Order.objects.get(pk=with_it).contact_id == chosen.pk and not [m for m in said if 'Contact set to' in m]

    by_button = _new(client, 'order')                                  # the "contact" button, in the same save
    _choose(client, 'order', by_button, customer_id=first.pk, _party_from={'role': 'contact', 'model': 'contact', 'id': chosen.pk})
    assert Order.objects.get(pk=by_button).contact_id == chosen.pk

    said = _choose(client, 'order', with_it, customer_id=second.pk)    # the customer changes: the contact is kept
    assert Order.objects.get(pk=with_it).contact_id == chosen.pk
    assert [m for m in said if m.startswith("The contact is still Cy Other, who is not one of ZZ Second's contacts.")
            and email_documents.WHERE_THE_CONTACT_IS_CHOSEN in m]


def test_a_customer_with_no_primary_contact_is_said_with_where_one_is_chosen(shipped_access, chart_of_accounts):  # noqa: F811
    client = login('accounting')[1]
    buyer, _none = _customer('ZZ No Primary')
    pk = _new(client, 'invoice')
    said = _choose(client, 'invoice', pk, customer_id=buyer.pk)
    assert not Invoice.objects.get(pk=pk).contact_id
    assert ('ZZ No Primary has no primary contact, so this invoice names no contact and is not emailed. '
            f'{email_documents.WHERE_THE_CONTACT_IS_CHOSEN}.') in said
    assert 'press "contacts ▾" beside bill_to' in email_documents.WHERE_THE_CONTACT_IS_CHOSEN    # m24's words, kept


def test_a_purchase_takes_no_contact_from_its_vendor(shipped_access, chart_of_accounts):  # noqa: F811
    from apps.orgs.models import Vendor
    from apps.transactions.models import Purchase
    client = login('accounting')[1]
    seller = Vendor.objects.create(company='ZZ Seller', security_level=1)
    person = Contact.objects.create(email='val@zzseller.test', name_first='Val', vendor_id=seller.pk, security_level=1)
    Vendor.objects.filter(pk=seller.pk).update(contact_id=person.pk)
    made = client.post('/wcapi/purchase/', {}, format='json').json()['data']['record']['id']
    version = Purchase.objects.values_list('version', flat=True).get(pk=made)
    assert client.put(f'/wcapi/purchase/{made}/', {'version': version, 'vendor_id': seller.pk}, format='json').status_code == 200
    assert not Purchase.objects.get(pk=made).contact_id


# ── the fill emails nobody ──

@pytest.fixture
def every_automatic_email_on(chart_of_accounts):
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': {'automatic': {m: True for m in AutomaticEmail.model_fields}}}
    company.save()


@pytest.mark.parametrize('model', MODELS)
def test_nothing_is_emailed_or_kept_to_send_merely_because_the_contact_was_filled(
        shipped_access, every_automatic_email_on, django_capture_on_commit_callbacks, model):  # noqa: F811
    """Every automatic email is on. Making the document and choosing its customer, which now names a contact, sends
    nothing and keeps nothing to send: neither is one of the events (an order made, a quote or an invoice released)."""
    person, client = login('accounting' if model == 'invoice' else 'sales')
    buyer, ann = _customer('ZZ Has Primary', 'Ann')
    with django_capture_on_commit_callbacks(execute=True):        # each request commits by itself, as it does live
        pk = _new(client, model)
    with django_capture_on_commit_callbacks(execute=True):
        _choose(client, model, pk, customer_id=buyer.pk)
    with django_capture_on_commit_callbacks(execute=True):        # and a later save of it is no event either
        _choose(client, model, pk, priority=2)
    assert MODELS[model].objects.get(pk=pk).contact_id == ann.pk
    assert mail.outbox == []
    person.refresh_from_db()
    assert not (person.metadata or {}).get('unsent_emails')


def test_the_email_goes_at_its_event_to_the_contact_the_fill_named(
        shipped_access, every_automatic_email_on, django_capture_on_commit_callbacks):  # noqa: F811
    """The invoice is released: that is the event, and the email goes to the primary contact the fill named."""
    from apps.transactions.models import InvoiceLine
    client = login('accounting')[1]
    buyer, ann = _customer('ZZ Has Primary', 'Ann')
    with django_capture_on_commit_callbacks(execute=True):
        pk = _new(client, 'invoice')
    with django_capture_on_commit_callbacks(execute=True):
        _choose(client, 'invoice', pk, customer_id=buyer.pk, terms='N30')
    InvoiceLine.objects.create(invoice_id=pk, quantity={'staged': 1, 'active': 1}, price={'unit': 10, 'amount': 10}, security_level=1)
    assert mail.outbox == []
    with django_capture_on_commit_callbacks(execute=True):
        _choose(client, 'invoice', pk, status='released')
    assert [m.to for m in mail.outbox] == [[ann.email]]


def test_an_invoice_made_from_an_order_is_filled_and_its_command_says_only_its_own(shipped_access, chart_of_accounts):  # noqa: F811
    """To Invoice names the customer itself (nobody chose it in that save): the invoice takes the order's contact, or
    the customer's primary contact when the order names none, and the command's answer is not led by a contact notice."""
    from apps.core.services.door import Actor
    from apps.core.services.verbs import run_command
    from apps.products.models import Item
    from apps.transactions.models import OrderLine
    from apps.accounts.models import Term
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    person = login('admin')[0]
    buyer, ann = _customer('ZZ Has Primary', 'Ann')
    bare, _none = _customer('ZZ No Primary')
    item = Item.objects.create(name='Service', sku='ZZ-SVC', kind='service', uom='EA', price={'base': 10}, security_level=1)
    for customer, expected in ((buyer, ann.pk), (bare, None)):
        order = Order.objects.create(customer=customer, terms='N30', status='released', finance={'sales_tax_rate': 0})
        line = OrderLine.objects.create(order=order, item={'item_id': item.pk, 'id_num': item.pk, 'description': item.name},
                                        quantity={'active': 1, 'staged': 1}, price={'unit': 10, 'precision': 2})
        made = run_command(Actor(user=person), 'to_invoice', 'order', order.pk, {'lines': [{'line_id': line.pk, 'qty': 1}]})
        assert Invoice.objects.get(pk=made['invoice_id']).contact_id == expected
        assert not [m for m in made['messages'] if isinstance(m, str) and ('primary contact' in m or 'Contact set' in m)]
