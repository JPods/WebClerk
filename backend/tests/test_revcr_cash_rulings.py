"""Review probes for fix/cash-rulings. Each prints what happened (-s); few assert."""
import importlib
from datetime import timedelta
from decimal import Decimal

import pytest
import requests
from django.apps import apps as django_apps
from django.utils import timezone

from apps.accounts.models import GlAccount, GlJournal, Ledger
from apps.accounts.services.journalize import journalize_cash
from apps.core.models.pending import Pending
from apps.core.services import access, definition, verbs
from apps.core.services.balance_checker import check_balances
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.transactions.models import Cash, Invoice
from tests.test_a_card_payment_goes_through_the_door import J, _card_cash, card_token, dual_pricing  # noqa: F401
from tests.test_a_posted_gl_row_is_locked import admin  # noqa: F401
from tests.test_cash_commands import _balance, _pay, _payservice_cash, _refund_answer, _spreedly, gateway, invoice  # noqa: F401
from tests.utils import sign_in

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]
SYS = Actor.system()


@pytest.fixture(autouse=True)
def roles(db):
    importlib.import_module('apps.core.migrations.0080_employee_roles_do_their_job').forward(django_apps, None)
    definition.clear()
    yield
    definition.clear()


def say(*a):
    print('REVCR', *a)


def je(actor, lines, memo='zz'):
    return run_command(actor, 'journal_entry', 'gl_account', GlAccount.objects.order_by('pk').first().pk, {'lines': lines, 'memo': memo})


def tryit(name, does):
    try:
        r = does()
        say(name, 'OK', r)
        return r
    except Refused as e:
        say(name, 'REFUSED', e.status, e.code, str(e.message)[:200])
    except Exception as e:  # noqa: BLE001
        say(name, 'ERROR', type(e).__name__, str(e)[:200])


def books(cash=None):
    r = check_balances(scope=('cash', 'pending', 'gl'))
    say('check_balances', r['balanced'], r['counts'], [f['message'] for f in r['findings']][:5])
    if cash:
        cash.refresh_from_db()
        say(f'cash status={cash.status} amount={cash.amount} fee={cash.fee_amount} available={cash.available}')
        say('gl', [(g.source_model, g.account, g.debit, g.credit) for g in GlJournal.objects.filter(source_id=cash.pk, source_model__startswith='cash').order_by('pk')])
        say('ledger', list(Ledger.objects.filter(model_name='cash', parent_id=cash.pk).values_list('value_available', flat=True)))
        if cash.invoice_id:
            t = Invoice.objects.get(pk=cash.invoice_id).totals
            say('invoice', {k: t.get(k) for k in ('total', 'received', 'balance')},
                list(Ledger.objects.filter(model_name='invoice', parent_id=cash.invoice_id).values_list('value_available', flat=True)))


def test_surcharge_posting(invoice, gateway, dual_pricing, django_capture_on_commit_callbacks):  # noqa: F811
    from apps.core.models import Setting
    Setting.objects.filter(purpose='wc:dual_pricing').update(config={'enabled': True, 'card_rate': 3, 'apply_before_tax': False})
    cash = _payservice_cash(invoice)
    with django_capture_on_commit_callbacks(execute=True):
        verbs.run(SYS, 'pay', 'cash', {'id': cash.pk, 'payment_method_token': 'pm-1', 'amount': '100.00', 'charged': 103})
    books(cash)
    say('journalize', tryit('journalize', lambda: run_command(SYS, 'journalize', 'cash', cash.pk, {})))
    books(cash)
    rows = GlJournal.objects.filter(source_model='cash', source_id=cash.pk)
    d, c = sum(r.debit or 0 for r in rows), sum(r.credit or 0 for r in rows)
    say('DEBITS', d, 'CREDITS', c)
    # the surcharge left as available: can it pay another invoice?
    other = Invoice.objects.create(customer_id=invoice.customer_id, status='open', totals={'total': 50.0, 'received': 0.0, 'balance': 50.0})
    from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
    tryit('apply surcharge to another invoice', lambda: apply_cash_to_invoice(cash.pk, other.pk, cash.available))
    assert d == c, f'unbalanced {d} {c}'


