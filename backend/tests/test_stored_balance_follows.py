"""An org's stored balance follows its ledger, or the save that moved the ledger is refused whole.

The stored due (financial.customer|vendor.balances.due) is what the financial panel and the credit
check read. It went stale two ways: a customer with an unrelated stale field (a default ship_via no
longer on the list) could not be saved, and the failure was logged and passed over; and an invoice
moved from one customer to another refreshed only the new one.
"""
from decimal import Decimal

import pytest

from apps.accounts.models import Ledger
from apps.core.models import Pending
from apps.core.models.pending import LEDGER_SYNC_PURPOSE
from apps.core.services import select_lists
from apps.core.services.balance_checker import check_balances
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.orgs.models import Customer, OrgBase, Vendor
from apps.transactions.models import Cash, Invoice, InvoiceLine, Receipt, ReceiptLine

pytestmark = pytest.mark.django_db


def _invoice(customer=None, unit=77.0):
    invoice = Invoice.objects.create(customer_id=customer and customer.pk, terms='N30')
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'}, quantity={'active': 1},
                               price={'unit': unit})
    invoice.refresh_from_db()
    return invoice


def _receipt(vendor, unit=25.0):
    receipt = Receipt.objects.create(vendor_id=vendor.pk, terms='N30')
    ReceiptLine.objects.create(receipt=receipt, item={'description': 'Freight'}, quantity={'active': 1},
                               cost={'unit': unit})
    receipt.refresh_from_db()
    return receipt


def _cash(customer, amount='40.00'):
    return Cash.objects.create(customer_id=customer.pk, amount=Decimal(amount), method='check',
                               status='complete')


def _financial(org):
    return OrgBase.objects.get(pk=org.pk).financial


def _due(org):
    return _financial(org)[org.org_type]['balances']['due']


def _open_syncs():
    return Pending.objects.filter(purpose=LEDGER_SYNC_PURPOSE, dt_processed=0)


def _stale_ship_via(org):
    select_lists.replace_list('order', 'ship_via', [{'value': 'ups'}, {'value': 'usps'}], actor=Actor.system())
    OrgBase.objects.filter(pk=org.pk).update(
        config={**(org.config or {}), 'defaults': {'fields': {'ship_via': 'zeppelin'}, 'formatting': {}}})


def _stale_gl_account(org):
    OrgBase.objects.filter(pk=org.pk).update(gl_accounts={'accounts_receivable': '9999-gone'})


def _unreadable(org):
    """A financial record whose credit limit is no number: no balance can be worked out from it."""
    financial = _financial(org)
    financial[org.org_type]['credit']['limit'] = 'lots'
    OrgBase.objects.filter(pk=org.pk).update(financial=financial)


STALE = pytest.mark.parametrize('go_stale', [_stale_ship_via, _stale_gl_account])


# ── a stale field that has nothing to do with the balance ─────────────

@STALE
def test_an_invoice_for_an_org_with_a_stale_field_saves_and_the_due_is_right(go_stale):
    customer = Customer.objects.create(company='Stale Co')
    go_stale(customer)
    with pytest.raises(Exception, match='zeppelin|9999-gone'):          # the org itself cannot be saved
        OrgBase.objects.get(pk=customer.pk).save()
    invoice = _invoice(customer)
    assert Ledger.objects.get(model_name='invoice', invoice_id=invoice.pk).value_available == 77
    assert _due(customer) == 77.0
    assert not _open_syncs().exists()


@STALE
def test_a_cash_for_an_org_with_a_stale_field_saves_and_the_unapplied_is_right(go_stale):
    customer = Customer.objects.create(company='Stale Co')
    go_stale(customer)
    _cash(customer)
    assert _financial(customer)['customer']['deposits']['unapplied'] == 40.0


@STALE
def test_a_receipt_for_a_vendor_with_a_stale_field_saves_and_the_due_is_right(go_stale):
    vendor = Vendor.objects.create(company='Stale Vendor')
    go_stale(vendor)
    _receipt(vendor)
    assert _due(vendor) == 25.0


def test_the_refresh_moves_the_orgs_version():
    """A form opened before the refresh would otherwise save the old balance back over it."""
    customer = Customer.objects.create(company='Open Form')
    was = OrgBase.objects.get(pk=customer.pk).version
    _invoice(customer)
    assert OrgBase.objects.get(pk=customer.pk).version > was


