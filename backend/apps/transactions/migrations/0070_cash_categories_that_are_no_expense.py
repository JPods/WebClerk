"""The cash category list says which of its categories name no expense: ``expense: false`` (Bill, 2026-12-20).

Cash paid to a customer posts to receivables, unless a person gave it an expense category. An entry
without the mark, and a word the list does not offer, is an expense; so a copy whose list says nothing
would post "refund" as an expense. Here

- a list is kept, and its entries that name no expense are marked; an entry that says already is left;
- an empty or missing list becomes the shipped one;
- the older {gl_map: {category: account}} becomes the shipped list and the mapped categories, each with
  its gl_account;
- a word this copy's cash uses that is on no list joins it, so no list starts to refuse it.

Any other shape stops the migration and says what to fix. No cash and no journal row changes. Backwards
only the marks go: what was filled in stays.
"""
from django.db import migrations

NO_EXPENSE = {'standard': 'Standard', 'deposit': 'Deposit', 'prepayment': 'Prepayment', 'refund': 'Refund',
              'credit-memo': 'Credit Memo', 'write-off': 'Write-off'}
WANTED = ('Make config.selectlists.category a list of {"label", "value"} entries, or empty it, and migrate '
          'again. Nothing was changed.')


def _definitions(apps):
    return apps.get_model('core', 'Setting').objects.filter(purpose='wc:model', parent_model='cash')


def _store(setting, category):
    lists = (setting.config or {}).get('selectlists') or {}
    if category != lists.get('category'):
        type(setting).objects.filter(pk=setting.pk).update(
            config={**(setting.config or {}), 'selectlists': {**lists, 'category': category}})


def _entry(value, **more):
    return {'label': NO_EXPENSE.get(value, value), 'value': value, **({'expense': False} if value in NO_EXPENSE else {}), **more}


def _as_list(stored, where):
    """The stored list, or what the older shapes become. ValueError on any other."""
    if not stored:
        return [_entry(value) for value in NO_EXPENSE]
    if isinstance(stored, dict) and set(stored) == {'gl_map'} and isinstance(stored['gl_map'], dict):
        accounts = stored['gl_map']
        return [_entry(value, **({'gl_account': accounts[value]} if accounts.get(value) else {}))
                for value in [*NO_EXPENSE, *(v for v in accounts if v not in NO_EXPENSE)]]
    if not isinstance(stored, list) or not all(
            isinstance(o, str) or isinstance(o, dict) and o.get('value') not in (None, '') for o in stored):
        raise ValueError(f'The cash category list in {where} has a shape this migration does not know: '
                         f'{str(stored)[:200]}. {WANTED}')
    return stored


def _mark(option):
    entry = option if isinstance(option, dict) else {'label': option, 'value': option}
    return {**entry, 'expense': False} if entry['value'] in NO_EXPENSE and 'expense' not in entry else option


def forward(apps, schema_editor):
    used = list(apps.get_model('transactions', 'Cash').objects.exclude(category__isnull=True).exclude(category='')
                .order_by('category').values_list('category', flat=True).distinct())
    definitions = list(_definitions(apps))
    if used and not definitions:
        raise ValueError('Cash has categories here and no model definition (Setting wc:model, parent_model cash) '
                         'to say which are expenses. Make it with manage.py seed_model_definitions, then migrate '
                         'again. Nothing was changed.')
    for setting in definitions:
        lists = (setting.config or {}).get('selectlists') or {}
        listed = [_mark(o) for o in _as_list(lists.get('category'), f'Setting {setting.pk}')]
        offered = {o['value'] if isinstance(o, dict) else o for o in listed}
        _store(setting, [*listed, *(_entry(value) for value in used if value not in offered)])


def back(apps, schema_editor):
    for setting in _definitions(apps):
        listed = ((setting.config or {}).get('selectlists') or {}).get('category') or []
        _store(setting, [{k: v for k, v in o.items() if k != 'expense'}
                         if isinstance(o, dict) and o.get('value') in NO_EXPENSE and o.get('expense') is False else o
                         for o in listed])


class Migration(migrations.Migration):

    dependencies = [('transactions', '0069_cash_prepayment_category')]

    operations = [migrations.RunPython(forward, back)]
