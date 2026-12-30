"""The cash commands: pay, refund, receive (Bill, 2026-09-24; plan §11.6, §13).

The money rule (§5): money moves only in a base, through the cash door, once — one Pending
per effect, however many times the gateway answers. A completed charge applies itself to
its invoice; a refund reverses through the cash door; a Cash is saved empty for its id and
a command claims it.
"""
import hashlib
import hmac
import json
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from apps.core.models.pending import Pending
from apps.core.services import verbs
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.transactions.models import Cash, Invoice
from apps.transactions.services.cash import cash_commands, cash_door
from apps.transactions.services.cash.spreedly_gateway import SigningKeyMissing, SpreedlyService, takes_events
from tests.utils import sign_in, sign_out

pytestmark = pytest.mark.django_db


SIGNING_KEY = 'zz-signing'


def signed(token='txn-1', key=SIGNING_KEY, algorithm='sha1', fields='amount callback_url succeeded token', **says):
    """A webhook's body as Spreedly signs one: null is nothing, true and false are in small letters."""
    event = {'token': token, 'amount': 10000, 'callback_url': None, 'succeeded': True, **says}
    words = {None: '', True: 'true', False: 'false'}
    said = '|'.join(words[v] if v is None or isinstance(v, bool) else str(v) for v in map(event.get, fields.split()))
    signature = hmac.new(key.encode(), said.encode(), getattr(hashlib, algorithm)).hexdigest()
    event.pop('never_sent', None)                   # named in the signature and not in the body
    return {'transaction': {**event, 'signed': {'signature': signature, 'fields': fields, 'algorithm': algorithm}}}


class FakeGateway:
    """Spreedly as the tests need it: a charge token per purchase, and what it says later."""

    signing_key = SIGNING_KEY
    currency = 'USD'
    card_kind = 'CREDIT'                           # bin_metadata.card_type, as Spreedly writes it; None: not known
    is_signed = SpreedlyService.is_signed          # the real check
    webhook_on = True                              # off as shipped: test_the_webhook_is_off_as_shipped

    def __init__(self, succeeds=True):
        self.succeeds = succeeds
        self.purchases, self.refunds = [], []
        self.states, self.orders = {}, {}

    def purchase(self, token, amount_cents, order_id=''):
        txn_token = f'txn-{len(self.purchases) + 1}'
        self.purchases.append((token, amount_cents, order_id))
        self.states[txn_token] = 'succeeded' if self.succeeds else 'failed'
        self.orders[txn_token] = order_id
        return {'transaction': {'token': txn_token, 'succeeded': self.succeeds, 'state': self.states[txn_token],
                                'gateway_transaction_id': f'gw-{txn_token}',
                                'message': 'ok' if self.succeeds else 'declined',
                                'payment_method': {'last_four_digits': '4242'}}}

    def refund(self, txn_token, amount_cents=None, *, full=True):
        self.refunds.append((txn_token, amount_cents, full))
        return {'transaction': {'token': f'refund-{len(self.refunds)}', 'succeeded': True}}

    def get_payment_method(self, token):
        return {'payment_method': {'token': token, 'bin_metadata': {'card_type': self.card_kind}}}

    def show_transaction(self, txn_token):
        return {'transaction': {'token': txn_token, 'state': self.states.get(txn_token, ''),
                                'order_id': self.orders.get(txn_token, ''),
                                'succeeded': self.states.get(txn_token) == 'succeeded'}}


@pytest.fixture
def gateway(monkeypatch):
    fake = FakeGateway()
    monkeypatch.setattr(cash_commands, '_gateway', lambda: fake)
    monkeypatch.setattr(cash_commands, '_takes_events', lambda: fake.webhook_on)
    return fake


@pytest.fixture
def invoice(db):
    from apps.orgs.models import OrgBase
    buyer = OrgBase.objects.create(company='Card Buyer', org_type='customer', is_active=True)
    return Invoice.objects.create(customer_id=buyer.pk, status='open',
                                  totals={'total': 100.0, 'received': 0.0, 'balance': 100.0})


def _payservice_cash(invoice, amount='100.00'):
    """A connection-payservice Cash: everything but the money (Bill, 2026-09-26, plan §13a);
    the amount comes with pay and is held until the gateway says yes."""
    cash = save_record(Actor.system(), {'model_name': 'cash', 'purpose': 'connection-payservice',
                                        'invoice_id': invoice.pk, 'method': 'card'}).obj
    cash._pays = {'amount': amount}
    return cash


def _pay(cash, capture, token='pm-1'):
    with capture(execute=True):
        return verbs.run(Actor.system(), 'pay', 'cash',
                         {'id': cash.pk, 'payment_method_token': token,
                          **getattr(cash, '_pays', {})})


def _applications(cash):
    return Pending.objects.filter(purpose__in=cash_door.CASH_PURPOSES,
                                  changes__cash_id=cash.pk)


def _balance(invoice):
    invoice.refresh_from_db()
    return Decimal(str(invoice.totals['balance']))


# ── pay ───────────────────────────────────────────────────────────────

def test_a_completed_charge_applies_itself_to_its_invoice_once(
        invoice, gateway, django_capture_on_commit_callbacks):
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)

    cash.refresh_from_db()
    assert cash.status == 'complete' and cash.purpose == cash_commands.PAYMENT
    assert gateway.purchases == [('pm-1', 10000, f'wc3-{cash.pk}')]
    applied = _applications(cash).get()
    assert applied.changes['gateway_event_id'] == 'txn-1'
    assert _balance(invoice) == Decimal('0')

    # The gateway's own answer and its webhook both arrive; the second changes nothing.
    cash_commands.record_outcome(cash.pk, state='succeeded',
                                 txn={'token': 'txn-1', 'succeeded': True})
    verbs.run_command(Actor.anonymous(), 'receive', 'cash', None,
                      {'_provider': 'spreedly', '_read_event': signed})
    assert _applications(cash).count() == 1, 'one Pending per effect'
    assert _balance(invoice) == Decimal('0')


