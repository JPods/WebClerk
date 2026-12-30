"""When a document ends unjournalized (void, canceled, deleted) its erosion records are removed, so a document worth
nothing counts in no report (Bill, Q875: "removed"). Set back, the records are worked out again from its figures. The
cash, period and commission reports leave an ended document out, and the balance check lists one that still has its
erosion records."""
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from apps.accounts.models import Erosion
from apps.accounts.services import collections_dashboard
from apps.accounts.services.cash_conversion import get_cash_conversion
from apps.accounts.services.period_close import period_summary
from apps.accounts.services.value_erosion import get_org_erosion_summary
from apps.core.services.balance_checker import check_ended_documents
from apps.core.services.delete import delete_record
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.orgs.models import OrgBase
from apps.transactions.models import Cash, Invoice, Order, Purchase
from apps.transactions.services.pricing.commission_compute import get_commission_report

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
SYS = Actor.system()
ENDS = ('void', 'canceled')


@pytest.fixture
def org(db):
    from apps.accounts.models import Term
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    return OrgBase.objects.create(company='Erosion Buyer', org_type='customer', is_active=True)


def _document(name, org, cost, parent=None, discount=0):
    """10 units at 100.00 that cost ``cost`` each, made from ``parent`` line for line."""
    from django.apps import apps
    behind = list(parent.lines.order_by('pk')) if parent else []
    document = apps.get_model('transactions', name).objects.create(
        status='released', customer=org, terms='N30', finance={'sales_tax_rate': 0}, parent_id=parent and parent.pk,
        parent_model=parent._meta.model_name if parent else '')
    document.lines.create(quantity={'active': 10}, price={'unit': 100, 'precision': 2, 'is_fixed': True, **({'discount': discount} if discount else {})},
                          cost={'unit': cost}, parent_line_id=behind[0].pk if behind else None)
    document.refresh_from_db()
    return document


def _status(document, status):
    save_record(SYS, {'id': document.pk, 'status': status}, model_key=document._meta.model_name)
    document.refresh_from_db()


def _touch(document):
    """A save through the door, which works out what the document lost."""
    save_record(SYS, {'id': document.pk, 'attention': f'zz {time.time()}'}, model_key=document._meta.model_name)
    document.refresh_from_db()


def _lost(document):
    return sorted((e.category, e.parent_model or '', e.amount) for e in
                  Erosion.objects.filter(source_model=document._meta.model_name, source_id=document.pk))


@pytest.fixture
def eroded(org):
    """An order at 35 margin a unit and its invoice at 31: the invoice lost 40.00 against its order."""
    order = _document('Order', org, 65)
    invoice = _document('Invoice', org, 69, parent=order)
    _touch(invoice)
    assert _lost(invoice) == [('margin', 'order', Decimal('40.00'))]
    return order, invoice


# ── removed when it ends ──

@pytest.mark.parametrize('status', ENDS)
def test_an_invoice_that_ends_loses_its_erosion_records_and_set_back_has_them_again(eroded, org, status):
    _, invoice = eroded
    assert get_org_erosion_summary(org.pk)['total'] == Decimal('40.00')
    _status(invoice, status)
    assert invoice.totals['total'] == 0 and _lost(invoice) == []
    assert get_org_erosion_summary(org.pk) == {'total': Decimal('0'), 'count': 0, 'by_category': {}, 'period_days': 90}
    # Saved again while ended, nothing is worked out for it.
    _touch(invoice)
    assert _lost(invoice) == []
    # Set back, its figures stand again and so does what it lost: worked out again from them, not restored from a copy.
    _status(invoice, 'released')
    assert invoice.totals['total'] == 1000 and _lost(invoice) == [('margin', 'order', Decimal('40.00'))]


def test_an_invoice_ended_by_a_save_that_no_door_made_loses_them_too(eroded):
    """ended.give_back does it, in the unit that gives back the rest: not only the door's own after-save."""
    _, invoice = eroded
    invoice.status = 'void'
    invoice.save()
    assert _lost(invoice) == []
    invoice.refresh_from_db()
    invoice.status = 'released'
    invoice.save()
    assert _lost(invoice) == [('margin', 'order', Decimal('40.00'))]


