"""After a card charge whose outcome is unknown no other card payment of that invoice is taken, from that Cash or
another, until accounting or an admin records what the processor shows (audit M3: Q789's rule for refunds, for charges).
What a crash leaves is a status, so accounting reads it on its list."""
import importlib
from datetime import timedelta
from decimal import Decimal

import pytest
import requests
from django.apps import apps as django_apps
from django.utils import timezone

from apps.core.services import access, definition, verbs
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.transactions.models import Cash, Invoice
from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
from tests.test_cash_commands import (_applications, _balance, _pay, _payservice_cash, _refund_answer, _spreedly,  # noqa: F401
                                      gateway, invoice)
from tests.utils import sign_in

pytestmark = pytest.mark.django_db
SYS = Actor.system()
YES = (200, {'transaction': {'token': 'txn-new', 'succeeded': True, 'state': 'succeeded'}})
UNCLEAR = (200, {'transaction': {'token': 'txn-unclear', 'succeeded': False, 'state': 'gateway_processing_result_unknown'}})


@pytest.fixture
def unknown(invoice, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    calls = _spreedly(monkeypatch, {'purchase': requests.Timeout('none')})
    cash = _payservice_cash(invoice)
    answer = _pay(cash, django_capture_on_commit_callbacks)
    cash.refresh_from_db()
    assert calls == ['purchase'] and cash.status == 'charge-unknown'
    return cash, calls, answer


def settle(cash, actor=SYS, **said):
    return run_command(actor, 'settle_charge', 'cash', cash.pk, said)


def test_the_payer_and_the_record_are_told_and_nothing_reads_as_money(unknown, invoice):  # noqa: F811
    cash, _, _ = unknown
    said = cash.comments['process'][-1]['mgs']
    assert 'may have been charged' in said and f'wc3-{cash.pk}' in said and 'Settle charge' in said
    assert (cash.amount, cash.available, cash.holds_money) == (Decimal('0'), Decimal('0'), False)
    assert _balance(invoice) == Decimal('100') and not _applications(cash).exists()


@pytest.mark.parametrize('in_flight', [False, True])
def test_no_second_charge_of_the_invoice_is_taken_from_any_cash(
        invoice, monkeypatch, django_capture_on_commit_callbacks, in_flight):  # noqa: F811
    calls = _spreedly(monkeypatch, {'purchase': UNCLEAR})
    first, second = _payservice_cash(invoice), _payservice_cash(invoice)
    if in_flight:                                   # sent, and not answered: what a crash leaves too
        with django_capture_on_commit_callbacks(execute=False):
            verbs.run(SYS, 'pay', 'cash', {'id': first.pk, 'payment_method_token': 'pm-1', **first._pays})
    else:
        _pay(first, django_capture_on_commit_callbacks)
    sent = list(calls)
    for cash in (first, second):
        with pytest.raises(Refused) as refused:
            _pay(cash, django_capture_on_commit_callbacks)
        assert refused.value.status == 409
    assert refused.value.code == 'charge_unsettled' and 'Settle charge' in refused.value.message and calls == sent
    other = Invoice.objects.create(customer_id=invoice.customer_id, status='open', totals={'total': 100.0, 'received': 0.0, 'balance': 100.0})
    _pay(_payservice_cash(other), django_capture_on_commit_callbacks)
    assert len(calls) == len(sent) + 1, 'another invoice is not stopped'


def test_it_was_charged_records_the_payment_with_the_reference(unknown, invoice, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    cash, calls, _ = unknown
    settle(cash, outcome='charged', reference='txn-seen')
    cash.refresh_from_db()
    # The processor gave no token, so what the person typed is an outside reference: the Cash's reference_number, never the
    # charge's token (Bill, Q866).
    assert (cash.status, cash.purpose, cash.amount, cash.gateway_transaction_id, cash.reference_number) == (
        'complete', 'payment', Decimal('100'), '', 'txn-seen')
    assert cash.available == 0 and _balance(invoice) == Decimal('0') and calls == ['purchase']
    assert cash.metadata['audit_trail'][-1]['action'] == 'charge_settled' and 'txn-seen' in cash.comments['process'][-1]['mgs']
    with pytest.raises(Refused) as again:
        settle(cash, outcome='charged', reference='txn-seen')
    assert again.value.code == 'no_charge_to_settle'


def test_a_charge_settled_by_hand_is_never_refunded_by_what_the_person_typed(unknown, invoice, monkeypatch):  # noqa: F811
    """Scrub-gateway S4: the token of another customer's transaction, pasted at Settle charge, was sent to the processor
    as this Cash's charge by a later Refund card."""
    cash, _, _ = unknown
    said = settle(cash, outcome='charged', reference='txn-of-someone-else')['message']
    assert 'Refund card is not offered' in said and 'refund it at the card processor' in said and 'Enter Cash' in said
    sent = _spreedly(monkeypatch, {'void': YES, 'credit': YES})
    with pytest.raises(Refused) as refused:
        run_command(SYS, 'refund', 'cash', cash.pk, {})
    words = refused.value.message
    assert refused.value.code == 'charge_settled_by_hand' and sent == []
    assert 'Workflow, Settle charge' in words and 'refund it at the card processor' in words and 'reversing cash' in words
    assert 'Enter Cash' in words and 'txn-of-someone-else' in words and 'Nothing was sent' in words
    cash.refresh_from_db()
    assert cash.status == 'complete' and _balance(invoice) == Decimal('0') and 'refund_asked' not in cash.metadata
    # Ending it says the same way out, not Refund card.
    from apps.core.services.save import save_record
    with pytest.raises(Refused) as ended:
        save_record(SYS, {'model_name': 'cash', 'id': cash.pk, 'status': 'canceled'})
    assert 'refund it at the card processor' in ended.value.message and 'Workflow, Refund card' not in ended.value.message


def test_two_charges_settled_by_hand_do_not_take_the_same_reference(invoice, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    _spreedly(monkeypatch, {'purchase': requests.Timeout('none')})
    other = Invoice.objects.create(customer_id=invoice.customer_id, status='open', totals={'total': 100.0, 'received': 0.0, 'balance': 100.0})
    first, second = _payservice_cash(invoice), _payservice_cash(other)
    for cash in (first, second):
        _pay(cash, django_capture_on_commit_callbacks)
    settle(first, outcome='charged', reference='seen-1')
    with pytest.raises(Refused) as refused:
        settle(second, outcome='charged', reference='seen-1')
    assert refused.value.code == 'reference_in_use'


def test_a_charge_settled_on_the_processors_own_token_is_still_refunded_by_card(invoice, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    """The processor answered unclearly but gave its token: the charge is WebClerk's own, so Refund card sends it back."""
    _spreedly(monkeypatch, {'purchase': UNCLEAR})
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    said = settle(cash, outcome='charged', reference='their-77')['message']
    assert 'Refund card is not offered' not in said
    _spreedly(monkeypatch, {'void': YES})
    _refund_answer(cash, django_capture_on_commit_callbacks)
    assert _balance(invoice) == Decimal('100')


def test_the_token_the_processor_gave_is_kept(invoice, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    _spreedly(monkeypatch, {'purchase': UNCLEAR})
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    settle(cash, outcome='charged', reference='their-77')
    cash.refresh_from_db()
    assert cash.gateway_transaction_id == 'txn-unclear' and cash.metadata['audit_trail'][-1]['details']['reference'] == 'their-77'


def test_it_was_not_charged_allows_another_try(unknown, invoice, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    cash, _, _ = unknown
    settle(cash, outcome='not-charged')
    cash.refresh_from_db()
    assert cash.status == 'failed' and not cash.holds_money and _balance(invoice) == Decimal('100')
    _spreedly(monkeypatch, {'purchase': YES})
    _pay(_payservice_cash(invoice), django_capture_on_commit_callbacks)
    assert _balance(invoice) == Decimal('0')


def test_a_charge_that_was_made_is_recorded_though_the_invoice_was_paid_meanwhile(unknown, invoice):  # noqa: F811
    cash, _, _ = unknown
    check = Cash.objects.create(customer_id=invoice.customer_id, amount=Decimal('70'), method='check', status='complete', purpose='payment')
    apply_cash_to_invoice(check.pk, invoice.pk, Decimal('70'))
    settle(cash, outcome='charged', reference='txn-seen')
    cash.refresh_from_db()
    assert (cash.status, cash.amount, cash.available, _balance(invoice)) == ('complete', Decimal('100'), Decimal('70'), Decimal('0'))
    assert any('70.00 is not applied' in c['mgs'] for c in cash.comments['process'])


@pytest.mark.parametrize('said, code', [
    ({}, 'outcome_required'), ({'outcome': 'refunded'}, 'outcome_required'), ({'outcome': 'charged'}, 'reference_required'),
    ({'outcome': 'charged', 'reference': '4111 1111 1111 1111'}, 'reference_is_a_card_number'),
    ({'outcome': 'charged', 'reference': 'txn-taken'}, 'reference_in_use')])
def test_what_is_said_is_checked_first(unknown, invoice, said, code):  # noqa: F811
    cash, _, _ = unknown
    Cash.objects.create(customer_id=invoice.customer_id, amount=Decimal('5'), method='card', gateway='spreedly', status='complete',
                        purpose='payment', gateway_transaction_id='txn-taken')
    with pytest.raises(Refused) as refused:
        settle(cash, **said)
    assert refused.value.code == code
    cash.refresh_from_db()
    assert cash.status == 'charge-unknown' and '4111' not in str(cash.metadata) + str(cash.comments)


def test_one_in_flight_is_not_a_persons_to_settle_and_one_a_crash_left_is(invoice, gateway, django_capture_on_commit_callbacks):  # noqa: F811
    cash = _payservice_cash(invoice)
    with django_capture_on_commit_callbacks(execute=False):
        verbs.run(SYS, 'pay', 'cash', {'id': cash.pk, 'payment_method_token': 'pm-1', **cash._pays})
    with pytest.raises(Refused) as early:
        settle(cash, outcome='not-charged')
    assert early.value.code == 'charge_in_progress'
    cash.refresh_from_db()
    cash.metadata['payservice']['requested_at'] = (timezone.now() - timedelta(minutes=10)).isoformat()
    Cash.objects.filter(pk=cash.pk).update(metadata=cash.metadata)
    settle(cash, outcome='not-charged')
    cash.refresh_from_db()
    assert cash.status == 'failed'


@pytest.fixture
def roles(db):
    importlib.import_module('apps.core.migrations.0080_employee_roles_do_their_job').forward(django_apps, None)
    definition.clear()
    yield
    definition.clear()


def test_accounting_reads_each_unsettled_state_on_its_list_and_only_accounting_or_an_admin_settles(
        client, django_user_model, roles, invoice, monkeypatch, gateway, django_capture_on_commit_callbacks):  # noqa: F811
    paid = _payservice_cash(invoice)
    _pay(paid, django_capture_on_commit_callbacks)
    verbs.run(SYS, 'refund', 'cash', {'id': paid.pk, 'amount_cents': 100})          # asked, then a crash
    due = Invoice.objects.create(customer_id=invoice.customer_id, status='open', totals={'total': 100.0, 'received': 0.0, 'balance': 100.0})
    also = Invoice.objects.create(customer_id=invoice.customer_id, status='open', totals={'total': 100.0, 'received': 0.0, 'balance': 100.0})
    sent, unclear = _payservice_cash(due), _payservice_cash(also)
    with django_capture_on_commit_callbacks(execute=False):
        verbs.run(SYS, 'pay', 'cash', {'id': sent.pk, 'payment_method_token': 'pm-1', **sent._pays})
    _spreedly(monkeypatch, {'purchase': requests.Timeout('none')})
    _pay(unclear, django_capture_on_commit_callbacks)
    Cash.objects.update(security_level=access.NEW_RECORD_LEVEL)

    for role in ('sales', 'customer'):
        user = django_user_model.objects.create_user(email=f'zz-{role}@wc.test', password='x', username='', role=role)
        with pytest.raises(Refused) as denied:
            settle(unclear, Actor(user=user, kind='user'), outcome='not-charged')
        assert denied.value.status in (403, 404)
    sign_in(client, django_user_model.objects.create_user(email='zz-acc@wc.test', password='x', username='', role='accounting'))
    for cash, status in ((paid, 'refund-unknown'), (sent, 'processing'), (unclear, 'charge-unknown')):
        assert client.get(f'/wcapi/cash/{cash.pk}/').json()['data']['record']['status'] == status
        listed = client.get('/wcapi/cash/', {'status': status}).json()['data']
        assert [(r['id'], r['status']) for r in listed['results']] == [(cash.pk, status)]
    answer = client.post(f'/wcapi/cash/{unclear.pk}/settle_charge/', {'outcome': 'not-charged'}, content_type='application/json')
    assert answer.status_code == 200, answer.content
