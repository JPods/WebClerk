"""A customer or vendor with business still open cannot be deleted (Bill, 2026-10-25):
unapplied payments, uncollected invoices and open orders; purchases, receipts and payments
on the vendor side. Users clean these up first."""
from __future__ import annotations

import pytest
from django.db import transaction
from django.utils.crypto import get_random_string

from apps.core.services.delete import delete_record
from apps.core.services.door import Actor, Refused
from apps.orgs.models import Customer, Vendor
from apps.transactions.models import Cash, Invoice, Order, OrderLine, Purchase, PurchaseLine


@pytest.fixture
def actor(django_user_model):
    return Actor(user=django_user_model.objects.create_superuser(
        email='guard@example.com', password=get_random_string(20), name_first='G', name_last='U'))


def _refusal(actor, model_key, org):
    with pytest.raises(Refused) as caught:
        delete_record(actor, model_key, org.pk)
    assert caught.value.code == 'delete_refused'
    return caught.value.message


@pytest.mark.django_db
def test_a_customer_with_an_open_order_is_refused_and_told_what_to_clean_up(actor):
    c = Customer.objects.create(company='Open Orders Co')
    o = Order.objects.create(customer=c)
    OrderLine.objects.create(order=o, quantity={'active': 3, 'remaining': 3})
    message = _refusal(actor, 'customer', c)
    assert '1 open orders' in message and (o.ida or f'#{o.pk}') in message
    assert Customer.objects.filter(pk=c.pk).exists()


@pytest.mark.django_db
def test_a_cancelled_or_filled_order_does_not_hold_the_customer(actor):
    c = Customer.objects.create(company='Closed Co')
    cancelled = Order.objects.create(customer=c, status='canceled')
    OrderLine.objects.create(order=cancelled, quantity={'active': 3, 'remaining': 3})
    filled = Order.objects.create(customer=c)
    OrderLine.objects.create(order=filled, quantity={'active': 3, 'remaining': 0})
    Order.objects.filter(pk__in=[cancelled.pk, filled.pk]).delete()   # documents go first
    assert delete_record(actor, 'customer', c.pk).deleted


@pytest.mark.django_db
def test_an_uncollected_invoice_holds_the_customer(actor):
    c = Customer.objects.create(company='Owes Co')
    Invoice.objects.create(customer=c, totals={'total': 50, 'balance': 50})
    assert 'uncollected invoices' in _refusal(actor, 'customer', c)


@pytest.mark.django_db
def test_an_unapplied_payment_holds_the_customer(actor):
    c = Customer.objects.create(company='Paid Ahead Co')
    Cash.objects.create(customer=c, amount=25, available=25)
    assert 'unapplied customer payments' in _refusal(actor, 'customer', c)


@pytest.mark.django_db
def test_a_vendor_with_an_open_purchase_or_unapplied_payment_is_refused(actor):
    v = Vendor.objects.create(company='Supplier Co')
    p = Purchase.objects.create(vendor=v)
    PurchaseLine.objects.create(purchase=p, quantity={'active': 5, 'remaining': 5})
    Cash.objects.create(type='cash-out', vendor=v, amount=40, available=40)
    message = _refusal(actor, 'vendor', v)
    assert 'open purchases' in message and 'unapplied vendor payments' in message


@pytest.mark.django_db
def test_a_queryset_delete_is_stopped_too(actor):
    c = Customer.objects.create(company='Bulk Co')
    Cash.objects.create(customer=c, amount=10, available=10)
    with pytest.raises(ValueError):
        Customer.objects.filter(pk=c.pk).delete()


@pytest.mark.django_db
def test_an_org_with_nothing_open_deletes(actor):
    c = Customer.objects.create(company='Clean Co')
    assert delete_record(actor, 'customer', c.pk).deleted



# ── posted records and ledger rows (Q558, Bill 2026-12-25; finding L9-021) ──

def _paid_and_posted(customer):
    invoice = Invoice.objects.create(customer=customer, totals={'total': 50, 'balance': 0})
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=1_798_000_000_000, totals={'total': 50, 'balance': 0})
    return invoice


@pytest.mark.django_db
def test_a_customer_whose_invoices_are_all_paid_keeps_them(actor):
    from apps.accounts.models import Ledger
    c = Customer.objects.create(company='Paid Up Co')
    invoice = _paid_and_posted(c)
    Ledger.objects.all().delete()                                  # the posted invoice alone is enough
    message = _refusal(actor, 'customer', c)
    assert '1 posted invoice records' in message and 'inactive' in message
    with pytest.raises(ValueError), transaction.atomic():
        Customer.objects.filter(pk=c.pk).delete()
    invoice.refresh_from_db()
    assert invoice.customer_id == c.pk


@pytest.mark.django_db
def test_a_ledger_row_or_a_posted_payment_or_bill_holds_the_org(actor):
    from apps.accounts.models import Ledger
    owed, payer, vendor = [cls.objects.create(company=name) for cls, name in
                           ((Customer, 'Row Co'), (Customer, 'Payer Co'), (Vendor, 'Bill Co'))]
    Ledger.objects.create(org_id=owed.pk, model_name='invoice', value_original=5, value_available=0)
    cash = Cash.objects.create(customer=payer, amount=0, available=0)
    Cash.objects.filter(pk=cash.pk).update(dt_journaled=1_798_000_000_000)
    Purchase.objects.create(vendor=vendor)
    Purchase.objects.filter(vendor=vendor).update(dt_journaled=1_798_000_000_000)
    assert '1 ledger rows' in _refusal(actor, 'customer', owed)
    assert 'posted cash records' in _refusal(actor, 'customer', payer)
    assert 'posted purchase records' in _refusal(actor, 'vendor', vendor)


@pytest.mark.django_db
def test_a_merge_of_a_customer_with_a_paid_invoice_is_refused_whole(actor, tmp_path, monkeypatch):
    from apps.core.services import record_dedup
    monkeypatch.setattr(record_dedup, 'DEDUP_JOURNAL_DIR', tmp_path)
    winner, clean, loser = [Customer.objects.create(company=name) for name in ('Winner', 'Clean', 'Loser')]
    Customer.objects.filter(pk=clean.pk).update(attention='Pat')
    invoice = _paid_and_posted(loser)
    with pytest.raises(Refused) as caught:
        record_dedup.merge_records(actor, 'customer', winner.pk, [clean.pk, loser.pk])
    assert caught.value.status == 409 and 'nor merged into another' in caught.value.message
    invoice.refresh_from_db(), winner.refresh_from_db()
    assert invoice.customer_id == loser.pk and not winner.attention
    assert Customer.objects.filter(pk__in=[clean.pk, loser.pk]).count() == 2
    assert record_dedup.merge_records(actor, 'customer', winner.pk, [clean.pk])['merged'] == 1
