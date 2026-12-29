"""Family 3 door commands (Bill, 2026-11-29): <document>~recalc, <line>~recalc, <line>~reprice,
<document>~close.

Each runs as every command does (authorize, lock, hooks before and after, the audit Log). The
work is the one function that already does it: totals_compute.recalculate_totals and
recalculate_line, reprice.reprice_line. The _manage actions recalculate_totals and
recalculate_line call these.
"""
from __future__ import annotations

from typing import Any, Dict

from apps.transactions.services.validate_status import GONE

#: Documents with lines and totals; their line models, by door key.
DOCUMENTS = ('quote', 'order', 'invoice', 'purchase', 'workorder', 'receipt')
LINES = ('quote_line', 'order_line', 'invoice_line', 'purchase_line', 'workorder_line', 'receipt_line')


def recalc(ctx) -> Dict[str, Any]:
    """Recompute the document's totals from its lines and save them (totals, total, balance)."""
    from apps.transactions.services.pricing.totals_compute import recalculate_totals
    return recalculate_totals(ctx.obj.pk, ctx.obj._meta.model_name)


def line_recalc(ctx) -> Dict[str, Any]:
    """Save the line (its envelopes normalized) and recompute its document's totals."""
    from apps.transactions.services.pricing.totals_compute import recalculate_line
    return recalculate_line(ctx.obj.pk, ctx.model_key)


def line_reprice(ctx) -> Dict[str, Any]:
    """Price the line again by its document's customer and price level; a fixed or partly taken line is refused."""
    from apps.core.services.door import Refused
    from apps.transactions.services.reprice import reprice_line
    line = ctx.obj
    doc = line.parent
    outcome, entry = reprice_line(line, doc)
    if outcome == 'kept':
        raise Refused(409, 'line_price_kept', f"Line {line.line_number or line.pk} keeps its price: {entry['why']}.", entry)
    if outcome is None:
        return {'line': line.pk, 'repriced': False, 'note': 'the price is already what the customer and level give'}
    from apps.transactions.services.pricing.totals_compute import recalculate_totals
    recalculate_totals(doc.pk, doc._meta.model_name)
    return {**entry, 'repriced': True}


#: Documents that close, and the statuses each may close to (the lead, 2026-11-29): an order
#: closes only to canceled; order~complete is the one way to complete an order.
CLOSES = {'quote': ('complete', 'canceled'), 'order': ('canceled',), 'purchase': ('complete', 'canceled'),
          'workorder': ('complete', 'canceled')}