def test_a_cash_already_claimed_cannot_be_charged_again(
        invoice, gateway, django_capture_on_commit_callbacks):
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    with pytest.raises(Refused) as refused:
        _pay(cash, django_capture_on_commit_callbacks)
    assert refused.value.code == 'cash_not_payservice'
    assert len(gateway.purchases) == 1, 'a double-click cannot charge twice'


def test_a_declined_charge_moves_nothing(invoice, monkeypatch,
                                         django_capture_on_commit_callbacks):
    declined = FakeGateway(succeeds=False)
    monkeypatch.setattr(cash_commands, '_gateway', lambda: declined)
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    cash.refresh_from_db()
    assert cash.status == 'failed'
    assert not _applications(cash).exists()
    assert _balance(invoice) == Decimal('100')
    # Bill, 2026-09-26: a declined attempt keeps what was asked as evidence; no money field moved.
    assert cash.amount == Decimal('0') and cash.fee_amount == Decimal('0')
    assert cash.metadata['payservice']['charge'] == 100.0


def test_a_declined_pay_says_what_the_processor_said_as_its_own_word(invoice, monkeypatch,
                                                                     django_capture_on_commit_callbacks):
    monkeypatch.setattr(cash_commands, '_gateway', lambda: FakeGateway(succeeds=False))
    answer = _pay(_payservice_cash(invoice), django_capture_on_commit_callbacks)
    assert answer['message'] == 'declined'


def test_the_payment_values_wait_in_payservice_until_the_gateway_says_yes(invoice, monkeypatch):
    """Processing: the amount is held in metadata.payservice, amount stays 0 (a crash here leaves
    no money on the record). Success moves it into amount/available and applies it."""
    gw = FakeGateway()
    monkeypatch.setattr(cash_commands, '_gateway', lambda: gw)
    cash = _payservice_cash(invoice)
    verbs.run(Actor.system(), 'pay', 'cash', {'id': cash.pk, 'payment_method_token': 'pm-1',
                                               **cash._pays})       # on_commit not run: in flight
    cash.refresh_from_db()
    assert (cash.status, cash.amount, cash.purpose) == ('processing', Decimal('0'), 'connection-payservice')
    assert cash.metadata['payservice']['amount'] == 100.0 and not cash.holds_money
    cash_commands.charge_card(cash.pk, 'pm-1')
    cash.refresh_from_db()
    assert (cash.status, cash.amount, cash.available, cash.purpose) == (
        'complete', Decimal('100.00'), Decimal('0.00'), 'payment')
    assert _balance(invoice) == Decimal('0')

def test_a_refused_pay_never_reaches_the_gateway(invoice, gateway,
                                                 django_capture_on_commit_callbacks):
    cash = _payservice_cash(invoice)
    with django_capture_on_commit_callbacks(execute=True), pytest.raises(Refused):
        verbs.run(Actor.system(), 'pay', 'cash', {'id': cash.pk})     # no card token
    assert gateway.purchases == []


def test_a_payservice_cash_cannot_be_saved_as_paid(invoice):
    with pytest.raises(Refused) as refused:
        save_record(Actor.system(), {'model_name': 'cash', 'invoice_id': invoice.pk,
                                     'amount': '100.00', 'purpose': 'connection-payservice',
                                     'status': 'complete'})
    assert refused.value.code == 'payservice_cash'


# ── refund ────────────────────────────────────────────────────────────

def test_a_full_refund_reverses_the_application_through_the_cash_door(
        invoice, gateway, django_capture_on_commit_callbacks):
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    with django_capture_on_commit_callbacks(execute=True):
        verbs.run(Actor.system(), 'refund', 'cash', {'id': cash.pk})

    cash.refresh_from_db()
    assert cash.status == 'refunded'
    assert cash.available == Decimal('0'), 'refunded money is spent, not available again'
    assert gateway.refunds == [('txn-1', 10000, True)]
    reversal = Pending.objects.get(changes__reverses__isnull=False, changes__cash_id=cash.pk)
    assert Decimal(str(reversal.changes['amount'])) == Decimal('-100.00')
    assert _balance(invoice) == Decimal('100')

    # The same refund recorded or reversed again changes nothing.
    assert cash_commands.record_refund(cash.pk, 10000, event_id='refund-1') is None
    assert cash_commands.reverse_refund(cash.pk, 'refund-1') == Decimal('0')
    assert Pending.objects.filter(changes__reverses__isnull=False,
                                  changes__cash_id=cash.pk).count() == 1

    # And the refunded Cash cannot be applied somewhere else.
    from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
    other = Invoice.objects.create(customer_id=invoice.customer_id, status='open',
                                   totals={'total': 100.0, 'received': 0.0, 'balance': 100.0})
    with pytest.raises(Exception):
        apply_cash_to_invoice(cash.pk, other.pk, Decimal('100.00'))