# ── a balance that cannot be worked out refuses the save, whole ───────

def test_an_invoice_whose_customers_balance_fails_is_refused_whole():
    customer = Customer.objects.create(company='Broken Co')
    invoice = _invoice(customer)
    ledgers = list(Ledger.objects.order_by('pk').values('pk', 'value_available'))
    pendings = set(Pending.objects.values_list('pk', flat=True))
    _unreadable(customer)
    line = invoice.lines.get()
    with pytest.raises(Refused) as refused:
        save_record(Actor.system(), {'model_name': 'invoice', 'id': invoice.pk, 'lines': [
            {'id': line.pk, 'price': {**line.price, 'unit': 500.0}, '_dirty': True}]})
    assert 'Broken Co' in refused.value.message and 'customer.credit.limit' in refused.value.message
    invoice.refresh_from_db()
    assert invoice.totals['total'] == 77.0 and invoice.lines.get().price['unit'] == 77.0
    assert list(Ledger.objects.order_by('pk').values('pk', 'value_available')) == ledgers
    assert set(Pending.objects.values_list('pk', flat=True)) == pendings


def test_a_new_invoice_whose_customers_balance_fails_leaves_nothing():
    customer = Customer.objects.create(company='Broken Co')
    _unreadable(customer)
    with pytest.raises(Refused):
        save_record(Actor.system(), {'model_name': 'invoice', 'customer_id': customer.pk, 'terms': 'N30', 'lines': [
            {'item': {'description': 'Work'}, 'quantity': {'active': 1}, 'price': {'unit': 77.0}}]})
    assert not Invoice.objects.filter(customer_id=customer.pk).exists()
    assert not Ledger.objects.exists() and not _open_syncs().exists()


def test_a_customer_change_whose_balance_fails_is_refused_whole():
    """Saved on the model, outside the door: the invoice and its ledger still go together."""
    first, second = Customer.objects.create(company='First'), Customer.objects.create(company='Broken Co')
    invoice = _invoice(first)
    _unreadable(second)
    invoice.customer_id = second.pk
    with pytest.raises(Refused):
        invoice.save()
    assert Invoice.objects.get(pk=invoice.pk).customer_id == first.pk
    assert Ledger.objects.get(invoice_id=invoice.pk).org_id == first.pk
    assert _due(first) == 77.0 and not _open_syncs().exists()


@pytest.mark.parametrize('how', ['door', 'model'])
def test_a_cash_whose_customers_balance_fails_is_refused_whole(how):
    customer = Customer.objects.create(company='Broken Co')
    _unreadable(customer)
    with pytest.raises(Refused, match='Broken Co'):
        if how == 'model':
            _cash(customer)
        else:
            save_record(Actor.system(), {'model_name': 'cash', 'customer_id': customer.pk, 'amount': 40,
                                         'method': 'check'})
    assert not Cash.objects.filter(customer_id=customer.pk).exists()
    assert not Ledger.objects.filter(model_name='cash').exists()


def test_a_receipt_whose_vendors_balance_fails_is_refused_whole():
    vendor = Vendor.objects.create(company='Broken Vendor')
    receipt = _receipt(vendor)
    _unreadable(vendor)
    receipt.vendor_invoice_amount = Decimal('30.00')
    with pytest.raises(Refused, match='Broken Vendor'):
        receipt.save()
    assert Receipt.objects.get(pk=receipt.pk).vendor_invoice_amount != Decimal('30.00')
    assert Ledger.objects.get(model_name='receipt', parent_id=receipt.pk).value_available == 25


def test_a_receipt_whose_terms_do_not_exist_is_refused_and_says_so():
    receipt = _receipt(Vendor.objects.create(company='Terms Vendor'))
    receipt.terms = 'N-nowhere'
    with pytest.raises(Refused, match='N-nowhere'):
        receipt.save()
    assert Receipt.objects.get(pk=receipt.pk).terms == 'N30'


def test_a_write_off_with_no_account_set_still_has_its_ledger():
    """The GL preview on a cash is a note: an account not set yet is said there (journalizing refuses it),
    and neither the ledger nor the balance goes without."""
    customer = Customer.objects.create(company='Write Off')
    cash = Cash.objects.create(customer_id=customer.pk, amount=Decimal('5.00'), method='write-off', status='complete')
    assert Ledger.objects.get(model_name='cash', parent_id=cash.pk).value_available == -5
    assert _financial(customer)['customer']['deposits']['unapplied'] == 5.0
    assert 'bad_debt_writeoff' in Cash.objects.get(pk=cash.pk).metadata['gl_accounts']['error']


