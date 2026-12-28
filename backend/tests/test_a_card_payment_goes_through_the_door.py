"""A card payment goes through WebClerk's door (Bill, 2026-12-27, Q756 and Q757).

Q756: the card form's payment_method_token is let past the secret detector on the cash pay route, by that
name and that route only; everything else in the body, and that name anywhere else, is scanned as before.
What is then kept of the token is followed here, place by place.

Q757: a database built as an installation builds it lists the values the card path writes, so the screen's
two calls and the pay are not refused, for the accounting role as for an admin.

Q771: the server decides that a payment through the pay route is by card, so none avoids the card surcharge.

Q770: it lists the other methods the program writes or offers too: small-balance, manual, fx-gain, fx-loss.

Q774: of a card a Cash keeps the last four digits, with the gateway's references to the charge and its refunds.

Q778: and the charge's authorization code, when the gateway gives one.

Q776: the gateway is not asked to retain the card it charges.

Q775: a card payment has one name, card; credit-card is on no list and in no record.

No test reaches Spreedly: the gateway is a fake, or the real client with its HTTP replaced; no key is entered.
"""
import importlib
import json
import random
import re
import string
from pathlib import Path

import pytest
import requests
from django.core.management import call_command
from django.db import connection

from apps.core.models.pending import Pending
from apps.transactions.models import Cash, Invoice
from apps.transactions.services.cash import cash_commands, spreedly_gateway
from tests.test_cash_commands import FakeGateway, invoice  # noqa: F401
from tests.utils import sign_in

pytestmark = pytest.mark.django_db
J = 'application/json'


def card_token(seed=7, n=26):
    """Shaped as the card form's: 26 letters and digits in both cases."""
    rnd = random.Random(seed)
    return ''.join(rnd.choice(string.ascii_letters + string.digits) for _ in range(n))


class Gateway(FakeGateway):
    """The fake of the cash tests, answering as Spreedly does: the payment method it charged comes back
    whole, its token with it."""

    def purchase(self, token, amount_cents, order_id=''):
        answer = super().purchase(token, amount_cents, order_id)
        answer['transaction']['payment_method'] = {'token': token, **CARD}
        return answer


#: What Spreedly says of the card beside its last four digits: none of it is kept.
#: The year is longer than any timestamp or amount: 2031 was found by chance in the time of an audit entry.
CARD = {'last_four_digits': '4242', 'card_type': 'zz-visa', 'month': 12, 'year': 20312031203120312031, 'fingerprint': 'fp' + 'a1' * 12}


@pytest.fixture
def spreedly(monkeypatch):
    """The real client, its HTTP replaced: Spreedly answers with `status` and a message that quotes the card's
    token, and names the card whole. {'status', 'succeeds', 'errors' (how a refusal is worded), 'keys', 'specific'
    (the end gateway's own fields)}"""
    says = {'status': 200, 'succeeds': True, 'errors': True, 'specific': {}, 'asked': [], 'sent': [],
            'keys': (card_token(31), card_token(32))}
    secret, gateway_token = says['keys']

    def request(method, url, json=None, **kw):
        says['asked'].append(url)
        says['sent'].append(json)
        asked = (json or {}).get('transaction') or {}
        token = asked.get('payment_method_token') or says.get('card')
        says['card'] = token
        message = f'The card {token} on {gateway_token} said so'
        body = {'transaction': {
            'token': f"txn-{len(says['asked'])}", 'gateway_transaction_id': f"gw-{len(says['asked'])}",
            'succeeded': says['succeeds'], 'state': 'succeeded' if says['succeeds'] else 'failed',
            'message': message, 'payment_method': {'token': token, **CARD},
            'gateway_specific_response_fields': says['specific']}}
        if says['status'] >= 400:
            body = {'errors': [{'message': message}]} if says['errors'] else {'said': message}
        answer = requests.Response()
        answer.status_code, answer._content = says['status'], globals()['json'].dumps(body).encode()
        return answer
    monkeypatch.setattr(spreedly_gateway.requests, 'request', request)
    monkeypatch.setattr(cash_commands, '_gateway',
                        lambda: spreedly_gateway.SpreedlyService('env', secret, gateway_token, currency='USD'))
    return says


@pytest.fixture
def gateway(monkeypatch):
    fake = Gateway()
    monkeypatch.setattr(cash_commands, '_gateway', lambda: fake)
    return fake


def _login(client, django_user_model, role):
    return sign_in(client, django_user_model.objects.create_user(
        email=f'zz-{role}@wc.test', password='x', username='', role=role))


def _card_cash(client, invoice):
    """The card form's two calls: a Cash for its id, then what it is for."""
    made = client.post('/wcapi/cash/', {}, content_type=J)
    assert made.status_code in (200, 201), made.content
    cash_id = made.json()['data']['id']
    saved = client.put(f'/wcapi/cash/{cash_id}/', {'purpose': 'connection-payservice', 'invoice_id': invoice.pk,
                                                   'method': 'card'}, content_type=J)
    assert saved.status_code == 200, saved.content
    return cash_id


def _pay(client, capture, cash_id, body):
    with capture(execute=True):
        return client.post(f'/wcapi/cash/{cash_id}/pay/', body, content_type=J)


BUNDLES = ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json')


def _dicts(node):
    """Every dict in a JSON document."""
    if isinstance(node, dict):
        yield node
    for held in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
        yield from _dicts(held)


def _rows_holding(text):
    """Every stored row, of every table, whose text holds `text`: [(table, the row as JSON)]."""
    held = []
    with connection.cursor() as cursor:
        for table in connection.introspection.table_names(cursor):
            cursor.execute(f'SELECT row_to_json(t)::text FROM "{table}" t WHERE position(%s in row_to_json(t)::text) > 0',
                           [str(text)])
            held += [(table, json.loads(row[0])) for row in cursor.fetchall()]
    return held


def _paths_holding(held, text, path=''):
    if isinstance(held, dict):
        return [p for k, v in held.items() for p in _paths_holding(v, text, f'{path}.{k}' if path else str(k))]
    if isinstance(held, list):
        return [p for i, v in enumerate(held) for p in _paths_holding(v, text, f'{path}[{i}]')]
    return [path] if text in str(held) else []


