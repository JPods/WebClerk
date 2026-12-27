"""A card payment goes through WebClerk's door (Bill, 2026-12-27, Q756).

Q756: the card form's payment_method_token is let past the secret detector on the cash pay route, by that
name and that route only; everything else in the body, and that name anywhere else, is scanned as before.
What is then kept of the token is followed here, place by place.

No test reaches Spreedly: the gateway is a fake, and no key is entered.
"""
import json
import random
import string

import pytest
from django.db import connection

from apps.core.models.pending import Pending
from apps.transactions.models import Cash
from apps.transactions.services.cash import cash_commands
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
        answer['transaction']['payment_method'] = {
            'token': token, 'last_four_digits': '4242', 'card_type': 'visa', 'month': 12, 'year': 2031,
            'fingerprint': 'fp' + 'a1' * 12}
        return answer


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


def _rows_holding(text):
    """Every stored row, of every table, whose text holds `text`: [(table, the row as JSON)]."""
    held = []
    with connection.cursor() as cursor:
        for table in connection.introspection.table_names(cursor):
            cursor.execute(f'SELECT row_to_json(t)::text FROM "{table}" t WHERE position(%s in row_to_json(t)::text) > 0',
                           [text])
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

def test_the_token_is_kept_in_one_place_and_shown_in_none(client, django_user_model, invoice, gateway, caplog,
                                                          django_capture_on_commit_callbacks):
    """A charge that completes, one the gateway declines, and one the pay refuses. The token is in no log
    line, no answer of the API, no Pending and no other row: only on its own Cash at refs.card.pm_token, the
    gateway's reference to the card (spreedly_gateway.py, TOKEN RULE), and there only after the gateway
    answered with it."""
    caplog.set_level('DEBUG')
    _login(client, django_user_model, 'admin')
    answers = []

    paid_id, paid_token = _card_cash(client, invoice), card_token(1)
    answers.append(_pay(client, django_capture_on_commit_callbacks, paid_id,
                        {'amount': '60.00', 'payment_method_token': paid_token}))
    assert Cash.objects.get(pk=paid_id).status == 'complete'

    gateway.succeeds = False
    declined_id, declined_token = _card_cash(client, invoice), card_token(2)
    answers.append(_pay(client, django_capture_on_commit_callbacks, declined_id,
                        {'amount': '10.00', 'payment_method_token': declined_token}))
    assert Cash.objects.get(pk=declined_id).status == 'failed'

    refused_id, refused_token = _card_cash(client, invoice), card_token(3)
    answers.append(_pay(client, django_capture_on_commit_callbacks, refused_id,
                        {'amount': '999.00', 'payment_method_token': refused_token}))
    assert answers[-1].status_code == 400 and answers[-1].json()['error']['code'] == 'amount_exceeds_balance'

    for cash_id in (paid_id, declined_id, refused_id):
        answers += [client.get(f'/wcapi/cash/{cash_id}/'), client.get(f'/wcapi/invoice/{invoice.pk}/')]
    answers += [client.get('/wcapi/cash/'), client.get('/wcapi/pending/'), client.get('/wcapi/log/')]
    assert all(a.status_code == 200 for a in answers[:2] + answers[3:]), [a.status_code for a in answers]

    for token in (paid_token, declined_token, refused_token):
        assert token not in caplog.text
        for answer in answers:
            assert token not in answer.content.decode(), answer.request['PATH_INFO']
    assert Pending.objects.filter(changes__cash_id=paid_id).exists()

    kept = {token: [(table, _paths_holding(row, token)) for table, row in _rows_holding(token)]
            for token in (paid_token, declined_token, refused_token)}
    assert kept == {paid_token: [(Cash._meta.db_table, ['refs.card.pm_token'])],
                    declined_token: [(Cash._meta.db_table, ['refs.card.pm_token'])],
                    refused_token: []}
