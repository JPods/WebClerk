"""invoice~credit_memo: the credit memo of an invoice (Bill, 2026-12-30, Q897: "yes on the invoice. Credit memos
should not be cloned. Credit memos should be created from their order or by hand.").

    POST /wcapi/invoice/<id>/credit_memo/   {}

What a credit memo is in the data: an invoice whose total is below zero (commission_compute.is_credit_memo). It is
told from an invoice by nothing else: same model, same numbering, same statuses, journalized by the same command.

Three ways to one:
- This command, on the invoice. The memo keeps the invoice's prices, discounts, tax setup, terms, addresses and
  reps as they stand on the invoice, and its lines are the invoice's at the negative of what is left to credit.
  Each line names the invoice line it credits (refs.credits.invoice_line_id), so its goods come back to stock at
  the cost that line took them out at (Q884: line_door.credited_lines, inventory_layers.taken_out). When the
  invoice was made from an order, the memo is for the same order and each line for the same order line, so the
  order has that quantity left to invoice again.
- From the order: To Invoice on the order again, then the quantity made negative on the invoice's line. Nothing
  here is used by that route: it was, and is, a conversion and a person's edit. Its line credits the order line's
  other invoices (credited_lines).
- By hand: a new invoice with negative quantities. It names nothing, and its goods come back at the average.

The memo is built and saved as a conversion's target is (convert.convert_record: the header and its lines as the
server's own, ``server_set``), so a role that may make an invoice gets the memo whole, at the invoice's figures,
whatever it may type. The header fields are the ones a sale carries from step to step (convert's own list).

A memo of a memo is refused. An invoice with nothing left to credit is refused, naming the memos that credited it.
An invoice that is not journalized is credited all the same, and the person is told it could still be changed or
voided instead (the house rule: coach, do not police; either way the books balance, each document posts its own).
Clone refuses a credit memo and points here (record_clone.clone).
"""
from __future__ import annotations

import copy
from decimal import Decimal
from typing import Any, Dict, List

#: Where a memo, and each of its lines, names what it credits: refs.credits. On the header {model, id, ida}; on a
#: line {invoice_id, invoice_line_id}. One key, read by credited_lines (the return's cost) and credits_an_invoice.
CREDITS = 'credits'
HOW = ('A credit memo is made from the invoice it credits (open that invoice and choose Workflow, Credit Memo), '
       'from its order (To Invoice on the order, then the quantity made negative on the new invoice), '
       'or by hand (a new invoice with negative quantities).')


def credits_of(record) -> Dict[str, Any]:
    """What this invoice, or invoice line, says it credits (refs.credits); {} when it names nothing."""
    refs = record.refs if isinstance(getattr(record, 'refs', None), dict) else {}
    named = refs.get(CREDITS)
    return named if isinstance(named, dict) else {}


def credits_an_invoice(invoice) -> bool:
    """Made by this command: it took that invoice's reps and rates as they stood."""
    return credits_of(invoice).get('model') == 'invoice'


def _dec(value) -> Decimal:
    return Decimal(str(value or 0))


def credited_so_far(invoice) -> Dict[int, Decimal]:
    """{invoice line id: the quantity memos have already credited of it}, a positive number. Only memos that name the
    line (made here), and not one that was voided, canceled or deleted: it credited nothing."""
    from django.db.models import Q
    from apps.transactions.models import InvoiceLine
    from apps.transactions.services.validate_status import NEGATING, _without
    done: Dict[int, Decimal] = {}
    lines = (InvoiceLine.objects.filter(**{f'refs__{CREDITS}__invoice_id': invoice.pk})
             .filter(Q(invoice__in=type(invoice).objects.filter(_without(NEGATING)))).exclude(invoice_id=invoice.pk))
    for line in lines:
        credited = -_dec((line.quantity or {}).get('active'))
        of = credits_of(line).get('invoice_line_id')
        if of and credited > 0:
            done[int(of)] = done.get(int(of), Decimal(0)) + credited
    return done


