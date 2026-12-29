"""A manual journal entry balances or is not posted, and is corrected only by its exact opposite (Bill, 2026-12-28,
Q788: "Yes, balanced + reversal")."""
import importlib

import pytest
from django.apps import apps as django_apps

from apps.accounts.models import GlAccount, GlJournal
from apps.core.services import definition
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.core.services.delete import delete_record
from apps.core.services.verbs import run_command
from tests.test_a_posted_gl_row_is_locked import _posted, admin  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.fixture(autouse=True)
def roles(db):
    """What the employee roles may do, as a company's data has it (core 0080; the shipped bundles)."""
    importlib.import_module('apps.core.migrations.0080_employee_roles_do_their_job').forward(django_apps, None)
    definition.clear()
    yield
    definition.clear()


@pytest.fixture
def codes():
    return ['1000-cash', '6900-bank_fees', '4900-miscellaneous_income']


def _entry(actor, lines, memo='zz accrual'):
    return run_command(actor, 'journal_entry', 'gl_account', GlAccount.objects.order_by('pk').first().pk, {'lines': lines, 'memo': memo})


def _rows(entry):
    return list(GlJournal.objects.filter(ida=entry).order_by('pk'))


def _figures(rows):
    return [(r.account, r.debit or 0, r.credit or 0) for r in rows]


def test_a_balanced_entry_is_posted_and_its_reversal_is_the_exact_opposite(admin, codes):  # noqa: F811
    a, b, c = codes
    made = _entry(admin, [{'account': a, 'debit': '100.10'}, {'account': b, 'credit': 60}, {'account': c, 'credit': '40.10'}])
    rows = _rows(made['entry'])
    assert _figures(rows) == [(a, 100.10, 0), (b, 0, 60.0), (c, 0, 40.10)]
    assert {(r.source, r.source_model, r.note) for r in rows} == {('manual', 'manual', 'zz accrual')}
    assert len({r.source_id for r in rows}) == 1 and all(r.dt_journaled for r in rows)

    # Any of its rows reverses the whole entry.
    run_command(admin, 'reverse_entry', 'gl_journal', rows[1].pk, {'reason': 'zz entered twice'})
    opposite = list(GlJournal.objects.filter(source_model='manual_reversal', source_id=rows[0].source_id).order_by('pk'))
    assert _figures(opposite) == [(a, 0, 100.10), (b, 60.0, 0), (c, 40.10, 0)]
    assert [r.reversal_of for r in opposite] == [r.pk for r in rows]
    assert all('zz entered twice' in r.note for r in opposite) and _figures(_rows(made['entry']))[:3] == _figures(rows)
    assert 'zz entered twice' in GlJournal.objects.get(pk=rows[0].pk).comments['process'][-1]['mgs']
    for row in (rows[0], opposite[0]):
        with pytest.raises(Refused):
            run_command(admin, 'reverse_entry', 'gl_journal', row.pk, {'reason': 'again'})
    assert GlJournal.objects.filter(source_id=rows[0].source_id, source_model__startswith='manual').count() == 6


@pytest.mark.parametrize('lines, memo, code', [
    ([('a', 'debit', 10), ('b', 'credit', '9.99')], 'm', 'not_balanced'),
    ([('a', 'debit', 10), ('b', 'credit', 10)], '  ', 'memo_required'),
    ([('a', 'debit', 10), ('b', 'credit', 10)], 'm' * 256, 'memo_too_long'),
    ([('a', 'debit', 10)], 'm', 'lines_required'), ([], 'm', 'lines_required'),
    ([('a', 'debit', 10), ('zz-none', 'credit', 10)], 'm', 'account_unknown'),
    ([('a', 'debit', 10), ('b', 'debit', -10)], 'm', 'amount_invalid'),
    ([('a', 'debit', '1.005'), ('b', 'credit', '1.005')], 'm', 'amount_invalid'),
    ([('a', 'debit', 'NaN'), ('b', 'credit', 'NaN')], 'm', 'amount_invalid'),
    ([('a', 'debit', 0), ('b', 'credit', 0)], 'm', 'one_side_a_line'),
])
def test_what_is_not_an_entry_posts_nothing(admin, codes, lines, memo, code):  # noqa: F811
    named, before = dict(zip('abc', codes)), GlJournal.objects.count()
    with pytest.raises(Refused) as refused:
        _entry(admin, [{'account': named.get(account, account), side: amount} for account, side, amount in lines], memo)
    assert refused.value.code == code
    assert GlJournal.objects.count() == before


def test_it_is_never_edited_or_deleted(admin, codes):  # noqa: F811
    row = _rows(_entry(admin, [{'account': codes[0], 'debit': 5}, {'account': codes[1], 'credit': 5}])['entry'])[0]
    with pytest.raises(Refused, match='Reverse entry'):
        save_record(admin, {'id': row.pk, 'version': row.version, 'debit': 6}, model_key='gl_journal')
    with pytest.raises(Refused, match='Reverse entry'):
        delete_record(admin, 'gl_journal', row.pk, visible_only=False)