def test_a_deleted_invoice_leaves_no_erosion_record(eroded, org):
    _, invoice = eroded
    pk = invoice.pk
    delete_record(SYS, 'invoice', pk)
    assert not Invoice.objects.filter(pk=pk).exists()
    assert not Erosion.objects.filter(source_model='invoice', source_id=pk).exists()
    assert get_org_erosion_summary(org.pk)['count'] == 0


def test_a_canceled_order_loses_its_discount_record_and_set_back_has_it_again(org):
    """An order's totals stay when it ends (its lines are completed, not emptied), so its discount record went on
    counting and each later save wrote it again."""
    order = _document('Order', org, 60)
    Order.objects.filter(pk=order.pk).update(totals={**order.totals, 'discount': 50})
    from apps.accounts.services.value_erosion import detect_discount_erosion
    order.refresh_from_db()
    detect_discount_erosion(order)
    assert _lost(order) == [('discount', '', Decimal('50.00'))]
    order.status = 'canceled'
    order.save()
    assert _lost(order) == []
    order.refresh_from_db()
    detect_discount_erosion(order)                  # what the door's after-save asks on every save of it
    assert _lost(order) == []
    pk = order.pk
    Erosion.objects.create(category='discount', amount=Decimal('50'), org_id=org.pk, source_model='order', source_id=pk,
                           dt_event=datetime.now(timezone.utc), is_auto=True)
    order.delete()
    assert not Erosion.objects.filter(source_model='order', source_id=pk).exists()


def test_a_canceled_payment_loses_its_carrying_cost_and_exchange_loss(org):
    cash = Cash.objects.create(customer_id=org.pk, amount=Decimal('100'), method='check', type='cash-in', status='complete', purpose='payment')
    for category in ('late-payment', 'fx-loss'):
        Erosion.objects.create(category=category, amount=Decimal('3'), org_id=org.pk, source_model='cash', source_id=cash.pk,
                               dt_event=datetime.now(timezone.utc), is_auto=True)
    _status(cash, 'canceled')
    assert _lost(cash) == []
    cash.save()                                      # the save that works a late payment out leaves an ended one alone
    assert _lost(cash) == []


def test_what_a_person_recorded_against_it_stays(eroded, org):
    """Only what WebClerk worked out from the document's figures goes. A record somebody wrote says a thing that happened."""
    _, invoice = eroded
    Erosion.objects.create(category='rework', amount=Decimal('12'), org_id=org.pk, source_model='invoice', source_id=invoice.pk,
                           dt_event=datetime.now(timezone.utc), is_auto=False)
    _status(invoice, 'void')
    assert _lost(invoice) == [('rework', '', Decimal('12.00'))]


def test_an_invoice_whose_loss_is_gone_has_no_record_of_it(eroded):
    """Not ended: its cost is corrected to what the order promised, and the stale record goes (it stayed when the total was 0 or less)."""
    _, invoice = eroded
    line = invoice.lines.get()
    save_record(SYS, {'id': invoice.pk, 'lines': [{'id': line.pk, '_dirty': True, 'quantity': {'active': -10}}]}, model_key='invoice')
    assert _lost(invoice) == [], 'a credit memo loses no margin against the order'


# ── the balance check lists one that still has them ──

def test_the_balance_check_lists_an_ended_document_that_still_has_erosion_records(eroded, org):
    order, invoice = eroded
    _status(invoice, 'void')
    assert check_ended_documents()[0] == []
    # As a database from before this rule holds them.
    for source in (invoice, order):
        Erosion.objects.create(category='margin', amount=Decimal('40'), org_id=org.pk, source_model=source._meta.model_name,
                               source_id=source.pk, dt_event=datetime.now(timezone.utc), is_auto=True)
    Order.objects.filter(pk=order.pk).update(status='canceled')
    found = {(f['model'], f['record_id']): f for f in check_ended_documents()[0]}
    assert set(found) == {('invoice', invoice.pk), ('order', order.pk)}
    for finding in found.values():
        assert finding['check'] == 'document.ended_but_counted' and '40.00 in erosion records' in finding['message']
        assert float(finding['have']) == 40.0
    # The way out the finding names works: set to planned and saved, then set back and saved.
    for document in (invoice, order):
        _status(document, 'planned')
        _status(document, 'void' if document is invoice else 'canceled')
    assert check_ended_documents()[0] == []