def test_partial_refund_with_surcharge(invoice, gateway, dual_pricing, django_capture_on_commit_callbacks):  # noqa: F811
    cash = _payservice_cash(invoice)
    with django_capture_on_commit_callbacks(execute=True):
        verbs.run(SYS, 'pay', 'cash', {'id': cash.pk, 'payment_method_token': 'pm-1', 'amount': '100.00', 'charged': 103.5})
    _refund_answer(cash, django_capture_on_commit_callbacks, amount_cents=5000, money_cents=4831, surcharge_cents=169)
    say('after refund of 50.00 of 103.50')
    books(cash)


@pytest.mark.parametrize('posted', [False, True])
@pytest.mark.parametrize('outcome', ['refunded', 'not-refunded'])
def test_settle_and_the_books(invoice, gateway, monkeypatch, django_capture_on_commit_callbacks, posted, outcome):  # noqa: F811
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    if posted:
        run_command(SYS, 'journalize', 'cash', cash.pk, {})
    _spreedly(monkeypatch, {'void': requests.Timeout('none')})
    _refund_answer(cash, django_capture_on_commit_callbacks)
    say('---- posted', posted, 'settle', outcome)
    books(cash)
    tryit('settle', lambda: run_command(SYS, 'settle_refund', 'cash', cash.pk, {'outcome': outcome}))
    books(cash)
    say('pendings', [(p.changes.get('amount'), p.changes.get('reverses'), p.changes.get('state')) for p in Pending.objects.filter(changes__cash_id=cash.pk).order_by('pk')])
    tryit('settle again', lambda: run_command(SYS, 'settle_refund', 'cash', cash.pk, {'outcome': outcome}))


def test_unapply_while_refund_unknown_then_settle(invoice, gateway, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    _spreedly(monkeypatch, {'void': requests.Timeout('none')})
    _refund_answer(cash, django_capture_on_commit_callbacks)
    app = Pending.objects.get(changes__cash_id=cash.pk)
    tryit('unapply', lambda: run_command(SYS, 'unapply', 'cash', cash.pk, {'application': app.pk, 'reason': 'zz'}))
    books(cash)
    tryit('settle', lambda: run_command(SYS, 'settle_refund', 'cash', cash.pk, {'outcome': 'refunded'}))
    books(cash)


def test_apply_unapply_reapply_on_posted(invoice, admin):  # noqa: F811
    from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
    cash = Cash.objects.create(customer_id=invoice.customer_id, invoice_id=invoice.pk, amount=Decimal('60'), available=Decimal('60'),
                               method='check', status='complete', purpose='payment')
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=1)
    apply_cash_to_invoice(cash.pk, invoice.pk, Decimal('60'))
    say(tryit('journalize', lambda: run_command(admin, 'journalize', 'cash', cash.pk, {})))
    for n in range(2):
        rows = run_command(admin, 'applied', 'invoice', invoice.pk, {})['applications']
        tryit('unapply', lambda: run_command(admin, 'unapply', 'invoice', invoice.pk, {'application': rows[0]['application'], 'reason': f'zz why {n}'}))
        books(cash)
        apply_cash_to_invoice(cash.pk, invoice.pk, Decimal('60'))
        books(cash)
    say('cash notes', [c['mgs'] for c in cash.comments['process']][-4:])
    p = Pending.objects.filter(changes__cash_id=cash.pk, changes__reverses__isnull=False).first()
    say('by', p.changes.get('acted_by') == admin.user.pk, p.changes.get('reason'))


