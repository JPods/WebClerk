"""rebuild_payable_ledgers runs (L2b-021: it read a field receipts no longer have), and changes nothing unless asked."""
from io import StringIO

import pytest
from django.core.management import call_command

from apps.accounts.models import Ledger
from apps.orgs.models import Vendor
from apps.transactions.models import Receipt, ReceiptLine

pytestmark = pytest.mark.django_db


def _run(*args):
    out = StringIO()
    call_command('rebuild_payable_ledgers', *args, stdout=out)
    return out.getvalue()


def test_it_lists_first_and_rebuilds_with_apply(backup_file):
    mill = Vendor.objects.create(company='Mill')
    bill = Receipt.objects.create(vendor_id=mill.pk, terms='N30')
    ReceiptLine.objects.create(receipt=bill, item={'description': 'Freight'}, quantity={'active': 1}, cost={'unit': 25})
    Receipt.objects.create()                                  # names no vendor
    rows = Ledger.objects.filter(model_name='receipt', parent_id=bill.pk)
    rows.update(value_available=7)

    assert 'Would rebuild 2 payable ledger(s) of 1 vendor(s)' in _run()
    assert [float(r.value_available) for r in rows.all()] == [7.0]
    assert 'Rebuilt 2 payable ledger(s); 1 vendor(s) refreshed; 0 out of step' in _run('--apply', '--backup', backup_file)
    assert [float(r.value_available) for r in rows.all()] == [25.0]
    mill.refresh_from_db()
    assert mill.financial['vendor']['balances']['due'] == 25.0
