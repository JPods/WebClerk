"""Bill, 2026-12-31: "we can use .metadata, .config, .refs, and .prefs to manage data points we think should eventually
become canonical field. We will just keep a log. We have to update the pydantic definitions."

Two data points were kept in refs with no definition: a touch's contact in refs.links.contact (Q903) and what a credit
memo, and each of its lines, credits in refs.credits (Q884). Each is now in its model's pydantic schema, so it is
described and a value of the wrong shape is refused (the credits are also leaves an access list may name; a touch's
links stay the one leaf they were, TouchRefs.links says why). What was stored and valid
before is valid still: a touch with no such element, other keys under its links, a link kept as {id} or as a bare id,
an invoice and a line with no refs.credits.
"""
import pytest
from rest_framework.test import APIClient

from apps.communications.models import Touch
from apps.communications.models.touch_pydantic import TouchRefs, TouchRefsLinks
from apps.core.models import Contact
from apps.core.models.contact_pydantic import ContactLink
from apps.core.services.field_leaves import model_leaves
from apps.core.services.save_envelope import validate_envelope
from apps.transactions.models.invoice_line_pydantic import CreditedLine, InvoiceLineRefs
from apps.transactions.models.invoice_pydantic import CreditedInvoice, InvoiceRefs
from common.denorm_registry import get_denorm_fields, link_entry
from common.schemas.defaults import schema_class
from tests.command_roles import shipped_access  # noqa: F401  (a fixture)

pytestmark = pytest.mark.django_db


@pytest.fixture
def staff():
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='zz-declared-admin@example.com', role='admin', security_level=1))
    return client


def _ada():
    return Contact.objects.create(ida='ZZ-DECL', name_first='Ada', name_last='Lovelace', attention='Ada Lovelace', security_level=1)


def _touch(client, **values):
    made = client.post('/wcapi/touch/', {}, format='json')
    assert made.status_code in (200, 201), made.content
    touch = Touch.objects.get(pk=(made.json().get('data') or made.json())['id'])
    return touch, client.put(f'/wcapi/touch/{touch.pk}/', {'version': touch.version, **values}, format='json')


# --- the definitions are the ones the save reads ---------------------------------------------------------------------

def test_the_saves_schemas_say_them():
    assert schema_class('touch', 'refs') is TouchRefs
    assert TouchRefs.model_validate({'links': {'contact': [{'id': 7, 'ida': 'A'}]}}).links == {'contact': [{'id': 7, 'ida': 'A'}]}
    assert TouchRefsLinks.model_fields['contact'].annotation == list[ContactLink]
    assert schema_class('invoice_line', 'refs') is InvoiceLineRefs and schema_class('invoice', 'refs') is InvoiceRefs
    assert 'credits' in InvoiceLineRefs.model_fields and 'credits' in InvoiceRefs.model_fields


def test_the_link_element_has_the_facts_the_one_writer_of_a_link_writes():
    """One source of truth: Contact.DENORM_FIELDS says what link_entry writes; the definition describes those."""
    assert set(ContactLink.model_fields) == {f.strip() for f in get_denorm_fields('contact')} | {'id'}
    ada = _ada()
    written = link_entry(ada, 'contact')
    assert set(written) == set(ContactLink.model_fields)
    assert ContactLink.model_validate(written).model_dump() == written


def test_they_are_leaves_an_access_list_may_name():
    # A touch's links stay the one leaf every role's list names (TouchRefs.links says why): what is in them is
    # described and judged by TouchRefsLinks, and is not yet leaves of its own.
    assert 'refs.links' in set(model_leaves('touch')['leaves'])
    line = model_leaves('invoice_line')['leaves']
    assert {'refs.credits.invoice_id', 'refs.credits.invoice_line_id'} <= set(line)
    invoice = model_leaves('invoice')['leaves']
    assert {'refs.credits.model', 'refs.credits.id', 'refs.credits.ida',
            'lines.refs.credits.invoice_id', 'lines.refs.credits.invoice_line_id'} <= set(invoice)


# --- what the code writes passes, through the door -------------------------------------------------------------------

def test_a_touch_saved_with_its_contact_stores_the_element_the_definition_describes(staff):
    ada = _ada()
    touch, answer = _touch(staff, channel='call', subject='Hello', contact_id=ada.pk)
    assert answer.status_code == 200, answer.content
    touch.refresh_from_db()
    assert touch.refs['links']['contact'] == [link_entry(ada, 'contact')]
    assert validate_envelope(touch, 'touch', {'refs'}) == []
    assert TouchRefsLinks.model_validate(touch.refs['links']).contact[0].ida == 'ZZ-DECL'


def test_a_credit_memo_and_its_lines_store_what_the_definitions_describe(shipped_access, chart_of_accounts):  # noqa: F811
    from apps.products.models import Warehouse
    from apps.transactions.models import Invoice
    from tests.command_roles import result, run
    from tests.test_clone_as_if_entered import _client
    from tests.test_the_credit_memo_of_an_invoice import _invoice
    Warehouse.objects.get_or_create(code='MAIN', defaults={'name': 'Main', 'is_active': True})
    invoice, _item = _invoice()
    _person, client = _client('sales')
    memo = Invoice.objects.get(pk=result(run(client, 'invoice', invoice.pk, 'credit_memo'))['invoice_id'])
    named = InvoiceRefs.model_validate(memo.refs).credits
    assert (named.model, named.id, named.ida) == ('invoice', invoice.pk, invoice.ida or '')
    assert validate_envelope(memo, 'invoice', {'refs'}) == []
    sold = {line.pk for line in invoice.lines.all()}
    for line in memo.lines.all():
        credited = InvoiceLineRefs.model_validate(line.refs).credits
        assert credited.invoice_id == invoice.pk and credited.invoice_line_id in sold
        assert credited.model_dump() == line.refs['credits']
        assert validate_envelope(line, 'invoice_line', {'refs'}) == []


