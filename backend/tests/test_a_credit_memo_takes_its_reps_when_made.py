"""Making a credit memo copies the reps (Bill, Q876: "yes").

A credit memo is an invoice with negative lines. Made from the invoice it credits (Workflow, Credit Memo:
invoice~credit_memo; Bill, Q897), it takes that invoice's reps and rates as they stand there. Entered bare, through a save or a
bundle row, it takes its customer's reps by Populate Commission. A person may change or remove them before
journalizing; a memo left with none says so when it posts."""
import uuid

import pytest

from apps.accounts.models import GlJournal
from apps.core.models import Contact
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, InvoiceLine
from apps.transactions.services.pricing.commission_compute import populate_transaction_commission
from tests.command_roles import shipped_access  # noqa: F401  (a fixture)

pytestmark = pytest.mark.django_db


def _rep(name, rate):
    return OrgBase.objects.create(company=name, org_type='rep', is_active=True,
                                  financial={'rep': {'commissions': {'rate_pct': rate, 'basis': 'revenue'}}})


@pytest.fixture
def buyer(chart_of_accounts):
    from apps.accounts.models import Term
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    return OrgBase.objects.create(company='Memo Buyer', org_type='customer', is_active=True,
                                  refs={'links': {'reps': [{'id': _rep('Ten Percent Rep', 10).pk}]}})


def _invoice(buyer, populate=True):
    invoice = Invoice.objects.create(customer_id=buyer.pk, terms='N30', status='released', finance={'sales_tax_rate': 0})
    InvoiceLine.objects.create(invoice=invoice, quantity={'active': 1}, cost={'unit': 0}, price={'unit': 100.0, 'precision': 2, 'is_fixed': True})
    if populate:
        populate_transaction_commission(Actor.system(), invoice.pk, 'invoice')
    invoice.refresh_from_db()
    return invoice


def _memo_line(quantity=-1, unit=100.0):
    return {'id': -1, 'quantity': {'active': quantity}, 'cost': {'unit': 0}, 'price': {'unit': unit, 'precision': 2, 'is_fixed': True}}


def _memo_of(actor, invoice):
    """Workflow, Credit Memo on the invoice."""
    return Invoice.objects.get(pk=run_command(actor, 'credit_memo', 'invoice', invoice.pk, {})['invoice_id'])


def _negate(actor, memo):
    """An invoice a person turns into a memo by hand: each line at the negative quantity."""
    out = save_record(actor, {'id': memo.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': -line.quantity['active']}}
                                                        for line in memo.lines.all()]}, model_key='invoice')
    memo.refresh_from_db()
    return out


def _journalize(invoice):
    Invoice.objects.filter(pk=invoice.pk).update(status='released')
    out = run_command(Actor.system(), 'journalize', 'invoice', invoice.pk, {})
    invoice.refresh_from_db()
    return out


def _owed(roles, *invoices):
    rows = GlJournal.objects.filter(source_id__in=[i.pk for i in invoices], source_model__startswith='invoice_commission')
    return -round(sum(float(r.debit or 0) - float(r.credit or 0) for r in rows if r.account == roles['commission_payable']), 2)


def _reps(memo):
    return [(rep['name'], rep['rate_pct'], rep['amount']) for rep in memo.commission.get('reps') or []]


# ── made from an invoice ──

def test_a_memo_made_from_an_invoice_takes_that_invoices_reps_and_rates(buyer, chart_of_accounts):
    """The invoice paid 10%. The customer's rep has since changed to one at 25%: the memo takes back from the rep
    the invoice names, at the invoice's rate."""
    invoice = _invoice(buyer)
    _journalize(invoice)
    buyer.refs = {'links': {'reps': [{'id': _rep('New Rep', 25).pk}]}}
    buyer.save()

    memo = _memo_of(Actor.system(), invoice)
    assert [(r['name'], r['rate_pct']) for r in memo.lines.get().commission['reps']] == [('Ten Percent Rep', 10)]
    assert memo.commission['accrued'] is False and _reps(memo) == [('Ten Percent Rep', 10, -10.0)]
    out = _journalize(memo)
    assert out['commission_accrued'] == -10.0 and _owed(chart_of_accounts, invoice, memo) == 0.0
    assert not [text for text in out.get('messages', []) if 'no commission' in text]


def test_a_rate_typed_on_the_invoice_is_the_rate_the_memo_takes_back(buyer, chart_of_accounts):
    invoice = _invoice(buyer)
    line = invoice.lines.get()
    save_record(Actor.system(), {'id': invoice.pk}, model_key='invoice', server_set={'lines': [
        {'id': line.pk, 'commission': {**line.commission, 'reps': [{**line.commission['reps'][0], 'rate_pct': 15, 'override': True}]}}]})
    invoice.refresh_from_db()
    assert invoice.commission['total'] == 15.0
    memo = _memo_of(Actor.system(), invoice)
    assert _reps(memo)[0][2] == -15.0 and memo.lines.get().commission['reps'][0]['override'] is True


def test_the_memo_of_an_invoice_with_no_reps_has_none_and_is_not_filled_from_the_customer(buyer, chart_of_accounts):
    """As they stand on the invoice: nobody was paid on it, so nothing is taken back."""
    invoice = _invoice(buyer, populate=False)
    memo = _memo_of(Actor.system(), invoice)
    assert not _reps(memo) and not memo.lines.get().commission.get('reps')


