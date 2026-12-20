"""A refund with nothing returned has its own account and its own cash category (Bill, 2026-12-20, Q431:
"It own account supports better awareness of count and amount of refunds").

Only what is missing is added: an account, a category or a label the company has is left as it is. The
account takes the first free number from 6570. A database with no chart yet gets it from the chart file.
The label "Refund", when nobody changed it, becomes one a person can tell from the new one. No cash and
no journal row changes.
"""
from django.db import migrations

from apps.core.services.comment_stamp import append_comment

VALUE, LABEL = 'refund-expense', 'Refund, nothing returned'
OLD, NEW = 'Refund', 'Refund against a credit memo'
NAME = 'refunds_nothing_returned'
USE = ("Money paid back to a customer when nothing comes back and there is no credit memo: a check written as "
       "goodwill or to settle a complaint. Cash with the category 'Refund, nothing returned' debits it. Goods that do "
       "come back go on a credit memo (4910-sales_returns). Its own account so the count and amount of refunds are "
       "seen; your accountant may take it off sales.")


def _account(GlAccount):
    """The ida of the account, made when the chart has none."""
    held = GlAccount.objects.filter(ida__endswith=f'-{NAME}').order_by('ida').first()
    if held:
        return held.ida
    if not GlAccount.objects.exists():
        return f'6570-{NAME}'
    number = next(n for n in range(6570, 7000) if not GlAccount.objects.filter(ida__startswith=f'{n}-').exists())
    account = GlAccount(ida=f'{number}-{NAME}', name='Refunds, Nothing Returned', type='expense',
                        category='operating-expenses', used_for='expense', is_active=True)
    append_comment(account, 'process', USE, source='transactions 0071', key='account_use')
    account.save()
    return account.ida


def _lists(apps):
    for setting in apps.get_model('core', 'Setting').objects.filter(purpose='wc:model', parent_model='cash'):
        lists = (setting.config or {}).get('selectlists') or {}
        yield setting, lists, lists.get('category') or []


def _store(setting, lists, category):
    type(setting).objects.filter(pk=setting.pk).update(
        config={**setting.config, 'selectlists': {**lists, 'category': category}})


def _value(option):
    return option.get('value') if isinstance(option, dict) else option


def _relabel(option, was, now):
    return {**option, 'label': now} if isinstance(option, dict) and (option.get('value'), option.get('label')) == (
        'refund', was) else option


def forward(apps, schema_editor):
    ida = _account(apps.get_model('accounts', 'GlAccount'))
    entry = {'label': LABEL, 'value': VALUE, 'expense': True, 'gl_account': ida}
    for setting, lists, category in _lists(apps):
        if VALUE in map(_value, category):
            continue
        category = [_relabel(o, OLD, NEW) for o in category]
        at = [_value(o) for o in category].index('refund') + 1 if 'refund' in map(_value, category) else len(category)
        _store(setting, lists, [*category[:at], entry, *category[at:]])


def back(apps, schema_editor):
    """The category and the label go back. The account stays: cash may have posted to it."""
    for setting, lists, category in _lists(apps):
        _store(setting, lists, [_relabel(o, NEW, OLD) for o in category if _value(o) != VALUE])


class Migration(migrations.Migration):

    dependencies = [
        ('transactions', '0070_cash_categories_that_are_no_expense'),
        ('accounts', '0023_value_hyphens_choices'),
    ]

    operations = [migrations.RunPython(forward, back)]