def test_a_records_entry_is_not_reversed_here(admin):  # noqa: F811
    _, row = _posted()
    with pytest.raises(Refused, match='unjournalize') as refused:
        run_command(admin, 'reverse_entry', 'gl_journal', row.pk, {'reason': 'x'})
    assert refused.value.code == 'not_a_manual_entry' and not GlJournal.objects.filter(reversal_of=row.pk).exists()


def test_accounting_posts_one_and_no_other_role_does(django_user_model, codes):
    def person(role):
        user = django_user_model.objects.create_user(email=f'zz-{role}@wc.test', password='x', username='', role=role)
        return Actor(user=user, kind='user')
    lines = [{'account': codes[0], 'debit': 5}, {'account': codes[1], 'credit': 5}]
    row = _rows(_entry(person('accounting'), lines)['entry'])[0]
    for role in ('sales', 'operations', 'customer'):
        actor = person(role)
        with pytest.raises(Refused):
            _entry(actor, lines)
        with pytest.raises(Refused):
            run_command(actor, 'reverse_entry', 'gl_journal', row.pk, {'reason': 'x'})
    assert GlJournal.objects.filter(source_model__startswith='manual').count() == 2


@pytest.mark.parametrize('account, why', [
    ('1100-accounts_receivable', "customers' ledgers"), ('2000-accounts_payable', "vendors' ledgers"),
    ('2230-small_stings_payable', "vendors' ledgers"),
    ('1110-other_receivables', "customers' ledgers")])
@pytest.mark.parametrize('side, other', [('debit', 'credit'), ('credit', 'debit')])
def test_an_account_whose_detail_is_kept_elsewhere_is_refused(admin, account, why, side, other):  # noqa: F811
    """Receivables and payables, and the receivables account a customer has of their own."""
    from apps.orgs.models import OrgBase
    if account.startswith('1110'):
        _entry(admin, [{'account': account, side: 5}, {'account': '1000-cash', other: 5}])        # no customer's: posted
        OrgBase.objects.create(company='ZZ Own Account', org_type='customer', gl_accounts={'ar': account})
    before = GlJournal.objects.count()
    with pytest.raises(Refused, match=why) as refused:
        _entry(admin, [{'account': '1000-cash', other: 5}, {'account': account, side: 5}])
    assert refused.value.code == 'control_account' and account in refused.value.message and GlJournal.objects.count() == before


@pytest.mark.parametrize('role', ['admin', 'accounting', 'superuser'])
@pytest.mark.parametrize('account', ['1200-inventory', '1210-work_in_process'])
def test_an_inventory_entry_is_allowed_said_and_listed_while_it_stands(admin, django_user_model, role, account):  # noqa: F811
    """Bill, Q844: "yes". The account is 25 and the stock is worth 0: +25.00, named, and the books are still in balance."""
    from apps.core.services.balance_checker import check_balances
    actor = admin if role == 'admin' else Actor(user=django_user_model.objects.create_user(
        email='zz-b@wc.test', password='x', username='', role=role, is_superuser=role == 'superuser', is_staff=True), kind='user')
    lines = [{'account': account, 'debit': 25}, {'account': '5310-inventory_cost_variance', 'credit': 25}]
    with pytest.raises(Refused) as refused:
        _entry(actor, lines, memo=' ')
    assert refused.value.code == 'memo_required'
    made = _entry(actor, lines, memo='zz appraised')
    assert f"{made['entry']} is a manual inventory value entry on {account}" in made['messages'][-1]
    rows = _rows(made['entry'])
    assert all(r.comments['process'][-1]['mgs'] == 'Manual inventory value entry: zz appraised' for r in rows)
    result = check_balances()
    [found] = result['findings']
    assert result['balanced'] and found['check'] == 'gl.manual_inventory_entry'
    assert f"{made['entry']} (+25.00)" in found['message'] and (found['have'], found['expect']) == (25, 0)
    GlJournal.objects.create(account='1200-inventory', debit=7, source='automation', source_model='zz', source_id=1, ida='ZZ-1')    # not typed: still a fault
    result = check_balances()
    assert not result['balanced'] and {f['check'] for f in result['findings']} >= {'gl.manual_inventory_entry', 'gl.inventory_vs_layers'}
    GlJournal.objects.filter(ida='ZZ-1').delete()
    run_command(actor, 'reverse_entry', 'gl_journal', rows[0].pk, {'reason': 'zz counted'})
    assert check_balances()['findings'] == []


def test_no_other_role_enters_inventory(django_user_model):
    for role in ('sales', 'operations', 'warehouse'):
        person = Actor(user=django_user_model.objects.create_user(email=f'zz-{role}@wc.test', password='x', username='', role=role, is_staff=True), kind='user')
        with pytest.raises(Refused):
            _entry(person, [{'account': '1200-inventory', 'debit': 5}, {'account': '1000-cash', 'credit': 5}])
    assert not GlJournal.objects.exists()