# ── Q756: the token passes by its name, on its route ──────────────────

def test_a_pay_with_the_card_forms_token_completes(client, django_user_model, invoice, gateway,
                                                   django_capture_on_commit_callbacks):
    _login(client, django_user_model, 'admin')
    cash_id, token = _card_cash(client, invoice), card_token()
    paid = _pay(client, django_capture_on_commit_callbacks, cash_id, {'amount': '100.00', 'payment_method_token': token})
    assert paid.status_code == 200, paid.content
    assert gateway.purchases == [(token, 10000, f'wc3-{cash_id}')]
    cash = Cash.objects.get(pk=cash_id)
    assert (cash.status, cash.purpose, cash.method) == ('complete', 'payment', 'card')
    assert cash.refs['card']['last4'] == '4242'


def test_the_same_name_on_any_other_route_is_refused(client, django_user_model, invoice, gateway):
    _login(client, django_user_model, 'admin')
    cash_id, token = _card_cash(client, invoice), card_token()
    body = {'amount': '100.00', 'payment_method_token': token}
    for method, path in (('put', f'/wcapi/cash/{cash_id}/'), ('post', '/wcapi/cash/'),
                         ('post', f'/wcapi/cash/{cash_id}/refund/'), ('post', f'/wcapi/cash/{cash_id}/pay'),
                         ('post', f'/wcapi/cash/{cash_id}/pay/x/'), ('post', f'/wcapi/invoice/{invoice.pk}/pay/'),
                         ('post', '/wcapi/cash/_receive/spreedly/')):
        answer = getattr(client, method)(path, body, content_type=J)
        assert answer.status_code == 422, (path, answer.status_code)
        assert answer.json()['error']['code'] == 'secret_detected', path
        assert token not in answer.content.decode(), path
    assert not gateway.purchases
    assert Cash.objects.get(pk=cash_id).status in (None, '', 'new')


@pytest.mark.parametrize('more, field', [
    ({'auth_token': card_token(11)}, 'auth_token'),
    ({'token': card_token(12)}, 'token'),
    ({'gateway_token': card_token(13)}, 'gateway_token'),
    ({'card': {'payment_method_token': card_token(14)}}, 'card.payment_method_token'),
])
def test_anything_else_in_the_pay_body_is_scanned_as_before(client, django_user_model, invoice, gateway, caplog,
                                                            django_capture_on_commit_callbacks, more, field):
    _login(client, django_user_model, 'admin')
    cash_id, token = _card_cash(client, invoice), card_token()
    answer = _pay(client, django_capture_on_commit_callbacks, cash_id,
                  {'amount': '100.00', 'payment_method_token': token, **more})
    assert answer.status_code == 422, answer.content
    assert answer.json()['error']['fields'] == [field]
    assert not gateway.purchases
    assert token not in answer.content.decode() and token not in caplog.text


def test_what_the_token_holds_is_still_read(client, django_user_model, invoice, gateway,
                                            django_capture_on_commit_callbacks):
    """Its name is not held against it. A key of another service pasted there is refused by its own shape,
    and anything but one text is scanned whole."""
    _login(client, django_user_model, 'admin')
    cash_id = _card_cash(client, invoice)
    for held in ('sk-ant-' + card_token(15, 40), {'token': card_token(16)}, [{'api_key': card_token(17)}]):
        answer = _pay(client, django_capture_on_commit_callbacks, cash_id, {'amount': '100.00', 'payment_method_token': held})
        assert answer.status_code == 422, (held, answer.content)
    assert not gateway.purchases


# ── Q756: where the token is after it is let in ───────────────────────

def _send_pay(client, cash_id, token, amount='10.00'):
    """The pay with real commits: the charge runs before the answer leaves, so the answer holds its message."""
    return client.post(f'/wcapi/cash/{cash_id}/pay/', {'amount': amount, 'payment_method_token': token}, content_type=J)


def _logged(caplog):
    return caplog.text + ''.join(str(vars(record)) for record in caplog.records)


@pytest.mark.django_db(transaction=True)
def test_the_token_is_kept_nowhere_and_shown_nowhere(client, django_user_model, invoice, spreedly, caplog):
    """A charge that completes, one the gateway declines, and one the pay refuses. The token is in no log
    line, no answer of the API (the pay's own message included), no Pending, not on its Cash and in no other
    row, though the gateway answered with it: it lives with the gateway, reached through the Connection (Bill, Q768)."""
    caplog.set_level('DEBUG')
    _login(client, django_user_model, 'admin')

    paid_id, paid_token = _card_cash(client, invoice), card_token(1)
    answers = [_send_pay(client, paid_id, paid_token, '60.00')]
    assert Cash.objects.get(pk=paid_id).status == 'complete'

    spreedly['succeeds'] = False
    declined_id, declined_token = _card_cash(client, invoice), card_token(2)
    answers.append(_send_pay(client, declined_id, declined_token))
    assert Cash.objects.get(pk=declined_id).status == 'failed'
    for answer in answers:                       # what this test reads holds the gateway's sentence
        assert answer.json()['data']['result']['message'] == 'The card [key removed] on [key removed] said so'

    refused_id, refused_token = _card_cash(client, invoice), card_token(3)
    answers.append(_send_pay(client, refused_id, refused_token, '999.00'))
    assert answers[-1].status_code == 400 and answers[-1].json()['error']['code'] == 'amount_exceeds_balance'

    for cash_id in (paid_id, declined_id, refused_id):
        answers += [client.get(f'/wcapi/cash/{cash_id}/'), client.get(f'/wcapi/invoice/{invoice.pk}/')]
    answers += [client.get('/wcapi/cash/'), client.get('/wcapi/pending/'), client.get('/wcapi/log/')]
    assert all(a.status_code == 200 for a in answers[:2] + answers[3:]), [a.status_code for a in answers]

    for token in (paid_token, declined_token, refused_token):
        assert token not in _logged(caplog)
        for answer in answers:
            assert token not in answer.content.decode(), answer.request['PATH_INFO']
    assert Pending.objects.filter(changes__cash_id=paid_id).exists()

    # The search finds what is kept: the gateway's token for the charge is on the Cash.
    charge = Cash.objects.get(pk=paid_id).gateway_transaction_id
    assert 'gateway_transaction_id' in _paths_holding(
        dict(_rows_holding(charge))[Cash._meta.db_table], charge)
    kept = {token: [(table, _paths_holding(row, token)) for table, row in _rows_holding(token)]
            for token in (paid_token, declined_token, refused_token)}
    assert kept == {paid_token: [], declined_token: [], refused_token: []}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('errors', [True, False], ids=['worded', 'unworded'])