def test_a_partial_refund_is_a_credit_not_a_void(
        invoice, gateway, django_capture_on_commit_callbacks):
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    with django_capture_on_commit_callbacks(execute=True):
        verbs.run(Actor.system(), 'refund', 'cash', {'id': cash.pk, 'amount_cents': 2500})
    cash.refresh_from_db()
    assert cash.status == 'partially-refunded'
    assert gateway.refunds == [('txn-1', 2500, False)], 'a void would cancel the whole charge'
    assert _balance(invoice) == Decimal('25')

    with pytest.raises(Refused) as refused:
        verbs.run(Actor.system(), 'refund', 'cash', {'id': cash.pk, 'amount_cents': 9000})
    assert refused.value.code == 'refund_amount', 'no more than is left'


def _spreedly(monkeypatch, says):
    """The real client over a scripted wire: ``says`` maps 'void' and 'credit' to (status, body) or an
    exception. Returns the calls made."""
    import requests
    from apps.transactions.services.cash import spreedly_gateway as sg
    calls = []

    def request(method, url, **kw):
        verb = url.rsplit('/', 1)[-1].removesuffix('.json')
        calls.append(verb)
        if isinstance(says[verb], Exception):
            raise says[verb]
        answer = requests.Response()
        answer.status_code, body = says[verb]
        answer._content = json.dumps(body).encode()
        return answer
    monkeypatch.setattr(sg.requests, 'request', request)
    monkeypatch.setattr(cash_commands, '_gateway', lambda: sg.SpreedlyService('env', 'zz-secret', 'zz-gateway', currency='USD'))
    return calls


def _refund_answer(cash, capture, **data):
    with capture(execute=True):
        return verbs.run(Actor.system(), 'refund', 'cash', {'id': cash.pk, **data})


def _audited(cash):
    return [e['action'] for e in cash.metadata['audit_trail'] if e['action'].startswith('refund')]


@pytest.mark.parametrize('void', ['timeout', 'gateway error'])
def test_a_refund_with_no_answer_is_unknown_not_failed(
        invoice, gateway, monkeypatch, django_capture_on_commit_callbacks, void):
    """L2b-047: the processor may have refunded it. The Cash says so, and says what to do."""
    import requests
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    calls = _spreedly(monkeypatch, {
        'void': requests.Timeout('no answer') if void == 'timeout' else (502, {'errors': [{'message': 'bad gateway'}]}),
        'credit': (200, {'transaction': {'succeeded': True}})})
    answer = _refund_answer(cash, django_capture_on_commit_callbacks)
    cash.refresh_from_db()
    assert calls == ['void'], 'a void that may have been done is not followed by a credit'
    assert _audited(cash) == ['refund_requested', 'refund_unknown']
    said = cash.comments['process'][-1]['mgs']
    assert 'unknown' in said and 'Settle refund' in said and 'txn-1' in said
    assert answer['message'] == said and 'zz-' not in said
    # Nothing is adjusted by a guess.
    assert cash.status == 'refund-unknown' and not cash.metadata.get('refunds') and _balance(invoice) == Decimal('0')
    assert cash.amount == Decimal('100.00') and cash.holds_money


def test_a_refund_the_gateway_refuses_is_failed_and_the_person_is_told(
        invoice, gateway, monkeypatch, django_capture_on_commit_callbacks):
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    no = (422, {'errors': [{'message': 'too old to refund'}]})
    calls = _spreedly(monkeypatch, {'void': no, 'credit': no})
    answer = _refund_answer(cash, django_capture_on_commit_callbacks)
    cash.refresh_from_db()
    assert calls == ['void', 'credit'] and _audited(cash) == ['refund_requested', 'refund_failed']
    assert 'too old to refund' in answer['message'] and cash.status == 'complete'


def test_an_uncharged_cash_cannot_be_refunded(invoice, gateway):
    cash = _payservice_cash(invoice)
    with pytest.raises(Refused) as refused:
        verbs.run(Actor.system(), 'refund', 'cash', {'id': cash.pk})
    assert refused.value.code == 'cash_not_refundable'


# ── receive and who may ───────────────────────────────────────────────

def test_the_public_reaches_receive_and_nothing_else(invoice, gateway):
    cash = _payservice_cash(invoice)
    with pytest.raises(Refused) as refused:
        verbs.run_command(Actor.anonymous(), 'pay', 'cash', cash.pk,
                          {'payment_method_token': 'pm-x'})
    assert refused.value.status == 401
    with pytest.raises(Refused) as unknown:
        verbs.run_command(Actor.anonymous(), 'receive', 'cash', None,
                          {'_provider': 'stripe', '_read_event': dict})
    assert unknown.value.code == 'unknown_provider'


def test_the_routes(client, django_user_model, invoice, gateway,
                    django_capture_on_commit_callbacks):
    admin = django_user_model.objects.create_user(email='pay-admin@test.com', password='x',
                                                  username='', role='admin')
    sign_in(client, admin)
    # `new` makes the Cash; its fields are the next save (the card form's createRecord).
    made = client.post('/wcapi/cash/', {}, content_type='application/json')
    assert made.status_code in (200, 201), made.content
    cash_id = made.json()['data']['id']
    saved = client.put(f'/wcapi/cash/{cash_id}/', {'purpose': 'connection-payservice',
                                                   'invoice_id': invoice.pk, 'method': 'card'},
                       content_type='application/json')
    assert saved.status_code == 200, saved.content
    with django_capture_on_commit_callbacks(execute=True):
        paid = client.post(f'/wcapi/cash/{cash_id}/pay/',
                           {'amount': '100.00', 'payment_method_token': 'pm-1'},
                           content_type='application/json')
    assert paid.status_code == 200, paid.content
    assert paid.json()['data']['result']['status'] == 'processing'
    # In a request the charge runs as the command commits, before the response; under the
    # test's outer transaction it runs as the capture closes, so the record is read here.
    assert Cash.objects.get(pk=cash_id).status == 'complete'
    unknown = client.post(f'/wcapi/cash/{cash_id}/frobnicate/', {},
                          content_type='application/json')
    assert unknown.status_code == 404

    sign_out(client)
    hook = client.post('/wcapi/cash/_receive/spreedly/',
                       data=signed(),
                       content_type='application/json')
    assert hook.status_code == 200, hook.content
    assert _applications(Cash.objects.get(pk=cash_id)).count() == 1


