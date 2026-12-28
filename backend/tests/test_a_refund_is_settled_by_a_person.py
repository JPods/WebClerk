"""A refund whose outcome is unknown stops the next one until a person records what the processor shows (Bill,
2026-12-28, Q789), and every answer that does not say succeeded or declined is unknown (critic B1)."""
import secrets
from datetime import timedelta
from decimal import Decimal

import pytest
import requests
from django.utils import timezone

from apps.core.services import verbs
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.transactions.models import Cash
from tests.test_cash_commands import (_audited, _balance, _pay, _payservice_cash, _refund_answer, _spreedly,  # noqa: F401
                                      gateway, invoice)

pytestmark = pytest.mark.django_db
UNKNOWN = 'gateway_processing_result_unknown'
OK = (200, {'transaction': {'token': 'txn-r', 'succeeded': True, 'state': 'succeeded'}})
NO = (422, {'transaction': {'succeeded': False, 'state': 'gateway_processing_failed'}, 'errors': [{'message': 'no'}]})


def _txn(status, state):
    return status, {'transaction': {'succeeded': False, 'state': state, 'message': 'zz'}, 'errors': [{'message': 'zz'}]}


@pytest.fixture
def charged(invoice, gateway, django_capture_on_commit_callbacks):  # noqa: F811
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    return cash


@pytest.fixture
def unknown(charged, monkeypatch, django_capture_on_commit_callbacks):
    calls = _spreedly(monkeypatch, {'void': requests.Timeout('none'), 'credit': OK})
    _refund_answer(charged, django_capture_on_commit_callbacks)
    charged.refresh_from_db()
    assert charged.status == 'refund-unknown' and calls == ['void']
    return charged, calls


@pytest.mark.parametrize('void', [_txn(408, UNKNOWN), (408, {'errors': [{'message': 'timed out'}]}), _txn(422, UNKNOWN),
                                  _txn(200, UNKNOWN), _txn(200, 'pending'), (200, {'transaction': {}}), _txn(500, 'failed')])
def test_an_answer_that_says_neither_is_unknown_and_nothing_more_is_sent(
        charged, monkeypatch, django_capture_on_commit_callbacks, void):
    calls = _spreedly(monkeypatch, {'void': void, 'credit': OK})
    _refund_answer(charged, django_capture_on_commit_callbacks)
    charged.refresh_from_db()
    assert calls == ['void'] and charged.status == 'refund-unknown'
    assert _audited(charged) == ['refund_requested', 'refund_unknown'] and not charged.metadata.get('refunds')


def test_a_declined_void_is_still_followed_by_the_credit(charged, monkeypatch, django_capture_on_commit_callbacks):
    calls = _spreedly(monkeypatch, {'void': NO, 'credit': OK})
    _refund_answer(charged, django_capture_on_commit_callbacks)
    charged.refresh_from_db()
    assert calls == ['void', 'credit'] and charged.status == 'refunded' and 'refund_asked' not in charged.metadata


def test_a_declined_refund_may_be_tried_again(charged, monkeypatch, django_capture_on_commit_callbacks):
    _spreedly(monkeypatch, {'void': NO, 'credit': NO})
    _refund_answer(charged, django_capture_on_commit_callbacks)
    _spreedly(monkeypatch, {'void': OK, 'credit': OK})
    _refund_answer(charged, django_capture_on_commit_callbacks)
    charged.refresh_from_db()
    assert charged.status == 'refunded'


