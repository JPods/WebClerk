"""A cash amount is positive and its type is the direction (Bill, 2026-12-24, Q540 and Q548).

Until this release a payment out was stored as a negative amount and the save set the type from the sign. So the
sign is what the stored records mean: a negative one becomes positive with type cash-out, and a positive one is
cash-in, whatever its type column says. No journal row, ledger row, balance or application changes: each was, and
is, worked out from the direction.

A record with no amount has no sign, and says cash-out only because that was the column's default. Filled after
the release it would be booked as paid out, so its direction is read from what it holds (direction_said, the rule
of Cash.implied_type): a card payment is cash-in, a vendor prepayment cash-out, one on an invoice, an order or a
customer cash-in, one on a receipt or a purchase cash-out, and the other way when that invoice or receipt is a
credit. Where nothing says, the type is left blank and the save asks for it when an amount is entered. Each such
record is listed as it is changed. One that says cash-in was told so, and is left alone.

A changed record's version moves on, so a form opened before is refused rather than saving the old direction back.
A record whose amount was turned keeps it in metadata.amount_was. Once the table refuses a negative amount (0086)
the records are converted, and a second run changes none: a cash-out typed since then is a payment out.

The cash definition's two lists of types offered "received" and "disbursed", which the save overwrote; they offer
cash-in and cash-out. A dashboard card that told money out by amount__lt 0 asks for the type.
"""
from decimal import Decimal

from django.db import migrations
from django.db.models import F

CONSTRAINT = 'cash_amount_is_positive'
TYPES = {'received': 'cash-in', 'disbursed': 'cash-out'}
LABELS = {'cash-in': 'Cash In', 'cash-out': 'Cash Out'}


def converted(connection, table) -> bool:
    with connection.cursor() as cursor:
        return CONSTRAINT in connection.introspection.get_constraints(cursor, table)


def direction_said(cash):
    """(type, what says so) of a record with no amount; ('', ...) when nothing it holds says."""
    metadata = cash.metadata if isinstance(cash.metadata, dict) else {}
    if cash.purpose == 'connection-payservice' or metadata.get('payservice'):
        return 'cash-in', 'a card payment'
    if cash.category == 'prepayment':
        return 'cash-out', 'a prepayment to a vendor'
    for name, way, other in (('Invoice', 'cash-in', 'cash-out'), ('Receipt', 'cash-out', 'cash-in')):
        document_id = getattr(cash, f'{name.lower()}_id')
        if document_id:
            totals = cash._meta.apps.get_model('transactions', name).objects.filter(pk=document_id).values_list('totals', flat=True).first()
            credit = float((totals or {}).get('total') or 0) < 0
            return (other if credit else way), f"its {name.lower()}{', a credit' if credit else ''}"
    if cash.purchase_id or cash.parent_model in ('purchase', 'receipt'):
        return 'cash-out', f"its {'purchase' if cash.purchase_id else cash.parent_model}"
    if cash.parent_model in ('order', 'invoice', 'customer'):
        return 'cash-in', f'its {cash.parent_model}'
    if cash.customer_id and not cash.vendor_id:
        return 'cash-in', 'its customer'
    return '', 'nothing on it says'


def direct_empty(Cash):
    """The records with no amount: [(id, type given, what says so)]."""
    out = []
    for cash in Cash.objects.filter(amount=0).exclude(type__in=('cash-in', '')).order_by('pk'):
        way, why = direction_said(cash)
        out.append((cash.pk, way, why))
        if way != cash.type:
            Cash.objects.filter(pk=cash.pk).update(type=way, version=F('version') + 1)
    return out


def turn_amounts(Cash):
    """(payments out turned positive, received marked cash-in, the records with no amount)."""
    empty = direct_empty(Cash)
    out = 0
    for row in Cash.objects.filter(amount__lt=0).values('pk', 'amount', 'available', 'tendered', 'metadata').iterator():
        metadata = row['metadata'] if isinstance(row['metadata'], dict) else {}
        Cash.objects.filter(pk=row['pk']).update(
            type='cash-out', amount=-row['amount'], available=-(row['available'] or Decimal('0')),
            tendered=abs(row['tendered'] or Decimal('0')), metadata={**metadata, 'amount_was': str(row['amount'])},
            version=F('version') + 1)
        out += 1
    was_out = Cash.objects.filter(amount__gt=0, metadata__amount_was__isnull=True).exclude(type='cash-in')
    return out, was_out.update(type='cash-in', version=F('version') + 1), empty


def _options(options):
    if not isinstance(options, list):
        return options
    out, seen = [], set()
    for option in options:
        value = option.get('value') if isinstance(option, dict) else option
        new = TYPES.get(value, value)
        if new in seen:
            continue
        seen.add(new)
        out.append(option if new == value else {**option, 'value': new, 'label': LABELS[new]}
                   if isinstance(option, dict) else new)
    return out


def _definition(config):
    for part, key in (('selectlists', None), ('behaviors', 'options')):
        held = config.get(part)
        if not isinstance(held, dict) or 'type' not in held:
            continue
        kind = held['type']
        if key is None:
            kind = _options(kind)
        elif isinstance(kind, dict) and key in kind:
            kind = {**kind, key: _options(kind[key])}
        config = {**config, part: {**held, 'type': kind}}
    return config


def _filters(filters):
    if not isinstance(filters, dict):
        return filters
    names = {'amount__gt': 'cash-in', 'amount__lt': 'cash-out'}
    return {('type' if k in names and v in (0, '0') else k): (names[k] if k in names and v in (0, '0') else v)
            for k, v in filters.items()}


def _card(config):
    card = (config.get('cards') or {}).get('cash') if isinstance(config.get('cards'), dict) else None
    if not isinstance(card, dict):
        return config
    new = {**card, 'filters': _filters(card['filters'])} if 'filters' in card else dict(card)
    if isinstance(card.get('metrics'), list):
        new['metrics'] = [{**m, 'filters': _filters(m['filters'])} if isinstance(m, dict) and 'filters' in m else m
                          for m in card['metrics']]
    return {**config, 'cards': {**config['cards'], 'cash': new}}


def setting_config(purpose, parent_model, config):
    if not isinstance(config, dict):
        return config
    if purpose == 'wc:model':
        return _definition(config) if parent_model == 'cash' else config
    return _card(config)


def settings(Setting):
    changed = 0
    for row in Setting.objects.values('pk', 'purpose', 'parent_model', 'config').iterator():
        new = setting_config(row['purpose'], row['parent_model'], row['config'])
        if new != row['config']:
            Setting.objects.filter(pk=row['pk']).update(config=new)
            changed += 1
    return changed


def forward(apps, schema_editor):
    Cash = apps.get_model('transactions', 'Cash')
    out = positive = 0
    empty = []
    if not converted(schema_editor.connection, Cash._meta.db_table):
        out, positive, empty = turn_amounts(Cash)
    print(f'\n  cash: {out} payments out stored positive, {positive} received marked cash-in; '
          f"{settings(apps.get_model('core', 'Setting'))} settings")
    for pk, way, why in empty:
        print(f"  cash {pk}, no amount: direction inferred as {way or 'not said (blank)'}, from: {why}")


class Migration(migrations.Migration):

    dependencies = [('transactions', '0084_a_tax_rate_is_a_percent')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