def test_a_gateway_event_moves_money_once_even_around_the_code(invoice):
    """The database holds it: two Pendings for one gateway event cannot both exist."""
    Pending.objects.create(model_name='cash', record_id='1', purpose='audit_note',
                           dt_processed=1, changes={'gateway_event_id': 'evt-9'})
    with pytest.raises(IntegrityError), transaction.atomic():
        Pending.objects.create(model_name='cash', record_id='2', purpose='audit_note',
                               dt_processed=1, changes={'gateway_event_id': 'evt-9'})


# ── the invoice's ledger (Bill, 2026-09-24) ───────────────────────────

def test_a_change_of_terms_rebuilds_the_ledger(invoice, monkeypatch):
    from apps.accounts.services import ledger_balance
    rebuilt = []
    monkeypatch.setattr(ledger_balance, 'on_invoice_save',
                        lambda inv, replace_ledgers=True: rebuilt.append(inv.pk))
    from apps.accounts.models import Term
    Term.objects.create(ida='NET15', name='NET15', days_due=15, period_count=1, is_active=True)
    save_record(Actor.system(), {'model_name': 'invoice', 'id': invoice.pk, 'terms': 'NET15'})
    assert rebuilt == [invoice.pk], 'once, though the total did not change'
    rebuilt.clear()
    save_record(Actor.system(), {'model_name': 'invoice', 'id': invoice.pk, 'status': 'open'})
    assert rebuilt == [], 'a save that touches nothing the ledger reads rebuilds nothing'


# ── what Fable's review of the money commands found (2026-09-24) ──────

def test_a_webhook_before_the_charges_own_answer_settles_it_once(
        invoice, gateway, django_capture_on_commit_callbacks):
    """The charge went through but its answer has not arrived: the webhook finds the Cash
    by its order reference, and the late answer changes nothing."""
    cash = _payservice_cash(invoice)
    with django_capture_on_commit_callbacks(execute=False):         # the answer is late
        verbs.run(Actor.system(), 'pay', 'cash', {'id': cash.pk, 'payment_method_token': 'pm-1', **cash._pays})
    answer = gateway.purchase('pm-1', 10000, order_id=f'wc3-{cash.pk}')['transaction']

    verbs.run_command(Actor.anonymous(), 'receive', 'cash', None,
                      {'_provider': 'spreedly', '_read_event': signed})
    cash.refresh_from_db()
    assert cash.status == 'complete' and cash.gateway_transaction_id == 'txn-1'
    cash_commands.record_outcome(cash.pk, state='succeeded', txn=answer)
    assert _applications(cash).count() == 1 and _balance(invoice) == Decimal('0')


def test_a_charge_that_fails_to_settle_is_kept_and_the_webhook_settles_it(
        invoice, gateway, monkeypatch, django_capture_on_commit_callbacks):
    from apps.transactions.services.cash import cash_pending
    real, calls = cash_pending.apply_cash_to_invoice, []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError('the invoice was locked')
        return real(*args, **kwargs)
    monkeypatch.setattr(cash_pending, 'apply_cash_to_invoice', flaky)

    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    cash.refresh_from_db()
    assert cash.gateway_transaction_id == 'txn-1', 'the answer was kept'
    assert cash.status == 'processing' and not _applications(cash).exists()

    verbs.run_command(Actor.anonymous(), 'receive', 'cash', None,
                      {'_provider': 'spreedly', '_read_event': signed})
    cash.refresh_from_db()
    assert cash.status == 'complete' and _applications(cash).count() == 1


def test_a_refund_takes_unapplied_money_before_touching_a_document(
        invoice, gateway, django_capture_on_commit_callbacks):
    from apps.transactions.services.cash.cash_pending import unapply_cash_application
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    unapply_cash_application(_applications(cash).get().pk, reason='moved elsewhere')
    assert _balance(invoice) == Decimal('100')

    with django_capture_on_commit_callbacks(execute=True):
        verbs.run(Actor.system(), 'refund', 'cash', {'id': cash.pk, 'amount_cents': 3000})
    cash.refresh_from_db()
    assert cash.available == Decimal('70.00')
    assert _balance(invoice) == Decimal('100'), 'nothing was on the invoice to take back'


def test_a_refund_whose_reversal_fails_is_finished_by_the_next(
        invoice, gateway, monkeypatch, django_capture_on_commit_callbacks):
    real, calls = cash_door.reverse_application, []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise cash_door.CashDoorError('locked')
        return real(*args, **kwargs)
    monkeypatch.setattr(cash_door, 'reverse_application', flaky)

    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    with django_capture_on_commit_callbacks(execute=True):
        verbs.run(Actor.system(), 'refund', 'cash', {'id': cash.pk, 'amount_cents': 4000})
    cash.refresh_from_db()
    assert cash.metadata['refunds'][0]['reversed'] is False
    # Recorded: the 40 is spent. Until it is reversed the invoice still counts it, so the
    # Cash shows it owes that much back — and nothing more can be applied from it.
    assert cash.available == Decimal('-40.00')
    assert _balance(invoice) == Decimal('0')

    with django_capture_on_commit_callbacks(execute=True):
        verbs.run(Actor.system(), 'refund', 'cash', {'id': cash.pk, 'amount_cents': 1000})
    cash.refresh_from_db()
    assert all(r['reversed'] for r in cash.metadata['refunds'])
    assert _balance(invoice) == Decimal('50.00')
    assert len(gateway.refunds) == 2, 'the gateway refunded each once'


