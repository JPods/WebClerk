"""Applied cash is taken back off a document from the cash or the invoice, by accounting or an admin, with a reason
(Bill, 2026-12-28, Q787), through the door with the normal Pending records (Q810d)."""
import importlib
from decimal import Decimal

import pytest
from django.apps import apps as django_apps

from apps.core.models.pending import Pending
from apps.core.services import access, definition
from apps.transactions.models import Cash, Invoice
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
from tests.test_cash_commands import invoice  # noqa: F401
from tests.utils import sign_in

pytestmark = pytest.mark.django_db
J = 'application/json'


@pytest.fixture(autouse=True)
def roles(db):
    """What the employee roles may do, as a company's data has it (core 0080; the shipped bundles)."""
    importlib.import_module('apps.core.migrations.0080_employee_roles_do_their_job').forward(django_apps, None)
    definition.clear()
    yield
    definition.clear()


@pytest.fixture
def paid(invoice):  # noqa: F811
    """(cash, invoice, its application): 60.00 of a check on a 100.00 invoice."""
    Invoice.objects.filter(pk=invoice.pk).update(security_level=access.NEW_RECORD_LEVEL)
    cash = Cash.objects.create(customer_id=invoice.customer_id, amount=Decimal('60.00'), available=Decimal('60.00'),
                               method='check', status='complete', purpose='payment', security_level=access.NEW_RECORD_LEVEL)
    apply_cash_to_invoice(cash.pk, invoice.pk, Decimal('60.00'))
    return cash, invoice, Pending.objects.get(changes__cash_id=cash.pk)


def _login(client, django_user_model, role):
    return sign_in(client, django_user_model.objects.create_user(
        email=f'zz-{role}@wc.test', password='x', username='', role=role))


@pytest.mark.parametrize('role', ['accounting', 'admin'])
@pytest.mark.parametrize('model', ['cash', 'invoice'])
def test_the_money_comes_back_and_the_reason_stays(client, django_user_model, paid, role, model):
    cash, inv, application = paid
    _login(client, django_user_model, role)
    door = f'/wcapi/{model}/{(cash if model == "cash" else inv).pk}'
    listed = client.post(f'{door}/applied/', {}, content_type=J)
    assert listed.status_code == 200, listed.content
    row, = listed.json()['data']['result']['applications']
    assert (row['application'], row['cash_id'], row['invoice_id'], row['amount']) == (application.pk, cash.pk, inv.pk, 60.0)

    answer = client.post(f'{door}/unapply/', {'application': application.pk, 'reason': 'zz wrong invoice'}, content_type=J)
    assert answer.status_code == 200, answer.content
    assert answer.json()['data']['result']['unapplied'] == 60.0
    cash.refresh_from_db()
    inv.refresh_from_db()
    assert cash.available == Decimal('60.00') and inv.totals['balance'] == 100.0
    reversal = Pending.objects.get(changes__reverses__isnull=False, changes__cash_id=cash.pk)
    assert Decimal(str(reversal.changes['amount'])) == Decimal('-60.00') and Pending.objects.filter(pk=application.pk).exists()
    for record in (cash, inv):
        assert any('zz wrong invoice' in note['mgs'] for note in record.comments['process'])
    assert client.post(f'{door}/applied/', {}, content_type=J).json()['data']['result']['applications'] == []
    again = client.post(f'{door}/unapply/', {'application': application.pk, 'reason': 'again'}, content_type=J)
    assert again.status_code == 404 and Cash.objects.get(pk=cash.pk).available == Decimal('60.00')


@pytest.mark.parametrize('body, status, code', [
    ({}, 400, 'reason_required'), ({'reason': '   '}, 400, 'reason_required'), ({'reason': 'x', 'application': 0}, 400, 'application_not_here')])
def test_without_a_reason_or_an_application_nothing_moves(client, django_user_model, paid, body, status, code):
    cash, _, application = paid
    _login(client, django_user_model, 'accounting')
    answer = client.post(f'/wcapi/cash/{cash.pk}/unapply/', {'application': application.pk, **body}, content_type=J)
    assert (answer.status_code, answer.json()['error']['code']) == (status, code)
    assert Cash.objects.get(pk=cash.pk).available == Decimal('0.00')


def test_an_application_of_another_cash_is_not_taken_from_here(client, django_user_model, paid):
    cash, inv, application = paid
    other = Cash.objects.create(customer_id=inv.customer_id, amount=Decimal('5.00'), available=Decimal('5.00'), method='check',
                                security_level=access.NEW_RECORD_LEVEL)
    _login(client, django_user_model, 'accounting')
    answer = client.post(f'/wcapi/cash/{other.pk}/unapply/', {'application': application.pk, 'reason': 'x'}, content_type=J)
    assert answer.json()['error']['code'] == 'application_not_here'
    assert Cash.objects.get(pk=cash.pk).available == Decimal('0.00')


@pytest.mark.parametrize('role', ['sales', 'rep', 'customer'])
def test_no_other_role_unapplies(client, django_user_model, paid, role):
    cash, _, application = paid
    _login(client, django_user_model, role)
    for command in ('applied', 'unapply'):
        answer = client.post(f'/wcapi/cash/{cash.pk}/{command}/', {'application': application.pk, 'reason': 'x'}, content_type=J)
        assert answer.status_code in (403, 404), answer.content
    assert Cash.objects.get(pk=cash.pk).available == Decimal('0.00')


def test_a_document_locked_by_hand_refuses_it_from_both_doors(client, django_user_model, paid):
    """Audit M5: the invoice refused and the cash let the same application go."""
    cash, inv, application = paid
    _login(client, django_user_model, 'admin')
    locked = client.post(f'/wcapi/invoice/{inv.pk}/lock/', {'reason': 'zz'}, content_type=J)
    assert locked.status_code == 200, locked.content
    body = {'application': application.pk, 'reason': 'zz'}
    said = set()
    for path, sent in ((f'invoice/{inv.pk}/applied', {}), (f'invoice/{inv.pk}/unapply', body), (f'cash/{cash.pk}/unapply', body)):
        answer = client.post(f'/wcapi/{path}/', sent, content_type=J)
        assert answer.status_code == 409 and 'document_locked' in answer.content.decode(), (path, answer.content)
        said.add(answer.json()['message'])
    assert len(said) == 1 and 'what is paid stays on it' in said.pop()
    assert client.post(f'/wcapi/invoice/{inv.pk}/unlock/', {'reason': 'zz'}, content_type=J).status_code == 200
    assert client.post(f'/wcapi/cash/{cash.pk}/unapply/', body, content_type=J).status_code == 200