def _memos_of(invoice) -> List[str]:
    from apps.transactions.models import Invoice
    return [ida or f'#{pk}' for pk, ida in Invoice.objects.filter(**{f'refs__{CREDITS}__id': invoice.pk,
                                                                     f'refs__{CREDITS}__model': 'invoice'})
            .order_by('pk').values_list('pk', 'ida')]


#: What a line holds for the whole line, whatever its quantity: a flat discount, and the shipping and handling it
#: charges (totals_compute adds them to the line's total as they stand).
WHOLE_LINE = ('discount_amount', 'shipping', 'handling')


def _rate(held, share: Decimal) -> Dict[str, Any]:
    """A line's price or cost as the memo carries it: as it stands on the invoice. What is for the whole line
    (WHOLE_LINE) the memo takes its share of for the quantity credited, negative as the quantity is: the flat discount
    is spread per unit (flat / quantity), and the line's own shipping and handling are credited, not charged again."""
    rate = copy.deepcopy(held) if isinstance(held, dict) else {}
    for key in WHOLE_LINE:
        whole = _dec(rate.get(key))
        if whole:
            rate[key] = float(-(whole * share))
    return rate


def _memo_line(line, quantity: Decimal, active: Decimal) -> Dict[str, Any]:
    from apps.transactions.services.convert.convert import _copy_commission
    share = quantity / active
    refs = {CREDITS: {'invoice_id': line.invoice_id, 'invoice_line_id': line.pk}}
    held = line.refs if isinstance(line.refs, dict) else {}
    if isinstance(held.get('source'), dict) and held['source']:
        refs['source'] = copy.deepcopy(held['source'])      # the same order line: its remaining follows (parent_line_id)
    built = {
        'line_number': line.line_number or 0, 'line_type': line.line_type or 'product',
        'item': copy.deepcopy(line.item or {}),
        'quantity': {'active': float(-quantity), 'staged': float(-quantity)},
        'price': _rate(line.price, share), 'cost': _rate(line.cost, share),
        'price_level': line.price_level or '', 'status': '', 'is_active': True, 'refs': refs, '_dirty': True,
    }
    tax = {k: v for k, v in (line.tax or {}).items() if k.endswith('_rate') and v not in (None, '')}
    carried = {'tax': tax, 'config': copy.deepcopy(line.config) if isinstance(line.config, dict) else None,
               'commission': _copy_commission(line.commission), 'assigned_to_id': getattr(line, 'assigned_to_id', None)}
    built.update({key: value for key, value in carried.items() if value})
    return built


def _header(invoice) -> Dict[str, Any]:
    from apps.transactions.services.convert.convert import (_HEADER_COPY_FIELDS_SELL, _carry_document_discount,
                                                             _copy_commission)
    header: Dict[str, Any] = {'status': 'planned'}
    for field in _HEADER_COPY_FIELDS_SELL:
        if field == 'customer':
            continue
        value = getattr(invoice, field, None)
        if value not in (None, '', {}, []):
            header[field] = copy.deepcopy(value) if isinstance(value, (dict, list)) else value
    if invoice.parent_id and invoice.parent_model:
        header.update(parent_id=invoice.parent_id, parent_model=invoice.parent_model)
    probe = type('Probe', (), {'allocations': {}})()
    _carry_document_discount(invoice, probe)       # as a percent, which a negative document takes as it is
    if probe.allocations:
        header['allocations'] = probe.allocations
    if invoice.commission:
        header['commission'] = _copy_commission(invoice.commission)
    refs = {CREDITS: {'model': 'invoice', 'id': invoice.pk, 'ida': invoice.ida or ''}}
    held = invoice.refs if isinstance(invoice.refs, dict) else {}
    if isinstance(held.get('source'), dict) and held['source']:
        refs['source'] = copy.deepcopy(held['source'])
    header['refs'] = refs
    return header