def test_a_payment_above_the_balance_charges_nothing(invoice, gateway,
                                                      django_capture_on_commit_callbacks):
    cash = _payservice_cash(invoice, amount='150.00')
    with django_capture_on_commit_callbacks(execute=True), pytest.raises(Refused) as refused:
        verbs.run(Actor.system(), 'pay', 'cash', {'id': cash.pk, 'payment_method_token': 'pm', **cash._pays})
    assert refused.value.code == 'amount_exceeds_balance' and gateway.purchases == []


def test_a_charged_cash_cannot_be_reset_by_a_save(invoice, gateway,
                                                  django_capture_on_commit_callbacks):
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    other = Invoice.objects.create(customer_id=invoice.customer_id, status='open',
                                   totals={'total': 100.0, 'received': 0.0, 'balance': 100.0})
    for change in ({'purpose': 'connection-payservice', 'status': 'pending', 'gateway_transaction_id': ''},
                   {'amount': '500.00'}, {'invoice_id': other.pk}):
        with pytest.raises(Refused) as refused:
            save_record(Actor.system(), {'model_name': 'cash', 'id': cash.pk, **change})
        assert refused.value.code == 'cash_settled', change
        # It says the charge is settled and what to do, by name (lead, 2026-12-29), not a bare invalid field.
        said = refused.value.message
        assert 'its card was charged' in said and 'Workflow, Refund card' in said and 'Unapply' in said and 'nothing was changed' in said, said
    cash.refresh_from_db()
    assert (cash.status, cash.invoice_id, cash.amount) == ('complete', invoice.pk, Decimal('100.00'))
    # An invoice that does not exist is another fault, the door's own, and is refused before the cash is asked.
    with pytest.raises(Refused) as refused:
        save_record(Actor.system(), {'model_name': 'cash', 'id': cash.pk, 'invoice_id': invoice.pk + 999})
    assert refused.value.code == 'invalid_field' and str(invoice.pk + 999) in str(refused.value.details)


def test_the_public_cannot_refund(invoice, gateway):
    cash = _payservice_cash(invoice)
    with pytest.raises(Refused) as refused:
        verbs.run_command(Actor.anonymous(), 'refund', 'cash', cash.pk, {})
    assert refused.value.status == 401


def test_a_rep_cannot_charge_another_reps_invoice(db):
    """The hole in the old cash/process/: any login could charge any invoice by id."""
    from apps.core.models import Contact
    from apps.core.models.setting import Setting
    from apps.core.services import access
    from apps.core.management.commands.seed_rep_access import REP_SCOPE
    from apps.orgs.models import OrgBase

    cash_fields = ['id', 'invoice_id', 'amount', 'method', 'purpose', 'status']
    for key, block in (('invoice', {'view': ['id', 'status'], 'edit': [], 'create': False,
                                    **REP_SCOPE['invoice']}),
                       ('cash', {'view': cash_fields, 'edit': cash_fields, 'create': True,
                                 'scope': {}})):
        setting = Setting.objects.filter(purpose='wc:model', parent_model=key).first()
        if setting is None:
            setting = Setting(purpose='wc:model', parent_model=key, name=key, config={})
        config = dict(setting.config or {})
        acc = dict(config.get('access') or {})
        acc['roles'] = {**(acc.get('roles') or {}), 'rep': block}
        config['access'] = acc
        setting.config = config
        setting._setting_create_authorized = True
        setting.save()
    access.clear_cache()

    mine, other = (OrgBase.objects.create(company=n, org_type='rep') for n in ('Mine', 'Other'))
    theirs = OrgBase.objects.create(company='Globex', org_type='customer', rep_id=other.pk)
    # Level 1, as the door makes it: at 0 it was hidden from every rep, so this test passed
    # without the rep scope doing the refusing.
    their_invoice = Invoice.objects.create(customer_id=theirs.pk, rep_id=other.pk, status='open',
                                           security_level=1, totals={'balance': 50.0})
    jane = Actor(user=Contact.objects.create(email='jane.pay@example.com', role='rep',
                                             rep_id=mine.pk))
    with pytest.raises(Refused) as refused:
        save_record(jane, {'model_name': 'cash', 'invoice_id': their_invoice.pk,
                           'method': 'card', 'purpose': 'connection-payservice'})
    assert refused.value.status == 404
    assert not Cash.objects.filter(invoice_id=their_invoice.pk).exists()


def test_a_cash_that_holds_no_money_credits_no_one(invoice, monkeypatch,
                                                  django_capture_on_commit_callbacks):
    """An empty Cash and a declined card charge used to start with available = amount, so
    the cash ledger credited the customer before (or without) any money arriving."""
    from apps.accounts.models import Ledger
    empty = _payservice_cash(invoice)
    assert empty.available == Decimal('0') and not empty.holds_money
    assert not Ledger.objects.filter(model_name='cash', parent_id=empty.pk).exists()

    declined = FakeGateway(succeeds=False)
    monkeypatch.setattr(cash_commands, '_gateway', lambda: declined)
    _pay(empty, django_capture_on_commit_callbacks)
    empty.refresh_from_db()
    assert empty.status == 'failed' and empty.available == Decimal('0')
    assert not Ledger.objects.filter(model_name='cash', parent_id=empty.pk).exists()
    with pytest.raises(ValueError, match='holds no money'):
        from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
        apply_cash_to_invoice(empty.pk, invoice.pk, Decimal('10.00'))