def test_a_charge_with_no_clear_answer_is_not_called_failed(invoice, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    _spreedly(monkeypatch, {'purchase': _txn(200, UNKNOWN)})
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    cash.refresh_from_db()
    assert cash.status == 'charge-unknown' and cash.metadata['audit_trail'][-1]['action'] == 'gateway_unanswered'


@pytest.mark.parametrize('amount', [{}, {'amount_cents': 100}])
def test_a_second_refund_is_refused_until_it_is_settled(unknown, django_capture_on_commit_callbacks, amount):
    cash, calls = unknown
    with pytest.raises(Refused, match='Settle refund') as refused:
        _refund_answer(cash, django_capture_on_commit_callbacks, **amount)
    assert refused.value.code == 'refund_unsettled' and calls == ['void']


def test_a_second_refund_before_the_first_is_answered_is_refused(charged):
    verbs.run(Actor.system(), 'refund', 'cash', {'id': charged.pk, 'amount_cents': 100})       # on_commit not run: in flight
    with pytest.raises(Refused) as refused:
        verbs.run(Actor.system(), 'refund', 'cash', {'id': charged.pk, 'amount_cents': 100})
    assert refused.value.code == 'refund_unsettled'
    # Not a person's to settle while the processor is still being asked; after that it is (a crash in between).
    with pytest.raises(Refused) as early:
        run_command(Actor.system(), 'settle_refund', 'cash', charged.pk, {'outcome': 'refunded'})
    assert early.value.code == 'refund_in_progress'
    charged.refresh_from_db()
    charged.metadata['refund_asked']['dt'] = (timezone.now() - timedelta(minutes=10)).isoformat()
    Cash.objects.filter(pk=charged.pk).update(metadata=charged.metadata)
    run_command(Actor.system(), 'settle_refund', 'cash', charged.pk, {'outcome': 'not-refunded'})


def test_it_was_refunded_takes_it_off_the_invoice(unknown, invoice, django_capture_on_commit_callbacks):  # noqa: F811
    cash, calls = unknown
    run_command(Actor.system(), 'settle_refund', 'cash', cash.pk, {'outcome': 'refunded', 'reference': 'zz-R9'})
    cash.refresh_from_db()
    assert cash.status == 'refunded' and cash.available == Decimal('0') and _balance(invoice) == Decimal('100')
    assert sum(r['amount_cents'] for r in cash.metadata['refunds']) == 10000 and 'refund_asked' not in cash.metadata
    assert cash.metadata['audit_trail'][-1]['action'] == 'refund_settled' and 'zz-R9' in cash.comments['process'][-1]['mgs']
    with pytest.raises(Refused):
        run_command(Actor.system(), 'settle_refund', 'cash', cash.pk, {'outcome': 'refunded'})
    assert calls == ['void']


def test_it_was_not_refunded_allows_another_try(unknown, invoice, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    cash, _ = unknown
    run_command(Actor.system(), 'settle_refund', 'cash', cash.pk, {'outcome': 'not-refunded'})
    cash.refresh_from_db()
    assert cash.status == 'complete' and _balance(invoice) == Decimal('0') and not cash.metadata.get('refunds')
    _spreedly(monkeypatch, {'void': OK, 'credit': OK})
    _refund_answer(cash, django_capture_on_commit_callbacks)
    cash.refresh_from_db()
    assert cash.status == 'refunded' and _balance(invoice) == Decimal('100')


def test_the_outcome_is_said_and_only_accounting_or_an_admin_says_it(unknown, django_user_model):
    cash, _ = unknown
    with pytest.raises(Refused) as refused:
        run_command(Actor.system(), 'settle_refund', 'cash', cash.pk, {})
    assert refused.value.code == 'outcome_required'
    for role in ('sales', 'rep', 'customer'):
        user = django_user_model.objects.create_user(email=f'zz-{role}@wc.test', password='x', username='', role=role)
        with pytest.raises(Refused) as denied:
            run_command(Actor(user=user, kind='user'), 'settle_refund', 'cash', cash.pk, {'outcome': 'refunded'})
        assert denied.value.status in (403, 404)
    cash.refresh_from_db()
    assert cash.status == 'refund-unknown'


def test_a_save_does_not_clear_the_refund_that_is_out(unknown, django_user_model):
    from apps.core.services.save import save_record
    cash, _ = unknown
    admin = Actor(user=django_user_model.objects.create_superuser(email='zz-a@wc.test', password=None, username=''), kind='user')
    try:
        save_record(admin, {'id': cash.pk, 'version': cash.version, 'metadata': {'refund_asked': None}}, model_key='cash')
    except Refused:
        pass
    cash.refresh_from_db()
    assert cash.metadata['refund_asked']['amount_cents'] == 10000


@pytest.mark.parametrize('reference, code', [
    ('4111 1111 1111 1111', 'reference_is_a_card_number'), ('ref 4111-1111-1111-1111 ok', 'reference_is_a_card_number'),
    ('378282246310005', 'reference_is_a_card_number'), ('12/30 5555.5555.5555.4444', 'reference_is_a_card_number'),
    pytest.param(f'password: {secrets.token_urlsafe(16)}1a', 'reference_is_a_secret', id='a password'), ('z' * 101, 'reference_too_long')])
def test_a_reference_that_is_a_card_number_or_a_secret_is_refused_and_not_kept(unknown, reference, code):
    """Audit M4: whatever was typed went into the audit trail and the comments."""
    cash, _ = unknown
    with pytest.raises(Refused) as refused:
        run_command(Actor.system(), 'settle_refund', 'cash', cash.pk, {'outcome': 'refunded', 'reference': reference})
    assert refused.value.code == code and 'reference' in refused.value.message and reference not in str(refused.value.message)
    cash.refresh_from_db()
    assert cash.status == 'refund-unknown' and reference not in str(cash.metadata) + str(cash.comments)


@pytest.mark.parametrize('reference', ['', '7RkBqW2mZx9LhT4vNc1YdPe8Gs3', 'ch_3NqLkZ2eZvKYlo2C0a1b2c3d', '20261228-000123', '4111111111111112'])
def test_a_processors_own_reference_is_kept(unknown, reference):
    cash, _ = unknown
    run_command(Actor.system(), 'settle_refund', 'cash', cash.pk, {'outcome': 'not-refunded', 'reference': reference})
    cash.refresh_from_db()
    assert cash.metadata['audit_trail'][-1]['details']['reference'] == reference