# ── the reports leave an ended document out ──

def _period():
    return {'dt_start': 0, 'dt_through': int(time.time() * 1000) + 60_000}


@pytest.mark.parametrize('status', [*ENDS, 'failed'])
def test_a_payment_that_ended_or_failed_is_in_no_cash_figure(org, status):
    """A canceled payment keeps the amount typed on it, so each sum of ``amount`` went on counting it."""
    invoice = _document('Invoice', org, 60)
    kept = Cash.objects.create(customer_id=org.pk, amount=Decimal('30'), method='check', type='cash-in', status='complete', purpose='payment',
                               dt_cash=datetime.now(timezone.utc) - timedelta(days=1))
    gone = Cash.objects.create(customer_id=org.pk, amount=Decimal('70'), method='check', type='cash-in', status='complete', purpose='payment',
                               invoice=invoice, dt_cash=datetime.now(timezone.utc))
    assert collections_dashboard._get_cash_this_week()['total'] == 100.0
    assert period_summary(_period())['total_cash_entries'] == 100.0 and period_summary(_period())['cash_count'] == 2
    if status == 'failed':
        Cash.objects.filter(pk=gone.pk).update(status='failed')
    else:
        _status(gone, status)
    week = collections_dashboard._get_cash_this_week()
    assert (week['total'], week['count']) == (30.0, 1)
    summary = period_summary(_period())
    assert (summary['total_cash_entries'], summary['cash_count']) == (30.0, 1)
    stage = next(s for s in get_cash_conversion()['stages'] if s['name'] == 'invoice_to_cash')
    assert stage['count_completed'] == 0, 'an invoice whose only payment ended was not collected'
    assert collections_dashboard._get_cash_velocity(org.pk)['cash_velocity'] is None
    assert collections_dashboard._get_last_cash(org.pk)['amount'] == 30.0, 'the last payment is the last that holds money'
    assert kept.pk


@pytest.mark.parametrize('status', ENDS)
def test_the_period_counts_no_ended_invoice_or_purchase(org, status):
    invoice, other = _document('Invoice', org, 60), _document('Invoice', org, 60)
    vendor = OrgBase.objects.create(company='zz Vendor', org_type='vendor', is_active=True)
    purchase = Purchase.objects.create(vendor_id=vendor.pk, status='released', totals={'total': 500.0})
    Purchase.objects.create(vendor_id=vendor.pk, status='released', totals={'total': 200.0})
    before = period_summary(_period())
    assert (before['invoice_count'], before['total_sales'], before['purchase_count'], before['total_purchases']) == (2, 2000.0, 2, 700.0)
    _status(invoice, status)
    Purchase.objects.filter(pk=purchase.pk).update(status=status)
    after = period_summary(_period())
    assert (after['invoice_count'], after['total_sales'], after['purchase_count'], after['total_purchases']) == (1, 1000.0, 1, 200.0)
    assert other.pk


@pytest.mark.parametrize('status', ENDS)
def test_the_commission_report_counts_no_ended_invoice(org, status):
    """Commission that sits on the invoice itself, with no rep on a line, keeps its amount when the invoice ends."""
    rep = OrgBase.objects.create(company='Header Rep', org_type='rep', is_active=True)
    own = {'reps': [{'rep_id': rep.pk, 'name': 'Header Rep', 'rate_pct': 10, 'amount': 100.0}], 'total': 100.0, 'basis': 'revenue',
           'accrued': False, 'dt_accrued': 0}
    invoice, stands = _document('Invoice', org, 60), _document('Invoice', org, 60)
    Invoice.objects.filter(pk__in=[invoice.pk, stands.pk]).update(commission=own)
    today = datetime.now().strftime('%Y-%m-%d')

    def report():
        out = get_commission_report('2000-01-01', today)
        return out['total_invoices'], out['total_commission']
    assert report() == (2, 200.0)
    _status(invoice, status)
    assert Invoice.objects.get(pk=invoice.pk).commission['total'] == 100.0, 'the figure stays on the document, as entered'
    assert report() == (1, 100.0)
