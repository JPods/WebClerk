"""L2c-007: one list of what a posted document locks (transactions/models/journal_lock.py), kept by the
guard and served to the form. L2c-003 (Q539): an edit a lock refuses is logged: who, the record, the fields."""
import secrets

import pytest

pytestmark = pytest.mark.django_db

JOURNALED = 1790000000000


def _client(django_user_model, email='locks@example.com'):
    from rest_framework.test import APIClient
    from rest_framework_simplejwt.tokens import RefreshToken
    admin = django_user_model.objects.create_superuser(email=email, password=secrets.token_urlsafe(16))
    token = RefreshToken.for_user(admin)
    token['role'] = admin.role
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {token.access_token}')
    return client, admin


def _posted_invoice():
    from apps.accounts.models import Term
    from apps.orgs.models import OrgBase
    from apps.transactions.models import Invoice, InvoiceLine
    for ida in ('N30', 'N60'):
        Term.objects.get_or_create(ida=ida, defaults={'name': ida, 'is_active': True})
    buyer = OrgBase.objects.create(company='Buyer', org_type='customer', is_active=True)
    invoice = Invoice.objects.create(customer_id=buyer.pk, finance={'sales_tax_rate': 0}, terms='N30')
    line = InvoiceLine.objects.create(invoice=invoice, quantity={'staged': 1, 'active': 1},
                                      price={'unit': 100, 'amount': 100})
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=JOURNALED)
    invoice.refresh_from_db()
    return invoice, line


def _refusals():
    from apps.core.models import Log
    return Log.objects.filter(purpose='refused-edit')


@pytest.mark.parametrize('field', ['terms', 'customer'])
def test_the_party_and_the_terms_of_a_posted_invoice_do_not_change(django_user_model, field):
    from apps.orgs.models import OrgBase
    client, admin = _client(django_user_model)
    invoice, _ = _posted_invoice()
    other = OrgBase.objects.create(company='Other', org_type='customer', is_active=True)
    was = (invoice.customer_id, invoice.terms)
    resp = client.put(f'/wcapi/invoice/{invoice.pk}/', {'version': invoice.version,
                      field: {'terms': 'N60', 'customer': other.pk}[field]}, format='json')
    assert resp.status_code == 409, resp.content
    assert resp.json()['error']['code'] == 'journalized'
    invoice.refresh_from_db()
    assert (invoice.customer_id, invoice.terms) == was

    row = _refusals().get()
    assert (row.user_id, row.model_name, row.record_id) == (admin.pk, 'invoice', invoice.pk)
    assert row.config['details']['asked'] == [field]
    assert field in row.config['details']['locked']


def test_a_save_that_changes_nothing_locked_goes_through_and_is_not_logged(django_user_model):
    client, _ = _client(django_user_model)
    invoice, _ = _posted_invoice()
    resp = client.put(f'/wcapi/invoice/{invoice.pk}/', {'version': invoice.version, 'terms': invoice.terms,
                      'attention': 'Dock 4'}, format='json')
    assert resp.status_code == 200, resp.content
    assert not _refusals().exists()


def test_a_refused_delete_is_logged_and_a_version_conflict_is_not(django_user_model):
    client, _ = _client(django_user_model)
    invoice, _ = _posted_invoice()
    assert client.put(f'/wcapi/invoice/{invoice.pk}/', {'version': invoice.version + 5, 'attention': 'x'},
                      format='json').status_code == 412
    assert not _refusals().exists()
    assert client.delete(f'/wcapi/invoice/{invoice.pk}/').status_code == 409
    assert _refusals().get().action == 'delete'


def test_the_form_is_served_the_list_the_guard_keeps(django_user_model):
    from apps.transactions.models import journal_lock
    client, _ = _client(django_user_model)
    invoice, line = _posted_invoice()
    locked = client.get(f'/wcapi/invoice/{invoice.pk}/').json()['data']['locked']
    assert locked == journal_lock.locked_on(type(invoice), journal_lock.DOCUMENT)
    assert {'totals', 'customer', 'terms'} <= set(locked)
    of_line = client.get('/wcapi/invoice_line/fields/', {'id': line.pk}).json()['data']['locked']
    assert of_line == journal_lock.locked_on(type(line), journal_lock.LINE)
    type(invoice).objects.filter(pk=invoice.pk).update(dt_journaled=0)
    assert client.get(f'/wcapi/invoice/{invoice.pk}/').json()['data']['locked'] == []


def test_an_empty_key_or_a_rounding_is_no_change():
    from types import SimpleNamespace
    from apps.transactions.models import journal_lock
    now = SimpleNamespace(price={'unit': '100.0000000001', 'discount': 0}, totals={'total': 5, 'received': 5})
    assert journal_lock.changed({'price': {'unit': 100}, 'totals': {'total': 5}}, now, ['price', 'totals']) == []
    assert journal_lock.changed({'price': {'unit': 90}, 'totals': {'total': 4}}, now, ['price', 'totals']) \
        == ['price.unit', 'totals.total']