def test_journal_entry_edges(admin):  # noqa: F811
    from apps.accounts.services.chart import role_account
    ar, ap, inv, bank = (role_account(r) for r in ('accounts_receivable', 'accounts_payable', 'inventory', 'undeposited_funds'))
    books()
    for code in (ar, ap, inv):
        with pytest.raises(Refused) as refused:
            je(admin, [{'account': code, 'debit': 10}, {'account': bank, 'credit': 10}])
        assert refused.value.code == 'control_account'
    ap = role_account('other_income')          # the probes below only need a second account
    tryit('same account both sides', lambda: je(admin, [{'account': bank, 'debit': 10}, {'account': bank, 'credit': 10}]))
    tryit('300 rows of .01', lambda: je(admin, [{'account': bank, 'debit': '0.01'}] * 300 + [{'account': ap, 'credit': 3}])['created'])
    big = '90071992547409.93'
    made = tryit('large', lambda: je(admin, [{'account': bank, 'debit': '12345678901234567.89'}, {'account': ap, 'credit': '12345678901234567.00'}, {'account': ap, 'credit': '0.89'}]))
    if made:
        rows = GlJournal.objects.filter(ida=made['entry'])
        say('large stored', [(Decimal(r.debit or 0), Decimal(r.credit or 0)) for r in rows])
    tryit('inf', lambda: je(admin, [{'account': bank, 'debit': 'Infinity'}, {'account': ap, 'credit': 'Infinity'}]))
    tryit('zero row', lambda: je(admin, [{'account': bank, 'debit': 1}, {'account': ap, 'credit': 1}, {'account': ap, 'credit': 0}]))
    tryit('account not text', lambda: je(admin, [{'account': [1], 'debit': 1}, {'account': ap, 'credit': 1}]))
    tryit('dt asked', lambda: run_command(admin, 'journal_entry', 'gl_account', GlAccount.objects.first().pk, {
        'memo': 'm', 'dt_document': 1, 'date': '2020-01-01', 'lines': [{'account': bank, 'debit': 1}, {'account': ap, 'credit': 1}]}))
    GlAccount.objects.filter(ida=ap).update(is_active=False)
    tryit('inactive', lambda: je(admin, [{'account': bank, 'debit': 1}, {'account': ap, 'credit': 1}]))
    row = GlJournal.objects.filter(source_model='manual', account=ap).first()
    tryit('reverse an entry whose account has since been switched off', lambda: run_command(admin, 'reverse_entry', 'gl_journal', row.pk, {'reason': 'r'}))
    GlAccount.objects.filter(ida=ap).update(is_active=True)
    row = GlJournal.objects.filter(source_model='manual').first()
    note = row.comments['process'][-1]
    say('row note', {k: v for k, v in note.items() if k != 'email'})
    say('admin pk', admin.user.pk)


def test_closed_period(admin):  # noqa: F811
    from apps.accounts.services import period_close
    from apps.accounts.services.chart import role_account
    bank, other = role_account('undeposited_funds'), role_account('other_income')
    made = je(admin, [{'account': bank, 'debit': 5}, {'account': other, 'credit': 5}])
    rows = GlJournal.objects.filter(ida=made['entry'])
    old = int((timezone.now() - timedelta(days=60)).timestamp() * 1000)
    rows.update(dt_document=old)
    end = (timezone.now() - timedelta(days=1)).date().isoformat()
    tryit('close', lambda: str(period_close.close_period(end, 'zz', proceed=True))[:200])
    out = tryit('reverse after its period closed', lambda: run_command(admin, 'reverse_entry', 'gl_journal', rows.first().pk, {'reason': 'late'}))
    say('dates after close', [(r.source_model, r.dt_document > period_close.closed_through()) for r in GlJournal.objects.filter(ida=made['entry']).order_by('pk')], out and out['messages'])


def test_every_role(django_user_model, invoice):  # noqa: F811
    from apps.accounts.services.chart import role_account
    from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
    bank, other = role_account('undeposited_funds'), role_account('other_income')
    Invoice.objects.filter(pk=invoice.pk).update(security_level=access.NEW_RECORD_LEVEL)
    for role in access.ROLES:
        user = django_user_model.objects.create_user(email=f'zz-{role}@wc.test', password='x', username='', role=role, is_superuser=role == 'superuser')
        actor = Actor(user=user, kind='user')
        cash = Cash.objects.create(customer_id=invoice.customer_id, amount=Decimal('5'), available=Decimal('5'), method='check',
                                   status='complete', purpose='payment', security_level=access.NEW_RECORD_LEVEL)
        apply_cash_to_invoice(cash.pk, invoice.pk, Decimal('5'))
        app = Pending.objects.get(changes__cash_id=cash.pk)
        got = []
        for name, does in (('entry', lambda: je(actor, [{'account': bank, 'debit': 5}, {'account': other, 'credit': 5}])),
                           ('unapply', lambda: run_command(actor, 'unapply', 'cash', cash.pk, {'application': app.pk, 'reason': 'r'})),
                           ('settle', lambda: run_command(actor, 'settle_refund', 'cash', cash.pk, {'outcome': 'refunded'}))):
            try:
                does()
                got.append(f'{name}:ran')
            except Refused as e:
                got.append(f'{name}:{e.status}:{e.code}')
        say('ROLE', role, got)


