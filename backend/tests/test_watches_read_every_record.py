"""Alice's nightly watches leave no gap (Bill, 2026-12-20: "we should never have an artifical gap like
this … Our obligation is to account and balance it"). No check stops at a number of records or passes one
over for how it is linked; a message may name a few, the report names them all."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.accounts.models import GlJournal, Ledger
from apps.accounts.services.chart import role_account
from apps.ai_assistant.models.alice import AliceObservation
from apps.ai_assistant.services import watch_accounting as accounting, watch_inventory as inventory
from apps.orgs.models import Customer, Vendor
from apps.products.models import Item
from apps.transactions.models import Cash, Invoice, InvoiceLine
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
from tests.helpers.cash import flow

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.fixture
def customer():
    return Customer.objects.create(company='Watched Customer')


def _cash(amount, **fields):
    return Cash.objects.create(**flow(amount), method='check', status='complete', **fields)


def _invoice(customer, total=60.0, **line):
    invoice = Invoice.objects.create(customer_id=customer.pk, terms='N30', status='released')
    InvoiceLine.objects.create(invoice=invoice, quantity={'active': 1}, price={'unit': total},
                               **{'item': {'description': 'Work'}, **line})
    invoice.refresh_from_db()
    return invoice


def _reports(prefix):
    return list(AliceObservation.objects.filter(dedup_key__startswith=prefix).order_by('pk'))


# ── Cash not applied ─────────────────────────────────────────────────

def test_cash_is_reported_by_what_is_left_on_it_whatever_it_is_linked_to(customer):
    invoice = _invoice(customer)
    linked = _cash('1500.00', customer=customer, invoice=invoice)              # 1003-cash in wc_demo
    applied = _cash('60.00', customer=customer)                                # no invoice link, all used
    assert apply_cash_to_invoice(applied.pk, invoice.pk, Decimal('60'))['applied']
    paid_out = _cash('-30.00', customer=customer)
    _cash('-20.00', vendor=Vendor.objects.create(company='Fuel Stop'))          # an expense
    for made in (2, 0):                                                        # the second night adds none
        out = accounting.check_unapplied_cash_entries()
        assert (out['unapplied_found'], out['expenses'], out['observations']) == (2, 1, made)
    assert {o.dedup_key for o in _reports('unapplied_cash_')} == {
        f'unapplied_cash_{linked.pk}', f'unapplied_cash_{paid_out.pk}'}


def test_every_one_of_many_is_named_in_one_report(customer):
    Cash.objects.bulk_create([Cash(ida=f'many-{n}', customer=customer, amount=5, available=5, status='complete')
                              for n in range(230)])
    out = accounting.check_unapplied_cash_entries()
    report, = _reports('unapplied_cash_')
    assert (out['unapplied_found'], out['observations']) == (230, 1) and report.message.startswith('230 ')
    assert all(f'(many-{n})' in report.detail for n in range(230))


# ── Documents, journal, ledger ───────────────────────────────────────

def test_an_invoice_is_checked_against_its_applications_not_its_linked_cash(customer):
    paid = _invoice(customer)
    assert apply_cash_to_invoice(_cash('60.00', customer=customer).pk, paid.pk, Decimal('60'))['applied']
    assert accounting.check_invoice_balances()['mismatches'] == 0
    Invoice.objects.filter(pk=paid.pk).update(totals={**Invoice.objects.get(pk=paid.pk).totals, 'balance': 9.0})
    assert accounting.check_invoice_balances()['mismatches'] == 1
    report, = _reports('inv_balance_mismatch_')
    assert report.record_id == paid.pk


def test_journal_rows_in_no_batch_are_checked_by_document():
    GlJournal.objects.create(account=role_account('undeposited_funds'), debit=10.0, source_model='cash', source_id=77)
    GlJournal.objects.create(account=role_account('accounts_payable'), credit=10.0, source_model='cash', source_id=78)
    GlJournal.objects.create(account=role_account('undeposited_funds'), debit=5.0, source_model='cash', source_id=79)
    GlJournal.objects.create(account=role_account('accounts_payable'), credit=5.0, source_model='cash', source_id=79)
    assert accounting.check_gl_balance()['imbalanced'] == 2
    assert {o.dedup_key for o in _reports('gl_imbalance_')} == {'gl_imbalance_cash_77', 'gl_imbalance_cash_78'}


@pytest.mark.parametrize('name', ['invoice', 'cash', 'receipt'])
def test_a_ledger_row_with_no_document_is_found_for_every_kind(name):
    gone = Ledger.objects.create(model_name=name, parent_id=987654321, value_available=5)
    none = Ledger.objects.create(model_name=name, value_available=5)
    assert accounting.check_orphan_ledger_entries()['orphans_found'] == 2
    report, = _reports(f'orphan_ledger_{name}_')
    assert f'{gone.pk} (987654321)' in report.detail and f'{none.pk} (None)' in report.detail


def test_every_customer_past_due_is_named_and_a_row_with_no_due_date_is_said():
    """It failed on the first past-due row (org has no name field), and the checks after it never ran."""
    late = timezone.now() - timedelta(days=120)
    orgs = [Customer.objects.create(company=f'Late {n:02d}') for n in range(23)]
    Ledger.objects.bulk_create([Ledger(model_name='invoice', source='AR', org_id=o.pk, value_available=10,
                                       dt_due=late) for o in orgs])
    Ledger.objects.create(model_name='invoice', source='AR', org_id=orgs[0].pk, value_available=3)
    out = accounting.check_aging_anomalies()
    assert (out['past_due_90_count'], out['undated_count'], out['observations']) == (23, 1, 2)
    report, = _reports('aging_90day_')
    assert all(o.company in report.detail for o in orgs)


def test_a_check_that_fails_says_so_and_the_rest_run(monkeypatch, customer):
    def broken():
        raise RuntimeError('no such field')
    monkeypatch.setattr(accounting, 'check_gl_balance', broken)
    _cash('5.00', customer=customer)
    out = accounting.run_accounting_watchdog()
    assert out['gl_balance']['error'] == 'no such field' and out['unapplied_cash_entries']['unapplied_found'] == 1
    report, = _reports('watch_failed_accounting_gl_balance')
    assert report.priority == 2 and 'no such field' in report.detail


# ── Inventory ────────────────────────────────────────────────────────

def test_every_item_is_read_past_a_thousand_and_inactive_too():
    Item.objects.bulk_create([Item(ida=f'neg-{n}', name=f'n{n}', sku=f'neg-{n}', quantity={'on_hand': -1})
                              for n in range(1010)])
    Item.objects.filter(ida='neg-1009').update(is_active=False)
    out = inventory.check_negative_on_hand()
    report, = _reports('negative_on_hand_')
    assert out['negative_count'] == 1010 and report.message.startswith('1010 ')
    lines = report.detail.splitlines()
    assert len(lines) == 1011 and '  neg-1009 (inactive): on_hand=-1' in lines


def test_dead_stock_is_read_from_the_invoices(customer):
    old, fresh, never, new = (Item.objects.create(name=n, quantity={'on_hand': 4}) for n in ('old', 'fresh', 'never', 'new'))
    ago = int((timezone.now() - timedelta(days=120)).timestamp() * 1000)
    Item.objects.exclude(pk=new.pk).update(dt_created=ago)
    for item in (old, fresh):
        invoice = _invoice(customer, item={'item_id': item.pk}, item_fk_id=item.pk)
        if item is old:
            Invoice.objects.filter(pk=invoice.pk).update(dt_created=ago, dt_approved=ago)
    Item.objects.update(quantity={'on_hand': 4, 'allocated': 0, 'available': 4})
    out = inventory.check_dead_stock()
    report, = _reports('dead_stock_')
    assert (out['dead_new'], out['never_sold']) == (1, 1)
    assert f'{old.ida}: 4 on hand, 12' in report.detail and f'{never.ida}: 4 on hand, never sold' in report.detail
    assert fresh.ida not in report.detail and new.ida not in report.detail


def test_thresholds_mismatch_and_items_with_no_count():
    low, high, wrong, blank, labour = (Item.objects.create(name=n) for n in ('low', 'high', 'wrong', 'blank', 'labour'))
    for item, quantity in ((low, {'on_hand': 1, 'allocated': 0, 'available': 1, 'min': 5}),
                           (high, {'on_hand': 9, 'allocated': 0, 'available': 9, 'max': 5}),
                           (wrong, {'on_hand': 9, 'allocated': 2, 'available': 9}), (blank, {}), (labour, {})):
        Item.objects.filter(pk=item.pk).update(quantity=quantity)
    Item.objects.filter(pk=labour.pk).update(flags={**(labour.flags or {}), 'not_tracked': True})
    out = inventory.run_inventory_watchdog()
    assert not [r for r in out.values() if 'error' in r]
    assert (out['understock']['understock_count'], out['overstock']['overstock_count'],
            out['quantity_mismatch']['mismatch_count']) == (1, 1, 1)
    assert (out['uncounted']['uncounted'], out['uncounted']['not_tracked']) == (1, 1)
    assert {o.dedup_key for o in _reports('understock_') + _reports('overstock_')} == {
        f'understock_{low.pk}', f'overstock_{high.pk}'}