@pytest.mark.parametrize('status, cash_status', [(500, 'charge-unknown'), (422, 'failed'), (200, 'failed')])
def test_a_refusal_that_quotes_the_token_is_passed_on_without_it(
        client, django_user_model, invoice, spreedly, caplog, status, cash_status, errors):
    """The gateway failing, refusing and declining, each in words that hold the card's token and the company's."""
    caplog.set_level('DEBUG')
    _login(client, django_user_model, 'admin')
    spreedly.update(status=status, succeeds=False, errors=errors)
    cash_id, token = _card_cash(client, invoice), card_token(4)
    answer = _send_pay(client, cash_id, token)
    assert answer.status_code == 200, answer.content
    cash = Cash.objects.get(pk=cash_id)
    assert cash.status == cash_status

    said = 'The card [key removed] on [key removed] said so'
    noted = [e['details'].get('message', '') for e in cash.metadata['audit_trail']]
    if status == 500:                            # it may have charged: kept for a person, and the payer told not to pay again
        told = answer.json()['data']['result']['message']
        assert said in noted[-1] and 'Do not pay again' in told and said not in told
    else:
        assert said in answer.json()['data']['result']['message']
    assert (said in caplog.text) == (status != 200)
    for held in (token, *spreedly['keys']):
        assert held not in _logged(caplog) and held not in answer.content.decode()
        assert _rows_holding(held) == []


def test_a_refund_and_a_look_at_a_card_say_no_token_either(spreedly, caplog):
    """The request of a refund does not name the card; its answer does. A payment method is asked for by its path."""
    caplog.set_level('DEBUG')
    service, token = cash_commands._gateway(), card_token(5)
    spreedly.update(card=token)
    assert token not in str(service.refund('txn-1', 100, full=False))
    spreedly.update(status=404)
    with pytest.raises(spreedly_gateway.SpreedlyError) as refused:
        service.redact_payment_method(token)
    assert token in spreedly['asked'][-1]
    assert token not in str(refused.value) and 'redact' in caplog.text and token not in _logged(caplog)


@pytest.mark.parametrize('errors', [True, False], ids=['worded', 'unworded'])
@pytest.mark.parametrize('status', [404, 422, 500])
@pytest.mark.parametrize('ask', [
    lambda service, txn: service.refund(txn, 100, full=False), lambda service, txn: service.refund(txn, 100, full=True),
    lambda service, txn: service.void(txn), lambda service, txn: service.show_transaction(txn)],
    ids=['credit', 'void then credit', 'void', 'look-up'])
def test_an_error_on_a_call_that_does_not_name_the_card_is_passed_on_without_its_token(
        spreedly, caplog, ask, status, errors):
    """Nothing here says which card it is: the token is known by its form. The transaction asked about may be named."""
    caplog.set_level('DEBUG')
    token, txn = card_token(6, 27), card_token(7, 27)
    spreedly.update(card=token, status=status, errors=errors)
    with pytest.raises(spreedly_gateway.SpreedlyError) as refused:
        ask(cash_commands._gateway(), txn)
    assert 'The card [key removed] on [key removed] said so' in str(refused.value)
    assert token not in _logged(caplog) and 'said so' in caplog.text and txn in caplog.text


def test_a_token_of_letters_only_is_taken_out_too(spreedly, caplog):
    """About one token in a hundred has no digit, and was logged, raised and stored (review of fix/card-finish, 2)."""
    caplog.set_level('DEBUG')
    token, txn = 'QwErTyUiOpAsDfGhJkLzXcVbNmQ', card_token(7, 27)
    assert spreedly_gateway._without_a_token(f'card {token} refused', f'/transactions/{txn}/credit.json') == \
        'card [key removed] refused'
    spreedly.update(card=token, status=422)
    with pytest.raises(spreedly_gateway.SpreedlyError) as refused:
        cash_commands._gateway().refund(txn, 100, full=False)
    assert token not in str(refused.value) and token not in _logged(caplog)


def test_a_token_the_answer_names_is_known_by_its_value_whatever_its_form(spreedly):
    """Where it came from says what it is: this one has no form of a token at all."""
    from unittest import mock
    said = {'errors': [{'message': 'card abc-def refused'}], 'transaction': {'payment_method': {'token': 'abc-def'}}}
    with mock.patch.object(spreedly_gateway.requests, 'request',
                           return_value=mock.Mock(status_code=422, json=lambda: said, text='')):
        with pytest.raises(spreedly_gateway.SpreedlyError, match=r'card \[key removed\] refused'):
            cash_commands._gateway().void('txn-1')


def test_a_sentence_keeps_its_words_and_the_transaction_asked_about():
    txn = card_token(7, 27)
    said = f'Transaction {txn} of order wc3-1234 is not refundable: code 20260101000000000000, unauthorizedtransaction'
    assert spreedly_gateway._without_a_token(said, f'/transactions/{txn}/credit.json') == said
    assert spreedly_gateway._worded_without_a_token(
        {'transaction': {'token': txn, 'message': f'no {txn}', 'response': {'message': None}}}, '/gateways/x') == {
            'transaction': {'token': txn, 'message': 'no [key removed]', 'response': {'message': None}}}


