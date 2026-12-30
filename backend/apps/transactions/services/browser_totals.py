"""The browser computes a document's totals while it is edited; the server checks them at save.

Bill, 2026-11-08 (readme 107): "have the front end manage calculations until transactions are
saved … The front end and backend calculations must match." The one engine is compute_totals;
the browser carries a mirror of it (frontend totalsCompute.ts), held to it by the fixture
tests/test_totals_fixture.py writes. Three things live here:

``calc_context(obj)`` — what compute_totals reads from outside the document, served on the GET
beside the record so the browser's mirror has the same inputs: the company's tax policy, the
shipping services (for a ship-via priced as a percent of goods) and whether the customer is
exempt. Served, never stored.

``line_totals_not_stored(obj, lines)`` — the totals of lines that hold none, for the answer to a read.

``check_preview(ctx)`` — the save payload may carry ``_totals_preview``, the figures the browser
showed. After the save has recomputed, any difference from the stored totals is logged and said
back in the save's messages. The saved figures stand; nothing is refused (guide, not barriers).
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from common.decimals import safe_decimal as _d

logger = logging.getLogger(__name__)

#: Every document that carries totals. A requisition has lines but no totals; cash has neither.
TOTALS_MODELS = ('quote', 'order', 'invoice', 'purchase', 'workorder', 'receipt')

#: What the browser reports back from its preview, and what is compared.
PREVIEW_KEYS = ('amount', 'tax', 'shipping', 'other', 'total')

_SERVICE_KEYS = ('name', 'carrier_code', 'account', 'aliases', 'rate_method', 'rate_percent')


def calc_context(obj) -> Dict[str, Any]:
    from apps.core.models import Setting
    from apps.transactions.services.pricing.totals_compute import _customer_is_exempt, _tax_policy
    from apps.transactions.services.ended import is_worth_nothing
    setting = Setting.objects.filter(purpose='wc:shipping_service', is_active=True).only('config').first()
    services = ((setting.config or {}).get('service') or []) if setting else []
    return {
        'tax_policy': _tax_policy(),
        'worth_nothing': is_worth_nothing(obj, obj._meta.model_name),
        'shipping_services': [{k: svc.get(k) for k in _SERVICE_KEYS if svc.get(k) is not None}
                              for svc in services if isinstance(svc, dict)],
        'customer_exempt': _customer_is_exempt(getattr(obj, 'customer_id', None)),
    }


def line_totals_not_stored(obj, lines) -> Dict[Any, Dict[str, Any]]:
    """{line pk: totals} for the lines of a document that hold none, worked out by the one engine
    (compute_totals) for the answer to a read. Served, never stored.

    A line that never went through a recalculation holds ``{}`` under a right document total (the
    sample company's quotes, orders and purchases are all so). The person editing saw the browser's
    preview; anyone reading, as when another person holds the record, saw 0.00 on every line. A line
    with stored totals is answered as stored. A line that cannot be worked out is left without, the
    reason is logged, and the screen shows no amount: a document always opens."""
    model_name = obj._meta.model_name
    missing = {line.pk for line in lines if not getattr(line, 'totals', None) and getattr(line, 'is_active', True)}
    if model_name not in TOTALS_MODELS or not missing:
        return {}
    try:
        worked = _worked_out(obj, lines, model_name)
    except Exception as e:  # noqa: BLE001 - old and imported documents hold anything: a document always opens
        logger.exception('%s %s: its lines hold no totals and none can be worked out: %s', model_name, obj.pk, e)
        return {}
    return {pk: totals for pk, totals in worked.items() if pk in missing}


#: What a line's own figures give, whatever the other lines hold.
_OF_THE_LINE_ALONE = ('discounted_unit', 'amount', 'discount', 'cost', 'margin')


def _worked_out(obj, lines, model_name) -> Dict[Any, Dict[str, Any]]:
    """compute_totals for every line; where a line cannot be read (a precision of "two"), for the lines
    that can. A charge spread over the document cannot then be shared out, so those lines carry only
    what is theirs alone, and nothing when the document's discount is itself an amount to share."""
    from apps.transactions.services.pricing.totals_compute import compute_totals
    try:
        return compute_totals(obj, lines, model_name)['line_totals']
    except Exception as whole:  # noqa: BLE001 - which line it was is found below
        unreadable = [line for line in lines if not _readable(obj, line, model_name)]
        if not unreadable:
            raise
        logger.warning('%s %s: lines %s cannot be worked out and show no amount: %s', model_name, obj.pk,
                       ', '.join(str(line.pk) for line in unreadable), whole)
    if _d((getattr(obj, 'allocations', None) or {}).get('discount_amount', 0)):
        return {}
    rest = [line for line in lines if line not in unreadable]
    worked = compute_totals(obj, rest, model_name)['line_totals'] if rest else {}
    return {pk: {k: totals[k] for k in _OF_THE_LINE_ALONE if k in totals} for pk, totals in worked.items()}


def _readable(obj, line, model_name) -> bool:
    from apps.core.services.door import Refused
    from apps.transactions.services.pricing.totals_compute import compute_totals
    try:
        compute_totals(obj, [line], model_name)
    except Refused:
        return True                 # about the document (a charge with no product line), not this line
    except Exception:  # noqa: BLE001 - the caller logs it, with the reason
        return False
    return True


def check_preview(ctx) -> None:
    preview = ctx.data.get('_totals_preview')
    if not isinstance(preview, dict):
        return
    # A document that has ended out of the GL gave back what it did (ended.py): an invoice or a receipt is worth
    # nothing, and an order, quote, purchase or workorder has let go of what it committed, whatever the screen added
    # up before Save. That is the save doing what was asked, not a figure to warn about (browser pass m21, defect 19;
    # still said of a purchase and an order in the m24 pass).
    from apps.transactions.services.ended import is_ended
    if is_ended(ctx.obj) and not getattr(ctx.obj, 'dt_journaled', 0):
        return
    # The totals as the database holds them now: the recompute ran before the after hooks
    # (save.py: _post_persist, then refresh_from_db), and a reprice in this same hook saves
    # lines through their own instances, so the row is read, not the object in hand.
    stored = (type(ctx.obj).objects.filter(pk=ctx.obj.pk).values_list('totals', flat=True).first()
              or getattr(ctx.obj, 'totals', None) or {})
    diffs = [(k, _d(preview[k]), _d(stored.get(k, 0)))
             for k in PREVIEW_KEYS if k in preview and _d(preview[k]) != _d(stored.get(k, 0))]
    if not diffs:
        return
    logger.warning('browser totals differed from the saved %s %s: %s', ctx.model_key, ctx.obj.pk,
                   '; '.join(f'{k} browser {b} saved {s}' for k, b, s in diffs))
    k, b, s = next(((k, b, s) for k, b, s in diffs if k == 'total'), diffs[0])
    ctx.messages.append(
        f"The {k} shown while editing was {b}; the save computed {s}. The saved figures stand.")
