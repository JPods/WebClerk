"""The journal entry of a card refund: "post with the refund" (Bill, 2026-12-28, Q814).

A payment that is posted debited cash and credited receivables, and the surcharge account with its surcharge. A refund
of it posts the opposite for what went back, when it is recorded: receivables for the customer's money, the surcharge
account for the surcharge, against cash, on the accounts the payment itself used. A payment not posted yet posts nothing
at the refund; journalizing it posts its own entry and one for each refund. The refund's event names its entry, so it
posts once, and unjournalizing the payment takes it back with the rest.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal


def unposted_refunds(cash) -> list:
    """The refunds of a posted payment that the journal has no entry for. A payment not posted has none: they post
    with it. Asked by the posting, and by check_balances, which reports what it finds."""
    from apps.accounts.services.cash_out_moves import _standing
    metadata = cash.metadata if isinstance(cash.metadata, dict) else {}
    refunds = metadata.get('refunds') or []
    if not refunds:
        return []
    rows = _standing(cash.pk)
    if not any(not row.event_id for row in rows):
        return []
    posted = {row.event_id for row in rows}
    return [refund for refund in refunds if refund['event_id'] not in posted]


def post_refund_entry(cash, refund) -> list:
    """Post one entry of metadata.refunds. Returns its rows: none where the payment is not posted, or this refund is.
    The caller holds the Cash locked."""
    from apps.accounts.services.cash_out_moves import _standing
    from apps.accounts.services.gl_posting import post
    from apps.accounts.services.journalize import journal_ida
    from apps.transactions.services.cash.cash_pending import refund_parts

    if refund not in unposted_refunds(cash):
        return []
    own = [row for row in _standing(cash.pk) if not row.event_id]
    # journalize_cash writes them in this order: cash, receivables, the surcharge.
    paid = next(row.account for row in own if row.debit)
    credited = [row.account for row in own if row.credit]
    money, surcharge = refund_parts(refund)
    if surcharge and len(credited) < 2:
        raise ValueError(f'Cash {cash.ida} is posted without its card surcharge, so the {surcharge / 100:.2f} of it that was '
                         f'refunded has no account to come off. Unjournalize the cash and journalize it again.')
    sides = [(account, {'debit': float(Decimal(cents) / 100)}) for account, cents in zip(credited, (money, surcharge)) if cents]
    sides.append((paid, {'credit': float(Decimal(money + surcharge) / 100)}))
    return post([dict(ida=journal_ida('CJ', cash.ida), account=account, source='automation', type='general',
                      source_id=cash.pk, source_model='cash', event_id=refund['event_id'],
                      dt_document=int(datetime.fromisoformat(refund['dt']).timestamp() * 1000),
                      note=f'Card refund of {(money + surcharge) / 100:.2f}', **side) for account, side in sides])


def post_refund_entries(cash) -> list:
    """The payment has just posted: one entry for each refund already made of it."""
    return [row for refund in unposted_refunds(cash) for row in post_refund_entry(cash, refund)]