# ── a document that changes hands ─────────────────────────────────────

@pytest.mark.parametrize('how', ['door', 'model'])
def test_an_invoice_moved_to_another_customer_leaves_both_dues_right(how):
    first, second = Customer.objects.create(company='First'), Customer.objects.create(company='Second')
    _invoice(first, unit=10.0)
    invoice = _invoice(first)
    assert (_due(first), _due(second)) == (87.0, 0)
    if how == 'door':
        save_record(Actor.system(), {'model_name': 'invoice', 'id': invoice.pk, 'customer_id': second.pk})
    else:
        invoice.customer_id = second.pk
        invoice.save()
    assert (_due(first), _due(second)) == (10.0, 77.0)
    assert not _open_syncs().exists()


def test_an_invoice_that_loses_its_customer_leaves_the_due():
    customer = Customer.objects.create(company='First')
    invoice = _invoice(customer)
    invoice.customer = None
    invoice.save()
    assert _due(customer) == 0


def test_a_receipt_moved_to_another_vendor_leaves_both_dues_right():
    first, second = Vendor.objects.create(company='First'), Vendor.objects.create(company='Second')
    receipt = _receipt(first)
    receipt.vendor_id = second.pk
    receipt.save()
    assert (_due(first), _due(second)) == (0, 25.0)


# ── the ledger-sync Pending ───────────────────────────────────────────

def test_an_invoice_with_no_customer_leaves_no_open_pending():
    invoice = _invoice()
    mine = Pending.objects.filter(purpose=LEDGER_SYNC_PURPOSE, record_id=str(invoice.pk))
    assert mine.exists() and not mine.filter(dt_processed=0).exists()
    assert invoice.metadata['ledger']['dt_sync'] > 0


def _left_open(record_id):
    return Pending.objects.create(purpose=LEDGER_SYNC_PURPOSE, model_name='invoice', record_id=str(record_id))


def test_a_pending_left_open_by_an_older_version_is_listed_and_the_rebuild_closes_it():
    from django.core.management import call_command
    invoice = _invoice(Customer.objects.create(company='Older'))
    old, gone = _left_open(invoice.pk), _left_open(999999)
    result = check_balances(scope=('pending',))
    found = {f['record_id']: f['message'] for f in result['findings'] if f['check'] == 'pending.ledger_sync'}
    assert set(found) == {old.pk, gone.pk}
    assert all('rebuild_invoice_ledgers' in message for message in found.values())
    assert result['balanced']                        # a stale figure is its own finding, org.stored_due
    call_command('rebuild_invoice_ledgers')
    assert not _open_syncs().exists()


# ── the balance check reads the stored due ────────────────────────────

def _stored_due_findings(**scope):
    result = check_balances(scope=('cash',), **scope)
    found = [f for f in result['findings'] if f['check'] == 'org.stored_due']
    assert not (found and result['balanced'])
    return found


def _set_due(org, due):
    financial = _financial(org)
    financial[org.org_type]['balances']['due'] = due
    OrgBase.objects.filter(pk=org.pk).update(financial=financial)


def test_a_stored_due_that_is_not_its_ledger_is_a_finding():
    customer, vendor = Customer.objects.create(company='C'), Vendor.objects.create(company='V')
    _invoice(customer), _receipt(vendor)
    assert _stored_due_findings() == []
    _set_due(customer, 70.0), _set_due(vendor, 25.01)
    found = {f['record_id']: f for f in _stored_due_findings()}
    assert set(found) == {customer.pk, vendor.pk}
    assert (found[customer.pk]['have'], found[customer.pk]['expect']) == (70.0, 77.0)
    assert f'reconcile_financials --org-id={customer.pk}' in found[customer.pk]['message']
    assert [f['record_id'] for f in _stored_due_findings(org_id=vendor.pk)] == [vendor.pk]


def test_a_due_left_on_an_org_with_no_documents_is_a_finding_and_the_command_it_names_clears_it():
    from django.core.management import call_command
    customer = Customer.objects.create(company='Moved Away')
    _set_due(customer, 77.0)
    assert [f['record_id'] for f in _stored_due_findings()] == [customer.pk]
    call_command('reconcile_financials', org_id=str(customer.pk))
    assert _stored_due_findings() == []