@pytest.mark.django_db(transaction=True)
def test_a_refund_the_gateway_refuses_in_words_with_the_token_keeps_it_nowhere(
        client, django_user_model, invoice, spreedly, caplog):
    caplog.set_level('DEBUG')
    _login(client, django_user_model, 'admin')
    cash_id, token = _card_cash(client, invoice), card_token(8)
    assert _send_pay(client, cash_id, token, '60.00').status_code == 200
    spreedly.update(status=422)
    refunded = client.post(f'/wcapi/cash/{cash_id}/refund/', {'amount_cents': 1000}, content_type=J)
    assert refunded.status_code == 200, refunded.content
    last = Cash.objects.get(pk=cash_id).metadata['audit_trail'][-1]
    assert last['action'] == 'refund_failed' and 'The card [key removed]' in last['details']['message']
    assert _rows_holding(token) == [] and token not in _logged(caplog) and token not in refunded.content.decode()


# ── a token that is not text ──────────────────────────────────────────

@pytest.mark.parametrize('held, code', [
    (12345, 'invalid'), (True, 'invalid'), (['zz'], 'invalid'), ({'a': 'zz'}, 'invalid'), ('   ', 'invalid'),
    (0, 'invalid'), ([], 'invalid'), ({}, 'invalid'), (False, 'invalid'), ('', 'required'), (None, 'required')])
def test_a_pay_whose_token_is_not_text_is_refused_and_says_what_to_send(
        client, django_user_model, invoice, gateway, django_capture_on_commit_callbacks, held, code):
    _login(client, django_user_model, 'admin')
    cash_id = _card_cash(client, invoice)
    answer = _pay(client, django_capture_on_commit_callbacks, cash_id, {'amount': '100.00', 'payment_method_token': held})
    assert (answer.status_code, answer.json()['error']['code']) == (400, f'payment_method_token_{code}'), answer.content
    assert 'card form' in answer.json()['message'] and not gateway.purchases
    assert Cash.objects.get(pk=cash_id).status in (None, '', 'new')


# ── Q776: the gateway is not asked to keep the card ───────────────────

@pytest.mark.django_db(transaction=True)
def test_a_charge_does_not_ask_the_gateway_to_retain_the_card(client, django_user_model, invoice, spreedly):
    """The one call of a pay is the purchase, and its body is these four things: Spreedly retains only when asked."""
    _login(client, django_user_model, 'admin')
    cash_id, token = _card_cash(client, invoice), card_token(8)
    assert _send_pay(client, cash_id, token, '60.00').status_code == 200
    assert Cash.objects.get(pk=cash_id).status == 'complete'
    [url], [body] = spreedly['asked'], spreedly['sent']
    assert url.endswith('/purchase.json')
    assert body == {'transaction': {'payment_method_token': token, 'amount': 6000, 'currency_code': 'USD',
                                    'order_id': f'wc3-{cash_id}'}}


def test_an_authorize_does_not_either_and_nothing_else_asks(spreedly):
    cash_commands._gateway().authorize(card_token(9), 100)
    assert set(spreedly['sent'][-1]['transaction']) == {'payment_method_token', 'amount', 'currency_code', 'order_id'}
    # The words a request to retain is made of, in the program's code (the docstring's own mention is not quoted).
    asks = re.compile(r"""["']retain_on_success["']|/retain\.json|retain_payment_method""")
    root = Path(spreedly_gateway.__file__).resolve().parents[4]
    code = [p for top in ('apps', 'common') for p in (root / top).rglob('*.py')]
    assert Path(spreedly_gateway.__file__).resolve() in code
    assert [str(p) for p in code if asks.search(p.read_text())] == []


# ── Q774: the last four and the references ────────────────────────────

def _of_the_card(cash):
    """Where the Cash's row holds each thing the gateway said: {what: [paths]}."""
    [row] = [row for table, row in _rows_holding(cash.uuid) if table == Cash._meta.db_table and row['id'] == cash.pk]
    return {name: _paths_holding(row, text) for name, text in {
        'charge': cash.gateway_transaction_id, 'processor': cash.gateway_payment_intent_id,
        'type': CARD['card_type'], 'fingerprint': CARD['fingerprint'], 'year': str(CARD['year']),
        'code': 'ZQ7K2X', 'funding': 'zz-credit'}.items()}


@pytest.mark.django_db(transaction=True)
def test_a_cash_keeps_the_last_four_the_references_and_the_code_and_nothing_else_of_the_card(
        client, django_user_model, invoice, spreedly):
    _login(client, django_user_model, 'admin')
    spreedly['specific'] = {'stripe': {'authorization_code': 'ZQ7K2X', 'card_funding': 'zz-credit'}}
    kept = {'last4': '4242', 'auth_code': 'ZQ7K2X'}
    paid_id = _card_cash(client, invoice)
    _send_pay(client, paid_id, card_token(6), '60.00')
    spreedly['succeeds'] = False
    declined_id = _card_cash(client, invoice)
    _send_pay(client, declined_id, card_token(7))

    expected = {'charge': ['gateway_transaction_id'], 'processor': ['gateway_payment_intent_id'],
                'code': ['refs.card.auth_code'], 'funding': [],
                'type': [], 'fingerprint': [], 'year': []}
    for cash_id, status in ((paid_id, 'complete'), (declined_id, 'failed')):
        cash = Cash.objects.get(pk=cash_id)
        assert cash.status == status and cash.refs['card'] == kept
        # How it ended and why (L2b-048), and nothing of the card or its token (Q585 is open).
        assert cash.gateway_response['succeeded'] is (status == 'complete') and cash.gateway_response['message']
        assert set(cash.gateway_response) <= {'succeeded', 'state', 'message'}
        [ended] = [e for e in cash.metadata['audit_trail'] if e['action'] in ('gateway_failed', 'gateway_completed')]
        assert status == 'complete' or ended['details']['message'] == cash.gateway_response['message']
        assert _of_the_card(cash) == expected

    spreedly['succeeds'] = True
    refunded = client.post(f'/wcapi/cash/{paid_id}/refund/', {'amount_cents': 2000}, content_type=J)
    assert refunded.status_code == 200, refunded.content
    cash = Cash.objects.get(pk=paid_id)
    [refund] = cash.metadata['refunds']
    assert cash.status == 'partially-refunded' and cash.refs['card'] == kept
    assert _of_the_card(cash) == expected
    [row] = [row for table, row in _rows_holding(refund['event_id']) if table == Cash._meta.db_table]
    assert _paths_holding(row, refund['event_id']) == ['metadata.refunds[0].event_id']
    assert not _rows_holding(CARD['fingerprint']) and not _rows_holding(CARD['card_type'])


