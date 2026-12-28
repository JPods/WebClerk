"""A Cash charged before 2026-12-27 kept more of the card than Bill's rule allows ("Last four + references", Q774,
and the authorization code, Q778). Here it goes from the rows already stored:

- refs.card keeps last4 and auth_code, and nothing else;
- in refs, metadata, config and gateway_response, whatever the depth: the card's own token, its type, expiry and
  fingerprint, and the gateway's tokens an earlier version copied there. What a company defined itself
  (userdefined) loses only a card token;
- a card token those named is also taken out of any text of the row, comments and prefs included (a gateway's sentence).

Kept: gateway_transaction_id, gateway_payment_intent_id and metadata.refunds, which a refund and the webhook use. A
charge's or a refund's token in an audit entry is a copy of one of those and goes; where it is the only one left, the
entry keeps it as event_id, so no charge or refund loses its reference.

No amount, status or date changes. A second run finds nothing. Says how many rows and what, never a value. Backwards
nothing comes back.
"""
from collections import Counter

from django.db import migrations

CARD_TOKENS = ('pm_token', 'payment_method_token')
OF_THE_CARD = ('brand', 'card_type', 'exp_month', 'exp_year', 'expiry', 'fingerprint')
REFERENCES = ('token', 'transaction_token', 'refund_token', 'spreedly_token')
KEPT = ('last4', 'auth_code')
SCRUBBED = ('refs', 'metadata', 'config', 'gateway_response')
READ = (*SCRUBBED, 'comments', 'prefs')


def _tokens(node):
    """The card tokens a row names."""
    if isinstance(node, dict):
        yield from (v for k, v in node.items() if k in CARD_TOKENS and isinstance(v, str) and v.strip())
    for held in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
        yield from _tokens(held)


def _without(node, taken, theirs=False):
    """The node without the names above. theirs: beneath userdefined, where only a card token goes."""
    if isinstance(node, list):
        return [_without(entry, taken, theirs) for entry in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        if key in CARD_TOKENS or (not theirs and key in (*OF_THE_CARD, *REFERENCES)):
            taken[key] += 1
        else:
            out[key] = _without(value, taken, theirs or key == 'userdefined')
    return out


def _said(node, cards, taken):
    """The node with these card tokens out of every text."""
    if isinstance(node, dict):
        return {key: _said(value, cards, taken) for key, value in node.items()}
    if isinstance(node, list):
        return [_said(entry, cards, taken) for entry in node]
    if isinstance(node, str):
        for card in cards:
            if card in node:
                taken['a card token in a text'] += 1
                node = node.replace(card, '[key removed]')
    return node


def _audited(metadata, held, cards):
    """The audit entries, each reference that stands nowhere else on the row under event_id."""
    trail = metadata.get('audit_trail') if isinstance(metadata, dict) else None
    if not isinstance(trail, list):
        return metadata
    out = []
    for entry in trail:
        details = entry.get('details') if isinstance(entry, dict) else None
        if isinstance(details, dict) and not details.get('event_id'):
            alone = [details[k] for k in REFERENCES if isinstance(details.get(k), str) and details[k]
                     and details[k] not in held and details[k] not in cards]
            if alone:
                entry = {**entry, 'details': {**details, 'event_id': alone[0]}}
        out.append(entry)
    return {**metadata, 'audit_trail': out}


def _clean(row, taken):
    cards = sorted({t for field in READ for t in _tokens(row[field])}, key=len, reverse=True)
    metadata = row['metadata']
    refunds = metadata.get('refunds') if isinstance(metadata, dict) else None
    held = {row['gateway_transaction_id'], row['gateway_payment_intent_id'],
            *(str(r.get('event_id')) for r in (refunds if isinstance(refunds, list) else ()) if isinstance(r, dict))}
    out = {**row, 'metadata': _audited(metadata, held, cards)}
    refs = row['refs']
    if isinstance(refs, dict) and 'card' in refs:
        card = refs['card'] if isinstance(refs['card'], dict) else {}
        taken.update(k for k in card if k not in KEPT)
        out['refs'] = {**refs, 'card': {k: card[k] for k in KEPT if k in card}}
    for field in SCRUBBED:
        out[field] = _without(out[field], taken)
    return {field: _said(out[field], cards, taken) for field in READ}


def forward(apps, schema_editor):
    Cash = apps.get_model('transactions', 'Cash')
    read = changed = 0
    taken = Counter()
    for row in Cash.objects.order_by('pk').values(
            'pk', 'gateway_transaction_id', 'gateway_payment_intent_id', *READ).iterator():
        read += 1
        after = _clean(row, taken)
        moved = {field: value for field, value in after.items() if value != row[field]}
        if moved:
            Cash.objects.filter(pk=row['pk']).update(**moved)
            changed += 1
    if read:
        what = ', '.join(f'{name} {n}' for name, n in sorted(taken.items())) or 'nothing to take'
        print(f'  transactions.0082: {changed} of {read} cash rows held more of a card than is kept ({what})')


class Migration(migrations.Migration):

    dependencies = [('transactions', '0081_a_card_payment_is_card')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