# --- what was stored and valid before is valid still ------------------------------------------------------------------

OLD_TOUCH_REFS = [
    {},
    {'links': {}},
    {'links': {}, 'source': None, 'demo_source': '', 'tags': [], 'keywords': []},       # the default before
    {'links': {'contact': []}},
    {'links': {'contact': [{'id': 7}]}},                                                # the other side of a two-sided link
    {'links': {'contact': [7, '8']}},                                                   # a link kept as its id alone
    {'links': {'contact': [{'id': 7, 'purpose': 'cc', 'ida': None, 'company': None}]}}, # the link's own key; facts not set
    {'links': {'customer': [{'id': 3, 'company': 'Acme'}], 'order': [{'id': 9}], 'children': [1, 2]}},
    {'links': {'contact': [{'id': 7}], 'project': [{'id': 2, 'name': 'Line 4'}]}, 'tags': ['a'], 'demo_source': 'demo'},
]


@pytest.mark.parametrize('refs', OLD_TOUCH_REFS)
def test_a_touchs_refs_as_stored_before_are_valid(refs):
    TouchRefs.model_validate(refs)


def test_a_touch_with_no_contact_and_other_links_saves_and_keeps_them(staff):
    refs = {'links': {'order': [{'id': 9}], 'children': [1, 2]}, 'tags': ['kept']}
    touch, answer = _touch(staff, channel='call', subject='No contact', refs=refs)
    assert answer.status_code == 200, answer.content
    touch.refresh_from_db()
    assert touch.refs['links']['children'] == [1, 2] and touch.refs['tags'] == ['kept']
    assert 'contact' not in touch.refs['links'] or touch.refs['links']['contact'] == []


def test_a_touch_stored_before_the_element_was_kept_saves_again(staff):
    ada = _ada()
    touch = Touch.objects.create(channel='call', subject='Old', contact_id=ada.pk, refs={'links': {}})
    Touch.objects.filter(pk=touch.pk).update(refs={'links': {}})        # as it was stored: no element
    touch.refresh_from_db()
    answer = staff.put(f'/wcapi/touch/{touch.pk}/', {'version': touch.version, 'subject': 'Old, read again'}, format='json')
    assert answer.status_code == 200, answer.content


@pytest.mark.parametrize('refs', [
    {}, {'links': {}}, {'links': {}, 'source': None, 'demo_source': '', 'tags': [], 'keywords': [], 'contacts': []},
    {'source': {'type': 'order', 'id': 4, 'order_line_id': 12}},
    {'credits': None},
    {'credits': {'invoice_id': 5, 'invoice_line_id': 6}},
])
def test_an_invoice_lines_refs_as_stored_before_are_valid(refs):
    InvoiceLineRefs.model_validate(refs)


@pytest.mark.parametrize('refs', [
    {}, {'links': {'customer': {'id': 3}}}, {'links': {}, 'source': None, 'demo_source': '', 'tags': [], 'keywords': []},
    {'credits': {'model': 'invoice', 'id': 5, 'ida': 'INV-5'}}, {'credits': {'model': 'invoice', 'id': 5, 'ida': ''}},
])
def test_an_invoices_refs_as_stored_before_are_valid(refs):
    InvoiceRefs.model_validate(refs)


def test_an_invoice_and_its_line_with_no_credits_save(shipped_access, chart_of_accounts):  # noqa: F811
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from tests.test_the_credit_memo_of_an_invoice import _invoice
    invoice, _item = _invoice()
    line = invoice.lines.first()
    assert 'credits' not in (line.refs or {}) and 'credits' not in (invoice.refs or {})
    save_record(Actor.system(), {'id': invoice.pk, 'refs': {**(invoice.refs or {}), 'tags': ['kept']},
                                 'lines': [{'id': line.pk, '_dirty': True, 'refs': {**(line.refs or {}), 'tags': ['kept']}}]},
                model_key='invoice')
    line.refresh_from_db()
    assert line.refs['tags'] == ['kept'] and not (line.refs or {}).get('credits')


# --- and a value of the wrong shape is now told so --------------------------------------------------------------------

def test_what_is_not_a_link_or_not_a_credit_is_refused():
    from pydantic import ValidationError
    for wrong in ({'links': {'contact': 'Ada'}}, {'links': {'contact': [{'id': 'not a number'}]}},
                  {'links': {'contact': [['nested']]}}):
        with pytest.raises(ValidationError):
            TouchRefs.model_validate(wrong)
    with pytest.raises(ValidationError):
        InvoiceLineRefs.model_validate({'credits': {'invoice_line_id': 'the first one'}})
    with pytest.raises(ValidationError):
        InvoiceRefs.model_validate({'credits': 'INV-5'})
    assert CreditedLine().model_dump() == {'invoice_id': None, 'invoice_line_id': None}
    assert CreditedInvoice().model_dump() == {'model': '', 'id': None, 'ida': ''}
