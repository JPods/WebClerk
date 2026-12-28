"""A card is charged in the Connection's currency or not at all (Bill, 2026-12-28, Q791), and the payer sees the
surcharge before the charge, with none on a debit card (Q793: "yes to both")."""
import json

import pytest

from apps.core.services import verbs
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.transactions.models import Cash, Invoice
from apps.transactions.services.cash import cash_commands, spreedly_gateway as sg
from tests.test_a_card_payment_goes_through_the_door import J, _card_cash, _login, card_token, dual_pricing  # noqa: F401
from tests.test_cash_commands import _payservice_cash, gateway, invoice  # noqa: F401

pytestmark = pytest.mark.django_db


def _pay(cash, capture, **body):
    with capture(execute=True):
        return verbs.run(Actor.system(), 'pay', 'cash',
                         {'id': cash.pk, 'payment_method_token': 'pm-1', 'amount': '100.00', **body})


def _preview(cash, amount='100.00'):
    return run_command(Actor.system(), 'charge_preview', 'cash', cash.pk, {'payment_method_token': 'pm-1', 'amount': amount})


# ── Q791 ──────────────────────────────────────────────────────────────

def test_the_connections_currency_is_what_is_sent(monkeypatch):
    sent = []

    def request(method, url, json=None, **kw):
        sent.append(json)
        answer = sg.requests.Response()
        answer.status_code, answer._content = 200, b'{"transaction": {"succeeded": true}}'
        return answer
    monkeypatch.setattr(sg.requests, 'request', request)
    sg.SpreedlyService('env', 'zz-secret', 'zz-gateway', currency='CAD').purchase('pm-1', 100)
    assert sent[0]['transaction']['currency_code'] == 'CAD'


@pytest.mark.parametrize('document, connection, code', [
    ('EUR', 'USD', 'currency_differs'), (None, 'CAD', 'currency_differs'), ('CAD', 'CAD', 'currency_differs'),
    ('USD', '', 'currency_not_set')])
def test_another_currency_is_refused_before_any_call(
        invoice, gateway, django_capture_on_commit_callbacks, document, connection, code):  # noqa: F811
    gateway.currency = connection
    if document:
        Invoice.objects.filter(pk=invoice.pk).update(finance={'exchange_currency': document, 'exchange_rate': 1.1})
    cash = _payservice_cash(invoice)
    with pytest.raises(Refused) as refused:
        _pay(cash, django_capture_on_commit_callbacks)
    assert refused.value.code == code and 'Nothing was charged' in str(refused.value.message)
    assert not gateway.purchases and Cash.objects.get(pk=cash.pk).status != 'processing'


@pytest.mark.parametrize('finance', [{}, {'exchange_currency': 'usd'}])
def test_the_same_currency_is_charged(invoice, gateway, django_capture_on_commit_callbacks, finance):  # noqa: F811
    Invoice.objects.filter(pk=invoice.pk).update(finance=finance)
    _pay(_payservice_cash(invoice), django_capture_on_commit_callbacks)
    assert len(gateway.purchases) == 1


# ── Q793 ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize('kind, surcharge', [
    ('CREDIT', 3.5), ('Charge Card', 3.5), ('DEBIT', 0), ('PREPAID', 0), (None, 0)])
def test_the_payer_sees_what_will_be_charged_and_a_debit_card_carries_none(
        invoice, gateway, dual_pricing, django_capture_on_commit_callbacks, kind, surcharge):  # noqa: F811
    gateway.card_kind = kind
    cash = _payservice_cash(invoice)
    before = Cash.objects.filter(pk=cash.pk).values().get()
    seen = _preview(cash)
    assert (seen['amount'], seen['surcharge'], seen['charged']) == (100.0, surcharge, 100.0 + surcharge)
    assert bool(seen['disclosure']) == bool(surcharge) and '{rate}' not in seen['disclosure']
    assert Cash.objects.filter(pk=cash.pk).values().get() == before and not gateway.purchases, 'a preview writes nothing'
    paid = _pay(cash, django_capture_on_commit_callbacks, charged=seen['charged'])
    assert gateway.purchases[0][1] == round((100 + surcharge) * 100) and paid['surcharge'] == surcharge
    cash.refresh_from_db()
    assert float(cash.fee_amount) == surcharge and (kind or 'zz') not in json.dumps([cash.metadata, cash.refs])


@pytest.mark.parametrize('sent', [{}, {'charged': 100}, {'charged': 'abc'}])
def test_a_surcharge_the_payer_was_not_shown_is_not_charged(
        invoice, gateway, dual_pricing, django_capture_on_commit_callbacks, sent):  # noqa: F811
    cash = _payservice_cash(invoice)
    with pytest.raises(Refused, match='103.50') as refused:
        _pay(cash, django_capture_on_commit_callbacks, **sent)
    assert refused.value.code == 'surcharge_not_shown' and not gateway.purchases
    _pay(cash, django_capture_on_commit_callbacks, charged='103.50')
    assert gateway.purchases[0][1] == 10350


def test_a_lookup_that_fails_adds_no_surcharge(invoice, gateway, dual_pricing, monkeypatch, caplog):  # noqa: F811
    def lost(token):
        raise sg.SpreedlyError('down', status_code=500)
    monkeypatch.setattr(gateway, 'get_payment_method', lost)
    seen = _preview(_payservice_cash(invoice))
    assert (seen['surcharge'], seen['card_type']) == (0.0, 'unknown') and 'no surcharge' in caplog.text


def test_with_no_surcharge_set_the_card_is_not_looked_up(invoice, gateway, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gateway, 'get_payment_method', lambda token: pytest.fail('asked'))
    assert _preview(_payservice_cash(invoice))['charged'] == 100.0


def test_the_preview_takes_the_card_forms_token_through_the_door(client, django_user_model, invoice, gateway, dual_pricing):  # noqa: F811
    """The route takes the card form's token past the secret guard, for the roles that may pay."""
    from apps.core.services import access
    assert ('cash', 'charge_preview') in access.PORTAL_COMMANDS
    _login(client, django_user_model, 'admin')
    cash_id = _card_cash(client, invoice)
    seen = client.post(f'/wcapi/cash/{cash_id}/charge_preview/', {
        'invoice_id': invoice.pk, 'amount': '40.00', 'payment_method_token': card_token()}, content_type=J)
    assert seen.status_code == 200, seen.content
    assert seen.json()['data']['result']['charged'] == 41.4