def test_a_customer_sees_the_surcharge(client, django_user_model, invoice, gateway, dual_pricing, django_capture_on_commit_callbacks):  # noqa: F811
    from tests import test_a_card_payment_goes_through_the_door as t
    Invoice.objects.filter(pk=invoice.pk).update(security_level=2)
    user = django_user_model.objects.create_user(email='zz-cust@wc.test', password='x', username='', role='customer')
    user.customer_id = invoice.customer_id
    try:
        user.save()
        user.refs = {**(user.refs or {}), 'links': {'customer': [{'id': invoice.customer_id}]}}
        user.save()
    except Exception as e:  # noqa: BLE001
        say('user', e)
    sign_in(client, user)
    made = client.post('/wcapi/cash/', {}, content_type=J)
    say('new', made.status_code, made.content[:200])
    cash_id = made.json()['data']['id']
    put = client.put(f'/wcapi/cash/{cash_id}/', {'purpose': 'connection-payservice', 'invoice_id': invoice.pk, 'method': 'card'}, content_type=J)
    say('put', put.status_code, put.content[:300])
    body = {'invoice_id': invoice.pk, 'amount': '40.00', 'payment_method_token': card_token()}
    seen = client.post(f'/wcapi/cash/{cash_id}/charge_preview/', body, content_type=J)
    say('preview', seen.status_code, seen.content[:500])
    paid = t._pay(client, django_capture_on_commit_callbacks, cash_id, body)
    say('pay unseen', paid.status_code, paid.content[:600])


def test_a_second_charge_while_the_first_is_unknown(invoice, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    calls = _spreedly(monkeypatch, {'purchase': requests.Timeout('none')})
    first = _payservice_cash(invoice)
    _pay(first, django_capture_on_commit_callbacks)
    second = _payservice_cash(invoice)
    with pytest.raises(Refused) as refused:
        _pay(second, django_capture_on_commit_callbacks)
    assert refused.value.code == 'charge_unsettled' and calls == ['purchase']
    first.refresh_from_db()
    say('calls', calls, first.status, 'comments', (first.comments or {}).get('process'))
    run_command(SYS, 'settle_charge', 'cash', first.pk, {'outcome': 'not-charged'})


def test_card_number_typed_as_reference(client, django_user_model, invoice, gateway, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    _spreedly(monkeypatch, {'void': requests.Timeout('none')})
    _refund_answer(cash, django_capture_on_commit_callbacks)
    Cash.objects.filter(pk=cash.pk).update(security_level=access.NEW_RECORD_LEVEL)
    sign_in(client, django_user_model.objects.create_user(email='zz-acc@wc.test', password='x', username='', role='accounting'))
    got = client.get(f'/wcapi/cash/{cash.pk}/')
    rec = got.json()['data']
    assert rec['record']['status'] == 'refund-unknown'
    r = client.post(f'/wcapi/cash/{cash.pk}/settle_refund/', {'outcome': 'refunded', 'reference': '4111 1111 1111 1111'}, content_type=J)
    cash.refresh_from_db()
    say('PAN reference', r.status_code, r.content[:250], 'STORED' if '4111 1111' in str(cash.metadata) + str(cash.comments) else 'not stored')
    assert r.status_code == 400 and '4111 1111' not in str(cash.metadata) + str(cash.comments)


def test_junk_amounts(invoice, gateway):  # noqa: F811
    for amount in ('NaN', 'abc', '1e400', True, [5]):
        cash = _payservice_cash(invoice)
        tryit(f'preview {amount!r}', lambda: run_command(SYS, 'charge_preview', 'cash', cash.pk, {'payment_method_token': 'pm', 'amount': amount}))


def test_journalize_after_a_refund(invoice, gateway, django_capture_on_commit_callbacks):  # noqa: F811
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    _refund_answer(cash, django_capture_on_commit_callbacks)
    tryit('journalize a fully refunded cash', lambda: run_command(SYS, 'journalize', 'cash', cash.pk, {}))
    books(cash)


def test_unapply_on_a_hand_locked_invoice(invoice, admin):  # noqa: F811
    from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
    cash = Cash.objects.create(customer_id=invoice.customer_id, amount=Decimal('60'), available=Decimal('60'),
                               method='check', status='complete', purpose='payment')
    app = apply_cash_to_invoice(cash.pk, invoice.pk, Decimal('60'))['pending_id']
    run_command(admin, 'lock', 'invoice', invoice.pk, {'reason': 'zz'})
    for name, model, pk, body in (('applied', 'invoice', invoice.pk, {}), ('unapply', 'invoice', invoice.pk, {'application': app, 'reason': 'r'}),
                                  ('unapply', 'cash', cash.pk, {'application': app, 'reason': 'r'})):
        with pytest.raises(Refused) as refused:
            run_command(admin, name, model, pk, body)
        assert refused.value.code == 'document_locked', (name, model)
