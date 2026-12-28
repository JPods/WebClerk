"""Cash received credits the receivables account its customer's invoices debit, whether or not it names an
invoice yet (L2c-011), and its preview says the same accounts as its journal entry. An account that
cannot be read stops the posting (L2c-008)."""
import pytest

from apps.accounts.models import GlAccount, GlJournal
from apps.accounts.services import journalize as posting
from apps.orgs.models import OrgBase
from apps.transactions.models import Cash, Invoice

pytestmark = pytest.mark.django_db


@pytest.fixture
def customer(chart_of_accounts):
    for ida, category in (('1150-dealer_receivables', 'receivables'), ('1050-dealer_bank', 'cash')):
        GlAccount.objects.create(ida=ida, name=ida, type='asset', category=category)
    return OrgBase.objects.create(org_type='customer', company='Dealer',
                                  gl_accounts={'ar': '1150-dealer_receivables', 'cash': '1050-dealer_bank'})


def _sides(cash):
    rows = GlJournal.objects.filter(source_model='cash', source_id=cash.pk)
    return {'debit': rows.get(debit__gt=0).account, 'credit': rows.get(credit__gt=0).account}


OWN = {'debit': '1050-dealer_bank', 'credit': '1150-dealer_receivables'}


@pytest.mark.parametrize('on_invoice', [False, True])
def test_the_customers_own_accounts_are_used_with_and_without_an_invoice(customer, on_invoice):
    invoice = Invoice.objects.create(customer_id=customer.pk, totals={'total': 80}) if on_invoice else None
    cash = Cash.objects.create(customer_id=customer.pk, invoice=invoice, amount=80, method='check')
    cash.refresh_from_db()
    assert {p['side']: p['account'] for p in cash.metadata['gl_accounts']['postings']} == OWN
    assert posting.journalize_cash(cash.pk).get('created') == 2
    assert _sides(cash) == OWN


def test_an_unapplied_write_off_settles_the_customers_own_account(customer, chart_of_accounts):
    cash = Cash.objects.create(customer_id=customer.pk, amount=5, method='write-off')
    posting.journalize_cash(cash.pk)
    assert _sides(cash) == {'debit': chart_of_accounts['bad_debt_writeoff'], 'credit': '1150-dealer_receivables'}


def test_cash_of_no_customer_uses_the_companys_accounts(chart_of_accounts):
    cash = Cash.objects.create(amount=7, type='cash-in', method='check')
    posting.journalize_cash(cash.pk)
    assert _sides(cash) == {'debit': chart_of_accounts['undeposited_funds'],
                            'credit': chart_of_accounts['accounts_receivable']}


def test_an_account_that_cannot_be_read_stops_the_posting(customer, monkeypatch):
    cash = Cash.objects.create(customer_id=customer.pk, amount=9, method='check')
    real = posting.dj_apps.get_model

    def unreadable(app, model):
        if model == 'OrgBase':
            raise RuntimeError('the customer cannot be read')
        return real(app, model)
    monkeypatch.setattr(posting.dj_apps, 'get_model', unreadable)
    with pytest.raises(RuntimeError, match='cannot be read'):
        posting.journalize_cash(cash.pk)
    assert not GlJournal.objects.filter(source_model='cash', source_id=cash.pk).exists()
