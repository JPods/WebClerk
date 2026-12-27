"""A card payment goes through WebClerk's door (Bill, 2026-12-27, Q756 and Q757).

Q756: the card form's payment_method_token is let past the secret detector on the cash pay route, by that
name and that route only; everything else in the body, and that name anywhere else, is scanned as before.
What is then kept of the token is followed here, place by place.

Q757: a database built as an installation builds it lists the values the card path writes, so the screen's
two calls and the pay are not refused, for the accounting role as for an admin.

No test reaches Spreedly: the gateway is a fake, and no key is entered.
"""
import json
import random
import re
import string
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import connection

from apps.core.models.pending import Pending
from apps.transactions.models import Cash, Invoice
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
        'status': {'processing', 'complete', 'failed', 'refunded', 'partially-refunded'}}


def test_an_installation_lists_every_value_the_card_path_writes(installed):
    from apps.core.services import select_lists
    listed = select_lists.lists('cash')
    missing = {field: sorted(values - listed.get(field, frozenset())) for field, values in _card_path_writes().items()}
    assert not any(missing.values()), missing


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
    """Nothing loads them at an upgrade (migrate carries no list). `manage.py unpack_init_bundle` does:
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
