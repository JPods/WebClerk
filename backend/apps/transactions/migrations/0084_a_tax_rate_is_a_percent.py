"""Every stored tax rate is a percent: 7.25 is 7.25% and 1 is 1% (Bill, 2026-12-24, Q556: "every rate is read as
a percent, and the rates already stored are converted once").

Until this release a rate of 1 or less was read as a fraction and a rate above 1 as a percent. So a stored rate of 1
or less is written as the percent it was charged as (0.0725 becomes 7.25), and one above 1 is one already. **No
document's tax or total changes**, a journalized one's included: the figure it was charged at is only said in one unit.

Where: a tax jurisdiction's three rates; on a document and on a line the rates in finance, tax and cost, the rate a
line's totals name, and the rates in the tax audit trail (metadata.tax_decisions).

A record that was changed keeps what each rate was in metadata.tax_rate_was, and one that carries that key is passed
over, so a second run changes nothing. (Not to be run by hand months later: a rate of 0.5 typed since then is 0.5%,
and nothing on the record would say so.) A rate of 1 that a person meant as 1% was charged as 100% and is stored here
as 100: which was meant is not guessed. Rates above 20% are listed, and `report_money_to_check` lists them at any
time. Backwards nothing goes.
"""
from decimal import ROUND_HALF_UP, Decimal

from django.db import migrations
from django.db.models import F

RATES = {'finance': ('sales_tax_rate', 'cost_tax_rate', 'tax_on_shipping_rate'),
         'tax': ('sales_rate', 'cost_rate', 'shipping'), 'cost': ('tax_rate',), 'totals': ('tax_rate',)}
WAS = 'tax_rate_was'
UNLIKELY = 20       # percent; no sales tax is this high, so a rate above it was probably typed in the other unit


def percent(rate):
    """The percent a stored rate was charged as, or None when it is one already (or is no rate)."""
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not 0 < rate <= 1:
        return None
    # The engine read a rate to 6 places before it multiplied; said the same way, no cent moves.
    return float(Decimal(str(rate)).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP) * 100)


def _next_version(model):
    """The version moves on, so a form opened before the release is refused when it saves the fraction back."""
    return {'version': F('version') + 1} if any(f.name == 'version' for f in model._meta.concrete_fields) else {}


def _keys(envelope, keys, path, was):
    """The envelope with those of its keys that are fractions said as percents; ``was`` gathers what each was."""
    if not isinstance(envelope, dict):
        return envelope
    out = dict(envelope)
    for key in keys:
        new = percent(out.get(key))
        if new is not None:
            was[f'{path}.{key}'] = out[key]
            out[key] = new
    return out


def _trail(metadata, was):
    trail = metadata.get('tax_decisions')
    if not isinstance(trail, dict):
        return metadata
    trail = _keys(trail, ('header_rate',), 'tax_decisions', was)
    if isinstance(trail.get('lines'), list):
        trail['lines'] = [_keys(line, ('rate',), f'tax_decisions.lines[{i}]', was)
                          for i, line in enumerate(trail['lines'])]
    return {**metadata, 'tax_decisions': trail}


def _documents(model):
    names = {f.name for f in model._meta.concrete_fields}
    held = [name for name in RATES if name in names]
    if 'tax' not in names and 'finance' not in names:
        return 0, []
    changed, unlikely, parents = 0, [], set()
    parent = model._meta.model_name.removesuffix('line')         # orderline -> order; a document is its own name
    is_line = parent != model._meta.model_name and parent in names
    for row in model.objects.values('pk', 'metadata', *(['ida'] if 'ida' in names else []), *held,
                                    *([f'{parent}_id'] if is_line else [])).iterator():
        metadata = row['metadata'] if isinstance(row['metadata'], dict) else {}
        if WAS in metadata:
            continue
        was = {}
        new = {name: _keys(row[name], RATES[name], name, was) for name in held}
        new['metadata'] = _trail(metadata, was)
        if not was:
            continue
        new['metadata'] = {**new['metadata'], WAS: was}
        model.objects.filter(pk=row['pk']).update(**new, **_next_version(model))
        changed += 1
        if is_line:
            parents.add(row[f'{parent}_id'])
        if any(percent(rate) > UNLIKELY for rate in was.values()):
            unlikely.append(f"{model._meta.model_name} {row.get('ida') or row['pk']}")
    if parents:                          # the form saves a document's lines under the document's version
        document = model._meta.get_field(parent).related_model
        document.objects.filter(pk__in=parents).update(**_next_version(document))
    return changed, unlikely


def _jurisdictions(TaxJurisdiction):
    fields = ('tax_rate_sales', 'tax_rate_cost', 'tax_rate_on_shipping')
    changed, unlikely = 0, []
    for row in TaxJurisdiction.objects.values('pk', 'tax_jurisdiction', 'metadata', *fields):
        metadata = row['metadata'] if isinstance(row['metadata'], dict) else {}
        new = {f: percent(row[f]) for f in fields if percent(row[f]) is not None}
        if WAS in metadata or not new:
            continue
        TaxJurisdiction.objects.filter(pk=row['pk']).update(
            metadata={**metadata, WAS: {f: row[f] for f in new}}, **new, **_next_version(TaxJurisdiction))
        changed += 1
        if max(new.values()) > UNLIKELY:
            unlikely.append(f"tax jurisdiction {row['tax_jurisdiction'] or row['pk']}")
    return changed, unlikely


def to_percents(apps, schema_editor):
    changed, unlikely = _jurisdictions(apps.get_model('accounts', 'TaxJurisdiction'))
    told = [f'{changed} tax jurisdictions']
    for model in apps.get_app_config('transactions').get_models():
        count, high = _documents(model)
        unlikely += high
        if count:
            told.append(f'{count} {model._meta.model_name}')
    print(f"\n  tax rates said as percents: {', '.join(told)}")
    if unlikely:
        print(f"  charged above {UNLIKELY}%, please check: {', '.join(unlikely)}")


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0028_installed_rows_can_be_read'),
        ('transactions', '0083_the_token_rule_says_what_is_kept'),
    ]

    operations = [migrations.RunPython(to_percents, migrations.RunPython.noop)]