def test_someone_who_may_not_set_commission_still_gets_the_invoices_reps_on_the_memo(buyer, shipped_access):
    invoice = _invoice(buyer)
    Invoice.objects.filter(pk=invoice.pk).update(security_level=1)
    sales = Actor(user=Contact.objects.create(email='memo-sales@example.com', role='sales', security_level=5), kind='user')
    memo = _memo_of(sales, invoice)
    assert [(r['name'], r['rate_pct']) for r in memo.lines.get().commission['reps']] == [('Ten Percent Rep', 10)]


# ── entered bare ──

def test_a_memo_entered_bare_takes_its_customers_reps(buyer, chart_of_accounts):
    out = save_record(Actor.system(), {'customer_id': buyer.pk, 'terms': 'N30', 'finance': {'sales_tax_rate': 0},
                                       'lines': [_memo_line()]}, model_key='invoice')
    memo = Invoice.objects.get(pk=out.obj.pk)
    assert _reps(memo) == [('Ten Percent Rep', 10, -10.0)]
    assert memo.lines.get().commission['reps'][0]['amount'] == -10.0
    assert any('takes back commission' in m and 'Ten Percent Rep -10.00' in m for m in out.messages if isinstance(m, str))
    assert _journalize(memo)['commission_accrued'] == -10.0 and _owed(chart_of_accounts, memo) == -10.0


def test_an_invoice_that_becomes_a_memo_later_is_filled_then_and_an_ordinary_invoice_never(buyer):
    out = save_record(Actor.system(), {'customer_id': buyer.pk, 'terms': 'N30', 'finance': {'sales_tax_rate': 0},
                                       'lines': [_memo_line(quantity=1)]}, model_key='invoice')
    invoice = Invoice.objects.get(pk=out.obj.pk)
    assert not _reps(invoice), 'a sale is given reps by Populate Commission, as before'
    _negate(Actor.system(), invoice)
    assert _reps(invoice) == [('Ten Percent Rep', 10, -10.0)]


def test_reps_a_person_removes_stay_removed_and_journalize_says_none_was_taken_back(buyer, chart_of_accounts):
    out = save_record(Actor.system(), {'customer_id': buyer.pk, 'terms': 'N30', 'finance': {'sales_tax_rate': 0},
                                       'lines': [_memo_line()]}, model_key='invoice')
    memo = Invoice.objects.get(pk=out.obj.pk)
    line = memo.lines.get()
    save_record(Actor.system(), {'id': memo.pk, 'commission': {'reps': [], 'total': 0},
                                 'lines': [{'id': line.pk, '_dirty': True, 'commission': {'reps': [], 'total': 0}}]}, model_key='invoice')
    memo.refresh_from_db()
    assert not _reps(memo) and not memo.lines.get().commission.get('reps')
    # A later save of anything else does not bring them back.
    save_record(Actor.system(), {'id': memo.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': -2}}]}, model_key='invoice')
    memo.refresh_from_db()
    assert not _reps(memo) and memo.totals['total'] == -200.0
    out = _journalize(memo)
    assert _owed(chart_of_accounts, memo) == 0.0
    assert any('no commission was taken back' in text for text in out['messages'])


def test_a_memo_given_reps_as_it_is_entered_keeps_them(buyer):
    other = _rep('Typed Rep', 5)
    typed = {'reps': [{'rep_id': other.pk, 'rep_ida': other.ida, 'name': 'Typed Rep', 'rate_pct': 5, 'split_pct': 100, 'basis': 'revenue'}]}
    out = save_record(Actor.system(), {'customer_id': buyer.pk, 'terms': 'N30', 'finance': {'sales_tax_rate': 0},
                                       'lines': [{**_memo_line(), 'commission': typed}]}, model_key='invoice')
    assert _reps(Invoice.objects.get(pk=out.obj.pk)) == [('Typed Rep', 5, -5.0)]


def test_a_memo_named_its_customer_after_its_lines_is_filled_then(buyer):
    out = save_record(Actor.system(), {'terms': 'N30', 'finance': {'sales_tax_rate': 0}, 'lines': [_memo_line()]}, model_key='invoice')
    memo = Invoice.objects.get(pk=out.obj.pk)
    assert not _reps(memo)
    save_record(Actor.system(), {'id': memo.pk, 'customer_id': buyer.pk}, model_key='invoice')
    memo.refresh_from_db()
    assert _reps(memo) == [('Ten Percent Rep', 10, -10.0)]


def test_a_memo_in_a_bundle_row_takes_its_customers_reps(buyer):
    from apps.sync.services import bundle_import
    row = {'model_name': 'invoice', 'uuid': str(uuid.uuid4()), 'terms': 'N30', 'finance': {'sales_tax_rate': 0},
           '_points_to': {'customer': str(buyer.uuid)},
           'lines': [{'quantity': {'active': -1}, 'cost': {'unit': 0}, 'price': {'unit': 100.0, 'precision': 2, 'is_fixed': True}, '_dirty': True}]}
    made = bundle_import._save_row(Actor.system(source='bundle'), row)
    assert _reps(Invoice.objects.get(pk=made.obj.pk)) == [('Ten Percent Rep', 10, -10.0)]


def test_a_clone_of_an_invoice_is_a_new_sale_and_its_commission_is_a_new_invoices(buyer, chart_of_accounts):
    """Bill, Q897: a clone is not the way to a memo. It takes nothing of the source's commission; Populate Commission
    gives it its customer's reps of today, as any new invoice."""
    invoice = _invoice(buyer)
    copy = Invoice.objects.get(pk=run_command(Actor.system(), 'clone', 'invoice', invoice.pk, {})['clone_id'])
    assert not _reps(copy) and not copy.lines.get().commission.get('reps')
    assert 'credits' not in (copy.refs or {}) and 'invoice_line_id' not in (copy.lines.get().refs.get('cloned_from') or {})