# ── Q778: the authorization code ──────────────────────────────────────

#: Each place Spreedly's gateway guides document one, below gateway_specific_response_fields.
AUTH_CODE_PLACES = """
adyen.auth_code adyen_checkout.auth_code airwallex.authorization_code authorize_net.authorization_code
bambora_na.auth_code barclaycard_smartpay.auth_code beanstream.auth_code braintree.processor_authorization_code
bridge_pay.auth_code card_connect.auth_code commerce_hub.approval_code connex_pay.auth_code
cyber_source.authorization_code cyber_source_rest.authorization_code decidir.card_authorization_code
decidir_plus.card_authorization_code ebanx.transaction_status.authcode ecrypt.auth_code elavon.approval_code
first_pay.auth_code forte.authorization_code global_collect.authorisation_code ipg.approval_code
iveri.authorisation_code kushki.approval_code mercado_pago.authorization_code moneris.auth_code
moneris_rest.auth_code niubiz.authorization_code nmi.authcode nomu_pay.result_details.AuthCode
optimal_payments.auth_code orbital.auth_code pay_dot_com.underlying_network_details.visa.auth_code
pay_trace.approval_code payment_express.auth_code paymentez.authorization_code payplus.approval_number
paysafe.auth_code payu_latam.authorization_code realex.authcode redsys.ds_response_authorisation_code
safe_charge.auth_code stripe.authorization_code stripe_payment_intents.authorization_code
tns.authorization_code usa_epay.auth_code visanet_peru.cod_autoriza wompi.authorization_code
""".split()


def _at(place, code):
    """{'a': {'b': code, ...}} for 'a.b', with a neighbour that is not the code beside it."""
    for depth, name in enumerate(reversed(place.split('.'))):
        code = {name: code} if depth else {'response_code': 'zz-00', name: code}
    return code


def test_every_documented_place_is_tested_and_no_other_is_read():
    assert sorted(f'{gateway}.{path}' for gateway, path in spreedly_gateway._AUTH_CODE_AT.items()) == sorted(
        AUTH_CODE_PLACES)


@pytest.mark.parametrize('place', AUTH_CODE_PLACES)
def test_the_authorization_code_is_kept_in_one_leaf(client, django_user_model, invoice, spreedly, caplog, place,
                                                    django_capture_on_commit_callbacks):
    """From where that gateway's guide puts it, to refs.card.auth_code and nowhere else; and in no log line."""
    caplog.set_level('DEBUG')
    _login(client, django_user_model, 'admin')
    code = 'ZQ7K2X'
    spreedly['specific'] = _at(place, code)
    cash_id = _card_cash(client, invoice)
    assert _pay(client, django_capture_on_commit_callbacks, cash_id,
                {'amount': '60.00', 'payment_method_token': card_token(21)}).status_code == 200
    cash = Cash.objects.get(pk=cash_id)
    assert cash.status == 'complete' and 'last4' not in cash.gateway_response
    assert cash.refs['card'] == {'last4': '4242', 'auth_code': code}
    [row] = [row for table, row in _rows_holding(code) if table == Cash._meta.db_table]
    assert _paths_holding(row, code) == ['refs.card.auth_code']
    assert code not in _logged(caplog) and not _rows_holding('zz-00')


@pytest.mark.parametrize('specific', [
    {}, None, {'stripe': {}}, {'stripe': None}, {'stripe': {'authorization_code': None}},
    {'stripe': {'authorization_code': ' '}}, {'stripe': {'authorization_code': {'code': 'ZQ7K2X'}}},
    {'stripe': {'auth_code': 'ZQ7K2X'}}, {'sage_pay': {'vps_auth_code': 'ZQ7K2X', 'bank_auth_code': 'ZQ7K2Y'}},
    {'zz_gateway': {'authorization_code': 'ZQ7K2X'}}, {'pay_dot_com': {'underlying_network_details': 'visa'}},
], ids=str)
def test_no_code_where_it_is_documented_leaves_no_leaf(client, django_user_model, invoice, spreedly, specific,
                                                       django_capture_on_commit_callbacks):
    """Not the transaction's token, nor a value at a place no guide names, stands in for it."""
    _login(client, django_user_model, 'admin')
    spreedly['specific'] = specific
    cash_id = _card_cash(client, invoice)
    _pay(client, django_capture_on_commit_callbacks, cash_id, {'amount': '60.00', 'payment_method_token': card_token(22)})
    cash = Cash.objects.get(pk=cash_id)
    assert cash.status == 'complete' and cash.refs['card'] == {'last4': '4242'}
    assert not _rows_holding('ZQ7K2')


@pytest.mark.parametrize('code', ['381111', 'IJK2DZ', 'PPS009', '12AB12AB', '0621514D', 'BaqFSnLKKLoZ7EfcEkj540VkxFr'])
def test_a_kept_code_is_not_taken_for_a_secret(client, django_user_model, invoice, spreedly, code,
                                               django_capture_on_commit_callbacks):
    """The codes Spreedly's guides show. The nightly sweep scans a row as one text; a save scans it leaf by leaf."""
    from apps.core.utils.secret_guard import scan, scan_obj
    _login(client, django_user_model, 'admin')
    spreedly['specific'] = {'stripe': {'authorization_code': code}}
    cash_id = _card_cash(client, invoice)
    _pay(client, django_capture_on_commit_callbacks, cash_id, {'amount': '60.00', 'payment_method_token': card_token(23)})
    [row] = [row for table, row in _rows_holding(code) if table == Cash._meta.db_table]
    assert row['refs']['card']['auth_code'] == code
    assert scan(json.dumps(row)) == [] and scan_obj(row) == []