def test_a_card_payment_in_flight_is_not_journalized_as_zero(invoice):
    """Fable: GL batch H10 locked a zero-amount Cash as done; a connection-payservice Cash sits at
    amount 0 until the gateway answers, so it would never post. It is skipped instead."""
    from apps.accounts.services.journalize import journalize_cash
    cash = _payservice_cash(invoice)
    assert journalize_cash(cash.pk)['status'] == 'skipped_payservice'
    cash.refresh_from_db()
    assert not cash.dt_journaled


def test_a_card_claimed_before_payservice_settles_at_its_own_amount(invoice, django_capture_on_commit_callbacks):
    """Deploy safety (Fable): a Cash claimed under the old flow has amount set and no held block."""
    cash = _payservice_cash(invoice)
    Cash.objects.filter(pk=cash.pk).update(amount=Decimal('100.00'), status='processing',
                                           metadata={}, gateway='spreedly')
    cash_commands.record_outcome(cash.pk, state='succeeded', txn={'token': 'txn-old'})
    cash.refresh_from_db()
    assert (cash.status, cash.amount) == ('complete', Decimal('100.00'))
    assert _balance(invoice) == Decimal('0')


# ── a gateway with no keys, or no answer ──────────────────────────────

@pytest.mark.parametrize('why', ['its own keys', 'the key that opens them'])
def test_a_pay_without_the_gateways_keys_is_refused_before_anything_is_marked(
        invoice, monkeypatch, django_capture_on_commit_callbacks, why):
    from apps.sync.services.connection_keys import KeysUnavailable
    from apps.transactions.services.cash.spreedly_gateway import KeysMissing, SpreedlyService

    def none():
        raise KeysMissing('not configured') if why == 'its own keys' else KeysUnavailable('CONNECTION_KEYS_KEY is not set')
    monkeypatch.setattr(SpreedlyService, 'from_connection', none)
    cash = _payservice_cash(invoice)
    with pytest.raises(Refused) as refused:
        _pay(cash, django_capture_on_commit_callbacks)
    assert (refused.value.status, refused.value.code) == (503, 'card_payments_unavailable')
    assert 'keys must be entered' in refused.value.message and 'CONNECTION_KEYS_KEY' not in refused.value.message
    cash.refresh_from_db()
    assert cash.status != 'processing' and 'payservice' not in (cash.metadata or {})


def test_keys_that_go_between_the_pay_and_the_charge_leave_a_failed_cash_not_a_processing_one(
        invoice, monkeypatch, django_capture_on_commit_callbacks):
    answers = [FakeGateway()]

    def gateway():
        if answers:
            return answers.pop()
        raise cash_commands.CannotCharge(cash_commands.NO_KEYS)
    monkeypatch.setattr(cash_commands, '_gateway', gateway)
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    cash.refresh_from_db()
    assert cash.status == 'failed' and _balance(invoice) == Decimal('100')


def test_a_gateway_that_cannot_be_reached_leaves_no_key_on_the_cash(
        invoice, monkeypatch, django_capture_on_commit_callbacks):
    import requests
    from apps.transactions.services.cash import spreedly_gateway as sg
    monkeypatch.setattr(cash_commands, '_gateway', lambda: sg.SpreedlyService('env', 'zz-secret', 'zz-gateway', currency='USD'))

    def request(method, url, **kw):
        raise requests.ConnectionError(f'Max retries exceeded with url: {url}')
    monkeypatch.setattr(sg.requests, 'request', request)
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    held = str(Cash.objects.filter(pk=cash.pk).values().get())
    assert 'gateway_unanswered' in held and 'zz-gateway' not in held and 'zz-secret' not in held


# ── the webhook's signature ───────────────────────────────────────────

def _late(invoice, gateway, capture):
    """A charge that went through and whose answer has not arrived: only its webhook can settle it."""
    cash = _payservice_cash(invoice)
    with capture(execute=False):
        verbs.run(Actor.system(), 'pay', 'cash', {'id': cash.pk, 'payment_method_token': 'pm-1', **cash._pays})
    gateway.purchase('pm-1', 10000, order_id=f'wc3-{cash.pk}')
    gateway.asked = []
    show = gateway.show_transaction
    gateway.show_transaction = lambda token: gateway.asked.append(token) or show(token)
    return cash


def _receive(client, body):
    return client.post('/wcapi/cash/_receive/spreedly/', data=body, content_type='application/json')


def _tampered():
    body = signed()
    body['transaction']['amount'] = 1
    return body


@pytest.mark.parametrize('body', [
    {'transaction': {'token': 'txn-1'}}, signed(key='zz-another'), _tampered(), signed(fields='amount succeeded'),
    {'transaction': {**signed()['transaction'], 'signed': 'yes'}},
    {'transaction': {**signed()['transaction'], 'signed': {**signed()['transaction']['signed'], 'algorithm': 'new'}}},
    {'transaction': {**signed()['transaction'], 'signed': {**signed()['transaction']['signed'], 'signature': None}}},
    signed(fields='token amount token'), signed(fields='token amount never_sent', never_sent=None),
    signed(fields='token card', card={'a': 1}),
    {'transaction': {**signed()['transaction'], 'note': '\ud800',
                     'signed': {**signed()['transaction']['signed'], 'fields': 'token note'}}},
], ids=['unsigned', 'another key', 'changed after', 'token not signed', 'not a signature', 'no such digest', 'empty',
        'a name repeated', 'a name not sent', 'not a plain value', 'half a character'])
