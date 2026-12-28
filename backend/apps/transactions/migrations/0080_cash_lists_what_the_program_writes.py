"""An installation already running lists the cash values the program itself writes or offers (Bill, 2026-12-27):
those of a card payment (Q757), and the methods small-balance, manual, fx-gain and fx-loss (Q770). The
shipped definition got them, and an upgrade does not load that definition again, so a save of one was
refused there. A card payment is `card`: credit-card, the older name for it, leaves the lists (Q775, "card
only, now"). No column changes.

As 0069 does for the category: every cash definition (Setting wc:model, parent_model cash) gets the values
its list does not have, at the end. What the company has stays, in its order and with its labels, a value
listed twice included, credit-card excepted (below). A list that is missing or empty is left, and a
database with no cash definition gets none made: the init file brings them. A second run finds nothing to add.

credit-card goes from every list the definition holds for the method. Where card is listed too, the entry is dropped
and its label with it, also a label the company wrote; card keeps the label it has. Where card is not listed, the first
credit-card entry becomes card in its place, with the company's own label if it has one (a shipped label becomes
card), and any further credit-card entry is dropped with its label.
The records that hold credit-card are moved by 0081.

Frozen: the values are literals here, as they were in init-bundle.json on this day. Backwards nothing goes:
a cash may hold one of them.
"""
from django.db import migrations

ADDED = {
    'purpose': ('connection-payservice', 'payment'),
    'method': ('card', 'small-balance', 'manual', 'fx-gain', 'fx-loss'),
    'status': ('processing', 'failed', 'refunded', 'partially-refunded'),
}


def _value(option):
    return option.get('value') if isinstance(option, dict) else option


def _with(offered, values):
    if not isinstance(offered, list) or not offered:
        return offered
    have = list(map(_value, offered))
    return [*offered, *({'label': v, 'value': v} for v in values if v not in have)]


def one_card(offered):
    """A list of methods with card alone. 0081 uses it for the lists a report holds."""
    values = list(map(_value, offered)) if isinstance(offered, list) else []
    if 'credit-card' not in values:
        return offered
    out, has_card = [], 'card' in values
    for option in offered:
        if _value(option) != 'credit-card':
            out.append(option)
        elif not has_card:
            has_card = True
            if isinstance(option, dict):
                theirs = option.get('label') not in (None, '', 'Credit Card', 'credit-card')
                option = {**option, 'value': 'card', 'label': option['label'] if theirs else 'card'}
            out.append(option if isinstance(option, dict) else 'card')
    return out


def _one_card_in(node):
    """The definition with every list it holds for the method so: selectlists, behaviors, a layout's options."""
    if isinstance(node, list):
        return [_one_card_in(entry) for entry in node]
    if not isinstance(node, dict):
        return node
    out = {key: _one_card_in(value) for key, value in node.items()}
    if isinstance(out.get('selectlists'), dict) and 'method' in out['selectlists']:
        out['selectlists']['method'] = one_card(out['selectlists']['method'])
    method = out['behaviors'].get('method') if isinstance(out.get('behaviors'), dict) else None
    for held in (method, out if out.get('field') == 'method' else None):
        if isinstance(held, dict) and 'options' in held:
            held['options'] = one_card(held['options'])
    return out


def forward(apps, schema_editor):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='cash'):
        config = _one_card_in(setting.config)
        lists = config.get('selectlists') if isinstance(config, dict) else None
        if isinstance(lists, dict):
            config['selectlists'] = {field: _with(offered, ADDED.get(field, ())) for field, offered in lists.items()}
        if config != setting.config:
            Setting.objects.filter(pk=setting.pk).update(config=config)


class Migration(migrations.Migration):

    dependencies = [('transactions', '0079_packed_goods_are_packages')]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