def test_a_gateway_answer_put_on_a_cash_keeps_nothing_of_the_card_but_its_last_four():
    assert Cash.sanitize_gateway_response({'status': 'ok', 'card': {
        'last4': '4242', 'brand': 'visa', 'exp_month': 12, 'exp_year': 2031, 'fingerprint': 'fp'}}) == {
            'status': 'ok', 'card': {'last4': '4242'}}


def test_the_shipped_token_rule_says_what_is_kept():
    """In one place, the Spreedly Connection's stub; an upgrade's text is the same (transactions 0083). No package
    file carries another, nor the Settings that held the gateway list."""
    from apps.core.management.commands.seed_connections import CONNECTIONS
    [stub] = [spec for spec in CONNECTIONS if spec['config'].get('provider') == 'spreedly']
    rule = stub['config']['token_rule']
    assert rule == importlib.import_module(
        'apps.transactions.migrations.0083_the_token_rule_says_what_is_kept').NEW
    assert rule['store'] == ['last4', 'gateway_transaction_id', 'gateway_payment_intent_id', 'refunds.event_id',
                             'auth_code']
    backend = Path(__file__).resolve().parents[1]
    for path in (*(backend / name for name in BUNDLES), backend.parent / 'settings-bundle.json'):
        package = json.loads(path.read_text())
        assert not [held for held in _dicts(package) if {'token_rule', 'payment_gateway'} & set(held)], path
        assert not re.search(r'wc:(cash|payment)_gateway', path.read_text()), path


# ── Q771: the pay is by card, whatever anyone sends ───────────────────

@pytest.fixture
def dual_pricing(db):
    """3.5% on a card, as the seed ships it, turned on."""
    from apps.core.models import Setting
    Setting.authorized_get_or_create(purpose='wc:dual_pricing', parent_model='setting', defaults={'ida': 'zz-dual'})
    Setting.objects.filter(purpose='wc:dual_pricing').update(
        is_active=True, config={'enabled': True, 'card_rate': 3.5, 'apply_before_tax': False})


@pytest.mark.parametrize('method', ['check', 'cash', 'debit', 'credit-card', ['check'], {'value': 'check'}])
def test_a_pay_that_names_another_method_is_refused_and_nothing_is_charged(
        client, django_user_model, invoice, gateway, dual_pricing, django_capture_on_commit_callbacks, method):
    _login(client, django_user_model, 'admin')
    cash_id, token = _card_cash(client, invoice), card_token()
    refused = _pay(client, django_capture_on_commit_callbacks, cash_id,
                   {'amount': '100.00', 'payment_method_token': token, 'method': method})
    assert refused.status_code == 400, refused.content
    error = refused.json()['error']
    assert error['code'] == 'pay_method_is_card' and 'the pay sets the method itself' in refused.content.decode()
    assert not gateway.purchases
    cash = Cash.objects.get(pk=cash_id)
    assert cash.status in (None, '', 'new') and 'payservice' not in (cash.metadata or {})
    assert Invoice.objects.get(pk=invoice.pk).totals['balance'] == 100.0


@pytest.mark.parametrize('saved_as', ['card', 'check'])
@pytest.mark.parametrize('sent', [{}, {'method': 'card'}, {'method': ''}])
def test_with_dual_pricing_on_a_card_pay_carries_the_surcharge(
        client, django_user_model, invoice, gateway, dual_pricing, django_capture_on_commit_callbacks, sent, saved_as):
    """The Cash's own method, saved before the pay, does not exempt it either."""
    _login(client, django_user_model, 'admin')
    cash_id, token = _card_cash(client, invoice), card_token()
    Cash.objects.filter(pk=cash_id).update(method=saved_as)
    paid = _pay(client, django_capture_on_commit_callbacks, cash_id,
                {'amount': '100.00', 'payment_method_token': token, 'charged': 103.5, **sent})
    assert paid.status_code == 200, paid.content
    assert gateway.purchases == [(token, 10350, f'wc3-{cash_id}')]
    cash = Cash.objects.get(pk=cash_id)
    assert (cash.status, cash.method, float(cash.amount), float(cash.fee_amount)) == ('complete', 'card', 103.5, 3.5)
    assert Invoice.objects.get(pk=invoice.pk).totals['balance'] == 0.0


# ── Q757: an installation lists what the card path writes ─────────────

@pytest.fixture
def installed(db):
    """A database built the way install.sh builds one."""
    from apps.core.models import Setting
    # What conftest gives a test database and an install does not have; what migrate makes stays.
    Setting.objects.filter(purpose__in=('wc:model', 'wc:company_profile')).delete()
    call_command('seed_freshstart', verbosity=0)
    call_command('unpack_init_bundle', verbosity=0)
    yield
    from apps.core.services import definition
    definition.clear()          # the lists read here are rolled back with the test; the cache is not


def _card_path_writes():
    """{field: the values cash_commands.py sets on a Cash}, read from the code: a value it starts to write
    is asked of the lists here, by name."""
    source = Path(cash_commands.__file__).read_text()
    writes = {field: set(re.findall(r"""(?:=|\bor|\belse)\s*'([a-z-]+)'""", ' '.join(lines)))
              for field in ('status', 'method', 'gateway', 'purpose')
              for lines in [re.findall(rf'^\s*cash\.{field} (= .*)$', source, re.M)]}
    writes['purpose'] |= {cash_commands.PAYSERVICE, cash_commands.PAYMENT}
    return writes


def test_the_card_path_writes_what_this_test_says_it_does():
    assert _card_path_writes() == {
        'purpose': {'connection-payservice', 'payment'}, 'method': {'card'}, 'gateway': {'spreedly'},
        'status': {'processing', 'complete', 'failed', 'refunded', 'partially-refunded', 'refund-unknown', 'charge-unknown'}}


def test_an_installation_lists_every_value_the_card_path_writes(installed):
    from apps.core.services import select_lists
    listed = select_lists.lists('cash')
    missing = {field: sorted(values - listed.get(field, frozenset())) for field, values in _card_path_writes().items()}
    assert not any(missing.values()), missing


