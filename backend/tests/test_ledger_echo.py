"""A ledger row is an echo of its primary record (Bill): its date is the primary's, it is replaced
whole or left as it was, and it goes when the primary goes (2026-12-19).

Found when update_keywords re-saved every Cash: the one with no dt_cash took the time of the save
as its ledger date, again at every save.
"""
from datetime import datetime, timezone
from decimal import Decimal
from unittest import mock

import pytest

from apps.accounts.models import Ledger
from apps.accounts.services import ledger_balance, terms_ledger
from apps.core.services.door import Actor
from apps.orgs.models import Customer, Vendor
from apps.transactions.models import Cash, Invoice, InvoiceLine, Receipt, ReceiptLine

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('demo_data')]

CREATED = datetime(2026, 8, 21, 21, 48, 55, tzinfo=timezone.utc)


def _cash(**fields):
    customer = Customer.objects.create(company='Echo Co')
    return Cash.objects.create(customer_id=customer.pk, amount=Decimal('25.00'), method='check', **fields)


def _undated():
    cash = _cash()
    Cash.objects.filter(pk=cash.pk).update(dt_cash=None, dt_created=int(CREATED.timestamp() * 1000))
    return Cash.objects.get(pk=cash.pk)


def _rows(record):
    return list(Ledger.objects.filter(model_name=record._meta.model_name, parent_id=record.pk)
                .order_by('pk').values_list('value_original', 'value_available', 'dt_recorded', 'dt_due'))


def _payable():
    vendor = Vendor.objects.create(company='Echo Vendor')
    receipt = Receipt.objects.create(vendor_id=vendor.pk, terms='N30')
    ReceiptLine.objects.create(receipt=receipt, item={'description': 'Freight'}, quantity={'active': 2},
                               cost={'unit': 12.5})
    receipt.refresh_from_db()
    assert len(_rows(receipt)) == 1
    return receipt


def test_a_cash_with_no_date_is_recorded_when_it_was_made_however_often_it_is_saved():
    cash = _undated()
    for fields in ({}, {'update_fields': ['refs', 'metadata']}, {}):
        Cash.objects.get(pk=cash.pk).save(**fields)
        assert [r[2] for r in _rows(cash)] == [CREATED]


def test_a_cash_with_a_date_keeps_it():
    moved = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)
    cash = _cash(dt_cash=moved)
    Cash.objects.get(pk=cash.pk).save()
    assert [r[2] for r in _rows(cash)] == [moved]


def test_rebuilding_an_orgs_ledgers_uses_the_same_date():
    cash = _undated()
    invoice = Invoice.objects.create(customer_id=cash.customer_id)
    Cash.objects.filter(pk=cash.pk).update(invoice=invoice)
    ledger_balance.rebuild_org_ledgers(Customer.objects.get(pk=cash.customer_id))
    assert [r[2] for r in _rows(cash)] == [CREATED]


def test_a_late_payment_with_no_date_is_judged_by_when_it_was_made():
    """dt_created is epoch ms: read as a datetime it raised, and the erosion was never found."""
    from apps.accounts.services.value_erosion import detect_late_payment
    cash = _undated()
    invoice = Invoice.objects.create(customer_id=cash.customer_id, terms='N30')
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'}, quantity={'active': 1},
                               price={'unit': 100.0})
    Ledger.objects.filter(model_name='invoice', parent_id=invoice.pk).update(
        dt_due=datetime(2026, 7, 1, tzinfo=timezone.utc))
    Cash.objects.filter(pk=cash.pk).update(invoice=invoice)
    erosion = detect_late_payment(Cash.objects.get(pk=cash.pk))
    assert erosion is not None


def test_a_cash_ledger_that_cannot_be_rebuilt_is_left_as_it_was():
    cash = _cash()
    before = _rows(cash)
    assert before
    with mock.patch.object(terms_ledger, 'record_cash', side_effect=RuntimeError('no')):
        with pytest.raises(RuntimeError):
            ledger_balance.on_cash_save(cash)
        assert _rows(cash) == before
        with pytest.raises(RuntimeError):                # the cash's own save fails with its ledger
            Cash.objects.get(pk=cash.pk).save()
    assert _rows(cash) == before


def test_a_payables_ledger_that_cannot_be_rebuilt_is_left_as_it_was():
    receipt = _payable()
    before = _rows(receipt)
    with mock.patch.object(terms_ledger, 'resolve_term', side_effect=RuntimeError('no')):
        with pytest.raises(RuntimeError):
            ledger_balance.on_receipt_save(receipt)
    assert _rows(receipt) == before


@pytest.mark.parametrize('how', ['record', 'queryset', 'door'])
def test_a_deleted_cash_takes_its_ledger_with_it(how):
    cash = _cash()
    assert _rows(cash)
    if how == 'record':
        cash.delete()
    elif how == 'queryset':
        Cash.objects.filter(pk=cash.pk).delete()
    else:
        from apps.core.services.delete import delete_record
        delete_record(Actor.system(), 'cash', cash.pk)
    assert not Cash.objects.filter(pk=cash.pk).exists()
    assert not _rows(cash)


def test_removing_the_demo_data_takes_its_cash_ledgers():
    """Raw SQL fires no receiver; a demo cash with no demo org or invoice left its row behind."""
    from django.core.management import call_command
    mine, demo = _cash(), _cash()
    Cash.objects.filter(pk=demo.pk).update(refs={**demo.refs, 'demo_source': 'demo-baseline'})
    call_command('remove_demo_data')
    assert not Cash.objects.filter(pk=demo.pk).exists() and not _rows(demo)
    assert Cash.objects.filter(pk=mine.pk).exists() and _rows(mine)