def credit_memo(ctx) -> Dict[str, Any]:
    """Make the credit memo of an invoice: a new invoice whose lines are the invoice's at the negative of what is left to credit."""
    from apps.core.services.door import Refused
    from apps.core.services.save import save_record
    from apps.core.services.comment_stamp import append_comment
    from apps.transactions.services.ended import is_ended
    from apps.transactions.services.pricing.commission_compute import is_credit_memo
    invoice = ctx.obj
    name = invoice.ida or f'#{invoice.pk}'
    if is_credit_memo(invoice):
        raise Refused(409, 'is_a_credit_memo',
                      f'Nothing was made: invoice {name} is itself a credit memo (its total is below zero), and a credit '
                      f'memo is not credited. To take a credit memo back, make an invoice for the same quantities and '
                      f'journalize it; if the memo was journalized by mistake, accounting or an admin unjournalizes it.',
                      {'invoice': invoice.pk})
    if is_ended(invoice):
        raise Refused(409, 'source_ended', f'Nothing was made: invoice {name} is {invoice.status}, so it charged nothing '
                      f'and there is nothing to credit.', {'invoice': invoice.pk, 'status': invoice.status})
    done = credited_so_far(invoice)
    lines, partly = [], []
    for line in invoice.lines.order_by('line_number', 'pk'):
        active = _dec((line.quantity or {}).get('active'))
        left = active - done.get(line.pk, Decimal(0))
        if active <= 0 or left <= 0:
            continue                                   # a line that is itself a return, or one credited in full
        if left != active:
            partly.append(f'Line {line.line_number}: {float(left):g} of {float(active):g} credited here; the rest was credited before.')
        lines.append(_memo_line(line, left, active))
    if not lines:
        memos = _memos_of(invoice)
        raise Refused(409, 'nothing_to_credit',
                      f'Nothing was made: invoice {name} has nothing left to credit. '
                      + (f'It was credited by {", ".join(memos)}. ' if memos else 'It has no line with a quantity above 0. ')
                      + 'To credit something else, make an invoice with negative quantities by hand.',
                      {'invoice': invoice.pk, 'memos': memos})
    header = {**_header(invoice), 'lines': lines}
    result = save_record(ctx.actor, {}, model_key='invoice', server_set=header)
    memo = result.obj
    memo.refresh_from_db()
    if append_comment(memo, 'process', f'Credit memo for invoice {name}.', user=getattr(ctx.actor, 'user', None),
                      source='invoice~credit_memo'):
        type(memo).objects.filter(pk=memo.pk).update(comments=memo.comments)
    messages = [m for m in result.messages or [] if isinstance(m, str)]
    messages.append(f'Credit memo {memo.ida or memo.pk} is made for invoice {name}, at the prices and discounts the invoice '
                    f'charged. It is planned: check its quantities, then release and journalize it.')
    messages += partly
    held = invoice.allocations if isinstance(invoice.allocations, dict) else {}
    charges = [f'{key} {_dec(held.get(key)):.2f}' for key in ('shipping', 'other') if _dec(held.get(key))]
    if charges:
        messages.append(f"The invoice's own charges ({', '.join(charges)}) are not on the memo. "
                        f'Type them on the memo, negative, if they are credited too.')
    if not invoice.dt_journaled:
        messages.append(f'Invoice {name} is not journalized yet, so it can still be changed or voided instead of credited.')
    return {'invoice_id': memo.pk, 'invoice_ida': memo.ida or '', 'credits_id': invoice.pk, 'credits_ida': invoice.ida or '',
            'lines_saved': len(lines), 'messages': messages,
            'process_note': f'invoice~credit_memo: credit memo {memo.ida or memo.pk} made'}


def register() -> None:
    from apps.core.services.verbs import NEW_DOCUMENT_POSTS, PARTY_POSTS, register_command
    register_command('invoice', 'credit_memo', credit_memo,
                     says=('invoice_id', 'invoice_ida', 'credits_id', 'credits_ida', 'lines_saved', 'messages'),
                     makes=('invoice',),
                     # as order~to_invoice: the memo's lines, the stock layers its goods come back to and their
                     # movements, and the order line it is for
                     posts=('invoice_line', 'order', 'order_line', 'action', 'inventory_layer', 'products.inventorymovement',
                            *NEW_DOCUMENT_POSTS, *PARTY_POSTS))