def _methods_of_the_program():
    """The methods the rest of the program writes, offers or posts by, read from the code."""
    from apps.accounts.services.journalize import ADJUSTMENT_ROLES
    from apps.transactions.services.cash import invoice_commands
    from apps.transactions.services.cash.cash_pending import ADJUSTMENT_METHODS
    default = re.findall(r"ctx\.data\.get\('method'\) or '([a-z-]+)'", Path(invoice_commands.__file__).read_text())
    dialog = (Path(__file__).resolve().parents[2] /
              'frontend/src/apps/transactions/components/AddCashDialog.tsx').read_text()
    offered = re.findall(r"^  \{ value: '([a-z-]+)', label:", dialog, re.M)
    assert default == ['manual'] and {'check', 'small-balance'} <= set(offered)
    return {*ADJUSTMENT_METHODS, *ADJUSTMENT_ROLES, *default, *offered}


def test_an_installation_lists_every_method_the_program_writes_or_offers(installed):
    from apps.core.services import select_lists
    methods = _methods_of_the_program()
    assert {'small-balance', 'manual', 'fx-gain', 'fx-loss'} <= methods
    assert not methods - select_lists.lists('cash')['method']


@pytest.mark.parametrize('sent, kept', [({'method': 'small-balance'}, 'small-balance'), ({}, 'manual')])
def test_on_an_installation_accounting_adds_cash_by_each_of_them(client, django_user_model, installed, invoice, sent, kept):
    from apps.core.services import access
    Invoice.objects.filter(pk=invoice.pk).update(security_level=access.NEW_RECORD_LEVEL)
    _login(client, django_user_model, 'accounting')
    added = client.post(f'/wcapi/invoice/{invoice.pk}/add_cash/', {'amount': '5.00', **sent}, content_type=J)
    assert added.status_code == 200, added.content
    assert Cash.objects.get(invoice_id=invoice.pk).method == kept


def test_on_an_installation_accounting_takes_a_card_payment(client, django_user_model, installed, invoice, gateway,
                                                            django_capture_on_commit_callbacks):
    """Parts one and two together: the screen's two calls, then the pay, as the accounting role. Then a card
    the gateway declines, and a refund of the first: each status the path writes, on the installation's lists."""
    from apps.core.services import access
    # The fixture's invoice is made past the door, at level 0, which only an admin reads: as the door saves one.
    Invoice.objects.filter(pk=invoice.pk).update(security_level=access.NEW_RECORD_LEVEL)
    _login(client, django_user_model, 'accounting')
    cash_id, token = _card_cash(client, invoice), card_token()
    paid = _pay(client, django_capture_on_commit_callbacks, cash_id, {'amount': '60.00', 'payment_method_token': token})
    assert paid.status_code == 200, paid.content
    assert paid.json()['data']['result']['status'] == 'processing'
    cash = Cash.objects.get(pk=cash_id)
    assert (cash.status, cash.purpose, cash.method, cash.gateway) == ('complete', 'payment', 'card', 'spreedly')
    assert Invoice.objects.get(pk=invoice.pk).totals['balance'] == 40.0

    gateway.succeeds = False
    declined_id = _card_cash(client, invoice)
    declined = _pay(client, django_capture_on_commit_callbacks, declined_id,
                    {'amount': '40.00', 'payment_method_token': card_token(2)})
    assert declined.status_code == 200, declined.content
    assert Cash.objects.get(pk=declined_id).status == 'failed'
    assert Invoice.objects.get(pk=invoice.pk).totals['balance'] == 40.0

    with django_capture_on_commit_callbacks(execute=True):
        refunded = client.post(f'/wcapi/cash/{cash_id}/refund/', {'amount_cents': 2000}, content_type=J)
    assert refunded.status_code == 200, refunded.content
    assert Cash.objects.get(pk=cash_id).status == 'partially-refunded'
    with django_capture_on_commit_callbacks(execute=True):
        refunded = client.post(f'/wcapi/cash/{cash_id}/refund/', {}, content_type=J)
    assert refunded.status_code == 200, refunded.content
    assert Cash.objects.get(pk=cash_id).status == 'refunded'
    # A person can still save a Cash the card path has finished with: its status is on the list.
    noted = client.put(f'/wcapi/cash/{cash_id}/', {'reference_number': 'zz-1'}, content_type=J)
    assert noted.status_code == 200, noted.content


def test_an_installation_from_before_gets_the_values_when_its_admin_loads_the_init_file_again(installed):
    """An upgrade gets them from transactions 0080 (below). `manage.py unpack_init_bundle` brings them too:
    a list both carry becomes the union, so the owner's own values and labels stay."""
    from apps.core.models import Setting
    from apps.core.services import definition, select_lists
    writes = _card_path_writes()
    cash = Setting.objects.get(purpose='wc:model', parent_model='cash')
    lists = cash.config['selectlists']
    older = {field: [o for o in lists[field] if o['value'] not in writes[field] or o['value'] in ('complete', 'spreedly')]
             for field in writes}
    older['method'].append({'value': 'zz-barter', 'label': 'Barter (ours)'})
    Setting.objects.filter(pk=cash.pk).update(config={**cash.config, 'selectlists': {**lists, **older}})
    definition.clear('cash')
    assert not {'card', 'payment', 'processing'} & set().union(*select_lists.lists('cash').values())

    call_command('unpack_init_bundle', verbosity=0)
    definition.clear('cash')
    listed = select_lists.lists('cash')
    assert not any(values - listed[field] for field, values in writes.items())
    assert select_lists.labels('cash')['method']['zz-barter'] == 'Barter (ours)'