def close(ctx) -> Dict[str, Any]:
    """Close the document and release what it still commits; {reason, status}, both required.

    close_transaction, the one door a commitment leaves through. An order closes only to canceled
    (completing an order is order~complete, with its alerts); quote, purchase and workorder close to
    complete or canceled. How close_transaction saves its lines is unchanged here: whether those
    saves go through the door, and what happens to quantity.active, waits on Bill's ruling on
    order~complete.
    """
    from django.core.exceptions import ValidationError
    from apps.core.services.door import Refused
    from apps.transactions.services.close_transaction import close_transaction
    model_key = ctx.obj._meta.model_name
    allowed = CLOSES[model_key]
    data = ctx.data or {}
    status = data.get('status')
    if not status:
        # No default: an order is not canceled, nor a purchase completed, by leaving a word out
        # (the lead, 2026-11-29). Before, _manage close_transaction defaulted to 'complete'.
        way = ' To complete an order use order~complete.' if model_key == 'order' else ''
        raise Refused(409, 'close_status_required',
                      f'Say how the {model_key} closes: "status" is {" or ".join(chr(34) + x + chr(34) for x in allowed)}.{way}',
                      {'statuses': list(allowed)})
    if status not in allowed:
        if model_key == 'order' and status == 'complete':
            raise Refused(409, 'complete_with_order_complete',
                          'An order is completed with order~complete, which shows its open lines first. '
                          'order~close cancels: send status "canceled".', {'statuses': list(allowed)})
        raise Refused(400, 'close_status', f'A {model_key} closes to {" or ".join(allowed)}.', {'statuses': list(allowed)})
    reason = (data.get('reason') or '').strip()
    if not reason:
        raise Refused(400, 'reason_required', f'Say why the {model_key} closes: "reason".')
    if model_key == 'workorder' and status in GONE:
        from apps.transactions.services import reversal
        reversal.refuse(ctx.obj, status)
    if model_key == 'order':
        # Bill, 2026-11-30: canceling an order "can only be done if there are no journalized
        # invoices for that order. In which case the invoices would have to first be canceled,
        # then the order." So a live invoice refuses it, and the refusal says which and why.
        from apps.transactions.models import Invoice
        live = list(Invoice.objects.filter(parent_model='order', parent_id=ctx.obj.pk)
                    .exclude(status__in=GONE).order_by('pk'))
        if live:
            posted = [i for i in live if i.dt_journaled]
            # The sentence names only the invoices this caller could read; the count is the order's.
            from apps.core.services.record_serialize import visible_queryset
            readable = set(visible_queryset('invoice', actor=ctx.actor)[1].filter(pk__in=[i.pk for i in live])
                           .values_list('pk', flat=True))
            named = ', '.join(i.ida or f'#{i.pk}' for i in live[:8] if i.pk in readable)
            how = (f' {len(posted)} of them are journalized: unjournalize each, then void it.' if posted
                   else ' Void each invoice first.')
            raise Refused(409, 'order_has_invoices',
                          f'This order has {len(live)} invoice(s){f" ({named})" if named else ""}, so it cannot be canceled.{how} '
                          'To end an order that was partly invoiced, use order~complete.',
                          {'invoices': [{'id': i.pk, 'ida': i.ida, 'status': i.status,
                                         'journalized': bool(i.dt_journaled)} for i in live]})
    user = getattr(ctx.actor, 'user', None)
    acted_by = (getattr(user, 'email', '') or f'contact {getattr(user, "pk", "")}') if user else 'system'
    try:
        result = close_transaction(model_key, ctx.obj.pk, reason=reason, acted_by=acted_by, status=status)
        if model_key == 'order' and not result.get('already_closed'):
            from apps.transactions.services.fulfillment.fulfillment_backorder import close_backorders_for_order
            result['backorders_closed'] = close_backorders_for_order(
                ctx.obj.pk, ctx.actor, f'order~close ({status}): {reason}')
        result['process_note'] = f'{model_key}~close ({status}): {reason}'
        return result
    except ValidationError as e:
        raise Refused(400, 'close_refused', '; '.join(e.messages), getattr(e, 'message_dict', None))


#: The figures recalc answers with, each the document's leaf of that name: a caller is shown the
#: ones their role reads on the document. margin and margin_pc went out as plain words to
#: roles whose lists do not name them (review change 4).
RECALC_SHOWS = {key: f'totals.{key}' for key in ('amount', 'tax', 'shipping', 'finance_charge', 'total',
                                                 'balance', 'margin', 'margin_pc')}


def register() -> None:
    from apps.core.services.verbs import Holds, register_command
    for model_key in DOCUMENTS:
        register_command(model_key, 'recalc', recalc, says=('lines_recalculated',), shows=RECALC_SHOWS)
    for model_key in LINES:
        document = model_key[:-len('_line')]
        register_command(model_key, 'recalc', line_recalc, says=('message',),
                         holds={'line': Holds(model_key, shows={'line_id': 'id'}),
                                'totals': Holds(document, says=('lines_recalculated',), shows=RECALC_SHOWS)})
    from apps.transactions.services.reprice import PRICED_LINES, repriced_shows
    for model_key in PRICED_LINES:
        register_command(model_key, 'reprice', line_reprice, says=('repriced', 'note', 'resolved_by'),
                         shows=repriced_shows(), posts=('action',))
    for model_key in CLOSES:
        # What was released is the lines' open quantities; the backorders closed are action ids.
        register_command(model_key, 'close', close, says=('closed', 'already_closed', 'lines', 'backorders_closed'),
                         shows={'released': 'lines.quantity.remaining'},
                         posts=('item', 'action', *(('package',) if model_key == 'order' else ())),
                         # The invoices that stop an order closing: each to a caller who could read it.
                         refused=Holds(model_key, holds={'invoices': Holds('invoice', by='id', says=('journalized',))}))
