"""Every refund recorded on a Cash says how much of it was surcharge (surcharge_cents in metadata.refunds; Bill,
2026-12-28, Q819: the person refunding chooses it). Refunds made before then carry none.

Those took the surcharge first: the program of the time counted the surcharge as money still unapplied, and took from
the documents only what a refund had over that. So a row's refunds, in the order they were made, are the surcharge until
it is used up and the customer's money from there. A payment with no surcharge: 0. The amounts, the Cash's available and
its documents stay as they are. A second run finds nothing. Says how many. Backwards nothing changes: the older program
does not read it.
"""
from decimal import Decimal

from django.db import migrations


def _surcharge(cash) -> int:
    """Cents of card surcharge in the payment (cash_pending.surcharge_in, as it stood here)."""
    fees = cash.metadata.get('processing_fees') or []
    if (cash.amount or 0) <= 0 or not any(isinstance(f, dict) and f.get('type') == 'dual-pricing-surcharge' for f in fees):
        return 0
    return int(Decimal(cash.fee_amount or 0) * 100)


def forward(apps, schema_editor):
    Cash = apps.get_model('transactions', 'Cash')
    refunds = said = 0
    for cash in Cash.objects.filter(metadata__has_key='refunds').order_by('pk').iterator():
        held = cash.metadata['refunds']
        if not isinstance(held, list) or not all(isinstance(r, dict) for r in held):
            continue
        refunds += len(held)
        old = [r for r in held if 'surcharge_cents' not in r]
        if not old:
            continue
        left = _surcharge(cash) - sum(int(r.get('surcharge_cents') or 0) for r in held)
        for refund in old:
            refund['surcharge_cents'] = min(int(refund.get('amount_cents') or 0), max(left, 0))
            left -= refund['surcharge_cents']
        said += len(old)
        Cash.objects.filter(pk=cash.pk).update(metadata=cash.metadata)
    if refunds:
        print(f'  transactions.0090: {said} of {refunds} card refunds now say how much of them was surcharge')


class Migration(migrations.Migration):

    dependencies = [('transactions', '0089_cash_lists_a_refund_nobody_answered')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