#: The three lists as every package shipped them until 2026-12-27, `complete` twice among them, and the
#: company's own values: one between two shipped ones, one relabelled, one at the end.
BEFORE = {
    'purpose': [{'label': 'Ours', 'value': 'user-defined'}, {'label': 'Raffle', 'value': 'zz-raffle'}],
    'method': [{'label': label, 'value': value} for value, label in (
        ('check', 'Check'), ('ach', 'ACH'), ('wire', 'Wire'), ('zz-barter', 'Barter (ours)'),
        ('credit-card', 'Credit Card'), ('cash', 'Cash'), ('other', 'Other'), ('discount', 'discount'),
        ('write-off', 'write-off'), ('credit-transfer', 'Credit transfer'))],
    'status': [{'label': label, 'value': label.lower()} for label in (
        'New', 'draft', 'open', 'approved', 'released', 'partial', 'complete', 'void', 'active', 'applied',
        'Complete', 'pending', 'delete')],
}
ADDED = {'purpose': ['connection-payservice', 'payment'],
         'method': ['small-balance', 'manual', 'fx-gain', 'fx-loss'],
         'status': ['processing', 'failed', 'refunded', 'partially-refunded', 'refund-unknown', 'charge-unknown']}


CARD_OPTION = {'label': 'card', 'value': 'card'}


@pytest.fixture
def upgrade(db):
    """(the cash definition's lists set to these, and any other part of it; what it is after the migration's function)."""
    from django.apps import apps
    from apps.core.models import Setting
    from apps.core.services import definition
    forwards = [importlib.import_module(f'apps.transactions.migrations.{name}').forward for name in (
        '0080_cash_lists_what_the_program_writes', '0089_cash_lists_a_refund_nobody_answered')]
    cash = Setting.objects.filter(purpose='wc:model', parent_model='cash')

    def run(lists=None, **more):
        if lists is not None:
            cash.update(config={**cash.get().config, 'selectlists': lists, **more})
        for forward in forwards:
            forward(apps, None)
        definition.clear('cash')
        return getattr(cash.first(), 'config', None)
    yield run
    definition.clear()


def test_an_upgrade_by_migrate_alone_lists_what_the_program_writes(upgrade):
    from apps.core.services import select_lists
    category = [{'label': 'Deposit', 'value': 'deposit', 'expense': False}]
    config = upgrade({**BEFORE, 'category': category})
    # The company's lists as they were, credit-card now card in its place (Q775), then the values they did not
    # have; no other list changes.
    before = {**BEFORE, 'method': [CARD_OPTION if o['value'] == 'credit-card' else o for o in BEFORE['method']]}
    assert config['selectlists'] == {'category': category, **{
        field: [*before[field], *({'label': v, 'value': v} for v in values)] for field, values in ADDED.items()}}
    listed = select_lists.lists('cash')
    assert not any(_card_path_writes()[field] - listed[field] for field in ADDED)
    assert not _methods_of_the_program() - listed['method']
    assert upgrade() == config, 'a second run changes nothing'


def test_the_upgrade_adds_only_what_is_missing(upgrade):
    """A value the company added itself, when a save asked, stays where it is with its label."""
    ours = [{'label': 'Card (ours)', 'value': 'card'}, {'label': 'By hand', 'value': 'manual'}, *BEFORE['method']]
    config = upgrade({**BEFORE, 'method': ours})
    assert config['selectlists']['method'] == [
        *(o for o in ours if o['value'] != 'credit-card'),
        *({'label': v, 'value': v} for v in ('small-balance', 'fx-gain', 'fx-loss'))]


def test_the_upgrade_leaves_card_alone_on_every_list_of_the_method(upgrade):
    """Q775. In place where card was not listed, dropped where it was; the company's own label stays."""
    offered = [{'label': 'Check', 'value': 'check'}, {'label': 'Plastic (ours)', 'value': 'credit-card'}, 'zz-barter']
    layout = {'form': {'fields': [{'field': 'method', 'options': ['credit-card', 'check']},
                                  {'field': 'category', 'options': ['credit-card']}]}}
    config = upgrade({**BEFORE, 'method': offered}, layout=layout, behaviors={
        'method': {'type': 'select', 'options': [{'label': 'Card', 'value': 'card'}, {'label': 'Credit Card', 'value': 'credit-card'}]},
        'terms': {'options': ['credit-card']}})
    assert config['selectlists']['method'][:3] == [
        offered[0], {'label': 'Plastic (ours)', 'value': 'card'}, 'zz-barter']
    assert [o['value'] for o in config['selectlists']['method'][3:]] == ADDED['method']
    assert config['behaviors'] == {'method': {'type': 'select', 'options': [{'label': 'Card', 'value': 'card'}]},
                                   'terms': {'options': ['credit-card']}}
    assert config['layout'] == {'form': {'fields': [{'field': 'method', 'options': ['card', 'check']},
                                                    {'field': 'category', 'options': ['credit-card']}]}}
    assert upgrade() == config, 'a second run changes nothing'


def test_the_upgrade_makes_no_list_and_no_definition(upgrade):
    """What is not there comes from the init file, as on a new installation."""
    from apps.core.models import Setting
    assert upgrade({'status': [], 'category': []})['selectlists'] == {'status': [], 'category': []}
    Setting.objects.filter(purpose='wc:model', parent_model='cash').delete()
    assert upgrade() is None


def test_the_upgrade_changes_nothing_where_the_package_brought_the_values(installed, upgrade):
    from apps.core.models import Setting
    shipped = Setting.objects.get(purpose='wc:model', parent_model='cash').config
    assert upgrade() == shipped


def test_no_package_file_names_credit_card():
    """Q775: "card only". The older settings file at the repository's root spelled it with "_"."""
    backend = Path(__file__).resolve().parents[1]
    for path in (*(backend / name for name in BUNDLES), backend.parent / 'settings-bundle.json'):
        shipped = json.loads(path.read_text())
        [cash] = [s for s in shipped['settings'] if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'cash']
        for offered in (cash['config']['selectlists']['method'], cash['config']['behaviors']['method']['options']):
            assert [o['value'] for o in offered].count('card') == 1, path
        assert not [p for p in _paths_holding(shipped, 'credit-card') + _paths_holding(shipped, 'credit_card')], path


@pytest.mark.parametrize('name', BUNDLES)
def test_the_shipped_cash_status_list_names_each_value_once(name):
    shipped = json.loads((Path(__file__).resolve().parents[1] / name).read_text())['settings']
    [cash] = [s for s in shipped if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'cash']
    values = [o['value'] for o in cash['config']['selectlists']['status']]
    assert 'complete' in values and len(values) == len(set(values)), values