def test_an_event_without_the_gateways_signature_is_refused_and_nothing_is_asked(
        client, invoice, gateway, django_capture_on_commit_callbacks, body):
    cash = _late(invoice, gateway, django_capture_on_commit_callbacks)
    answer = _receive(client, body)
    assert (answer.status_code, answer.json()['error']['code']) == (403, 'webhook_signature'), answer.content
    cash.refresh_from_db()
    assert cash.status == 'processing' and gateway.asked == [] and _balance(invoice) == Decimal('100')


@pytest.mark.parametrize('algorithm', ['sha1', 'sha256'])
def test_a_signed_event_settles_the_charge(client, invoice, gateway, django_capture_on_commit_callbacks, algorithm):
    cash = _late(invoice, gateway, django_capture_on_commit_callbacks)
    assert _receive(client, signed(algorithm=algorithm)).status_code == 200
    cash.refresh_from_db()
    assert cash.status == 'complete' and _balance(invoice) == Decimal('0')


def test_the_senders_list_of_names_cannot_make_the_check_large():
    """An unsigned 56 KB request made 140 MB: one 8,000-letter value, named 8,000 times (review, must-fix 1)."""
    import tracemalloc
    service = SpreedlyService('env', 'zz-secret', 'zz-gateway', signing_key=SIGNING_KEY)
    many = {f'f{n}': 'x' * 100 for n in range(5000)}
    for event in ({'token': 'x' * 8000, 'signed': {'algorithm': 'sha1', 'fields': 'token ' * 8000, 'signature': ''}},
                  {'token': 'x' * 8000, 'signed': {'algorithm': 'sha1', 'fields': 'token ' * 300, 'signature': ''}},
                  {'token': 't', **many, 'signed': {'algorithm': 'sha1', 'fields': 'token ' + ' '.join(many), 'signature': ''}}):
        tracemalloc.start()
        assert service.is_signed(event) is False
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        assert peak < 1_000_000, peak


def test_the_webhook_is_off_as_shipped(client, invoice, gateway, django_capture_on_commit_callbacks):
    """Bill, 2026-12-28, Q792: "off and say so. Turning it on is a support issue"."""
    from django.core.management import call_command
    from apps.sync.models import Connection
    call_command('seed_connections', only='conn-pay-spreedly', verbosity=0)
    stub = Connection.objects.get(ida='conn-pay-spreedly')
    assert stub.config['webhook_on'] is False
    said = stub.comments['public'][0]['text']
    assert 'OFF in this release' in said and 'WebClerk support' in said
    cash = _late(invoice, gateway, django_capture_on_commit_callbacks)
    gateway.webhook_on = False
    for body in (signed(), {}, {'transaction': 'x'}):
        answer = _receive(client, body)
        assert (answer.status_code, answer.json()['error']['code']) == (503, 'webhook_off'), answer.content
    cash.refresh_from_db()
    assert cash.status == 'processing' and gateway.asked == []


def test_an_event_is_refused_unread_and_no_key_is_opened_while_the_webhook_is_off(client, db, monkeypatch):
    """Review of fix/gates, G3: the body was parsed and the keys decrypted, and then it was refused."""
    from apps.sync.models import Connection
    from apps.sync.services import connections
    opened = []
    monkeypatch.setattr(connections, 'credentials', lambda conn: opened.append(conn.pk) or {})
    conn = Connection.objects.create(name='zz', type='api', status='active', config={'provider': 'spreedly'})
    for body in ('{"transaction": {"token": "txn-1"}}', 'not json', '[' * 5000):
        answer = _receive(client, body)
        assert (answer.status_code, answer.json()['error']['code']) == (503, 'webhook_off'), answer.content
    assert opened == []
    Connection.objects.filter(pk=conn.pk).update(config={'provider': 'spreedly', 'webhook_on': True})
    assert _receive(client, 'not json').json()['error']['code'] == 'webhook_not_set_up' and opened == [conn.pk]


def test_an_event_that_is_not_json_is_refused_when_the_webhook_is_on(client, gateway):
    answer = _receive(client, 'not json')
    assert (answer.status_code, answer.json()['error']['code']) == (400, 'invalid_json'), answer.content


def test_an_installed_connection_is_switched_off_and_says_so_once(db, capsys):
    from importlib import import_module
    from django.apps import apps
    from apps.sync.models import Connection
    forward = import_module('apps.sync.migrations.0019_card_events_are_off').forward
    old = Connection.objects.create(name='zz', type='api', config={'provider': 'spreedly', 'currency': 'USD'},
                                    comments={'public': [{'text': 'mine'}]})
    kept = Connection.objects.create(name='yy', type='api', config={'provider': 'spreedly', 'webhook_on': True})
    forward(apps, None)
    forward(apps, None)
    old.refresh_from_db(), kept.refresh_from_db()
    assert old.config == {'provider': 'spreedly', 'currency': 'USD', 'webhook_on': False}
    assert [c['text'][:4] for c in old.comments['public']] == ['mine', 'Paym']
    assert kept.config['webhook_on'] is True
    assert '0 given webhook_on = false, 0 told' in capsys.readouterr().out


@pytest.mark.parametrize('held, on', [({}, False), ({'webhook_on': False}, False), ({'webhook_on': True}, True)])
def test_the_switch_is_the_connections_and_missing_is_off(db, held, on):
    from apps.sync.models import Connection
    from apps.sync.services.connections import set_credentials
    conn = Connection(name='zz', type='api', status='active', config={'provider': 'spreedly', **held})
    set_credentials(conn, {'client_id': 'zz-env', 'client_secret': 'zz-secret', 'token': 'zz-gateway'})
    conn.save()
    assert takes_events() is on


