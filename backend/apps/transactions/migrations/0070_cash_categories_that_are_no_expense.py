"""The cash category list says which of its categories name no expense: ``expense: false`` (Bill, 2026-12-20).

Cash paid to a customer posts to receivables, unless a person gave it an expense category. An entry
without the mark, and a word the list does not offer, is an expense. No cash and no journal row changes.
An entry that says already is left; so is an empty list.
"""
from django.db import migrations

NO_EXPENSE = ('standard', 'deposit', 'prepayment', 'refund', 'credit-memo', 'write-off')


def _set(apps, change):
    Setting = apps.get_model('core', 'Setting')
    for setting in Setting.objects.filter(purpose='wc:model', parent_model='cash'):
        lists = (setting.config or {}).get('selectlists') or {}
        offered = lists.get('category')
        if not isinstance(offered, list):
            continue                                    # the older {gl_map: ..} shape names only expenses
        changed = [change(option) for option in offered]
        if changed != offered:
            config = {**setting.config, 'selectlists': {**lists, 'category': changed}}
            Setting.objects.filter(pk=setting.pk).update(config=config)


def _mark(option):
    entry = option if isinstance(option, dict) else {'label': option, 'value': option}
    return {**entry, 'expense': False} if entry.get('value') in NO_EXPENSE and 'expense' not in entry else option


def _unmark(option):
    if isinstance(option, dict) and option.get('value') in NO_EXPENSE and option.get('expense') is False:
        return {key: value for key, value in option.items() if key != 'expense'}
    return option


class Migration(migrations.Migration):

    dependencies = [('transactions', '0069_cash_prepayment_category')]

    operations = [migrations.RunPython(lambda apps, _: _set(apps, _mark), lambda apps, _: _set(apps, _unmark))]