@pytest.mark.parametrize('role, may', [('admin', True), ('accounting', False), ('sales', False), ('agent', False)])
def test_the_owner_and_an_admin_turn_it_on_and_nobody_else(client, django_user_model, role, may):
    import json
    from pathlib import Path
    from apps.core.models import Setting
    from apps.core.services.access import clear_cache
    from apps.sync.models import Connection
    shipped = next(s for s in json.loads((Path(__file__).resolve().parents[1] / 'init-bundle.json').read_text())['settings']
                   if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'connection')
    Setting.objects.filter(purpose='wc:model', parent_model='connection').delete()
    Setting.authorized_create(name='connection', purpose='wc:model', parent_model='connection', role='all', is_active=True,
                           security_level=1, config=shipped['config'])
    clear_cache()
    conn = Connection.objects.create(name='zz', type='api', status='paused', config={'provider': 'spreedly'})
    sign_in(client, django_user_model.objects.create_user(email='zz@wc.test', password='x', username='', role=role))
    answer = client.put(f'/wcapi/connection/{conn.pk}/', {'config': {'webhook_on': True}}, content_type='application/json')
    conn.refresh_from_db()
    assert (answer.status_code == 200, conn.config.get('webhook_on', False)) == (may, may), answer.content


def test_a_charge_with_no_answer_says_how_to_find_it_and_the_invoice_is_paid_by_hand(
        client, django_user_model, invoice, gateway, django_capture_on_commit_callbacks):
    """With the webhook off nothing settles it by itself: the Cash says charge-unknown and holds no money.
    A person records what the processor shows with cash~settle_charge (test_a_card_charge_is_settled_by_a_person); a save
    settles nothing, and the invoice may still be paid another way."""
    def silent(*a, **k):
        raise TimeoutError('no answer')
    gateway.purchase = silent
    cash = _payservice_cash(invoice)
    _pay(cash, django_capture_on_commit_callbacks)
    cash.refresh_from_db()
    assert cash.status == 'charge-unknown' and not cash.amount and _balance(invoice) == Decimal('100')
    assert f'wc3-{cash.pk}' in str(cash.comments['process'])
    sign_in(client, django_user_model.objects.create_user(email='zz@wc.test', password='x', username='', role='accounting'))
    for body in ({'status': 'complete'}, {'status': 'failed'}, {'amount': '100.00'}):
        client.put(f'/wcapi/cash/{cash.pk}/', body, content_type='application/json')
        cash.refresh_from_db()
        assert cash.status == 'charge-unknown' and not cash.amount, body
    by_hand = save_record(Actor.system(), {'model_name': 'cash', 'customer_id': invoice.customer_id, 'amount': '100.00',
                                           'method': 'card', 'gateway': 'manual'}).obj
    from apps.transactions.services.cash.cash_pending import apply_cash_to_invoice
    apply_cash_to_invoice(by_hand.pk, invoice.pk, Decimal('100.00'))
    assert _balance(invoice) == Decimal('0')


def test_with_no_signing_key_on_the_connection_every_event_is_refused_loudly(
        client, invoice, gateway, caplog, django_capture_on_commit_callbacks):
    cash = _late(invoice, gateway, django_capture_on_commit_callbacks)
    gateway.signing_key = ''
    for body in (signed(), signed(key='x'), {'transaction': {'token': 'txn-1'}}):
        answer = _receive(client, body)
        assert (answer.status_code, answer.json()['error']['code']) == (503, 'webhook_not_set_up')
        assert 'igning' not in answer.json()['message']              # a stranger is not told what is missing
    assert 'no signing key' in caplog.text and 'Workflow > Keys' in caplog.text
    assert [r.levelname for r in caplog.records if 'webhook' in r.getMessage()] == ['ERROR'] * 3
    cash.refresh_from_db()
    assert cash.status == 'processing' and gateway.asked == []


def test_the_signing_key_is_the_connections_and_no_gateway_secret_is_a_setting_of_the_server(db):
    from django.conf import settings
    from apps.sync.models import Connection
    from apps.sync.services.connections import set_credentials
    conn = Connection(name='zz', type='api', status='active', config={'provider': 'spreedly'})
    set_credentials(conn, {'client_id': 'zz-env', 'client_secret': 'zz-secret', 'token': 'zz-gateway'})
    conn.save()
    service = SpreedlyService.from_connection()                      # charging does not need it
    with pytest.raises(SigningKeyMissing):
        service.is_signed(signed()['transaction'])
    set_credentials(conn, {'signing_key': SIGNING_KEY})
    conn.save()
    service = SpreedlyService.from_connection()
    assert service.is_signed(signed()['transaction']) and not service.is_signed(signed(key='x')['transaction'])
    assert [n for n in dir(settings) if n.startswith(('SPREEDLY', 'STRIPE', 'PAYPAL'))] == []


def test_a_pay_with_another_method_is_sent_to_enter_cash(invoice, gateway):
    cash = _payservice_cash(invoice)
    with pytest.raises(Refused) as refused:
        verbs.run(Actor.system(), 'pay', 'cash', {'id': cash.pk, 'payment_method_token': 'pm-1', 'amount': '100.00', 'method': 'check'})
    assert refused.value.code == 'pay_method_is_card', refused.value.message
    assert 'recorded with Enter Cash' in refused.value.message and 'Add cash' not in refused.value.message
