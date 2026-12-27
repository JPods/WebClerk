"""What is reported to Sentry, when an owner sets SENTRY_DSN, holds no key: not at the top of a request's
body and not inside it. The whole client runs here; its transport keeps what would have been sent."""
import json
import secrets

import pytest
import sentry_sdk
from sentry_sdk.transport import Transport

from common import error_reports


class Kept(Transport):
    def __init__(self, options=None):
        super().__init__(options)
        self.sent = []

    def capture_envelope(self, envelope):
        self.sent += [json.dumps(item.payload.json, default=str) for item in envelope.items]


def reported(event):
    client = sentry_sdk.Client(dsn='https://a@sentry.invalid/1', transport=Kept, default_integrations=False,
                               **error_reports.options())
    client.capture_event(event)
    (sent,) = client.transport.sent
    return sent


def _request(data, kind=None, **more):
    return {**({'type': kind, 'transaction': 'x', 'contexts': {'trace': {'trace_id': 'a' * 32, 'span_id': 'b' * 16}}} if kind else {}),
            'request': {'url': 'https://wc.invalid/wcapi/', 'method': 'POST', 'data': data, **more}}


BODIES = {
    'carrier keys': lambda s: {'keys': {'client_id': s, 'client_secret': s, 'user_id': s, 'account_number': s}},
    'a name no one foresaw, under keys': lambda s: {'keys': {'pasted by mistake': s}},
    'a connection saved whole': lambda s: {'name': 'UPS', 'encryption': {'credentials': {'username': s, 'other': [s]}}},
    'credentials deep in a list': lambda s: {'rows': [{'config': [{'credentials': {'x': s}}]}]},
    'the WC_HQ token': lambda s: {'token': s},
    'the WC_HQ token, fetching Settings': lambda s: {'athena_token': s},
    'a card token': lambda s: {'payment_method_token': s, 'amount': '5.00'},
    'a payment provider\'s event': lambda s: {'transaction': {'token': s, 'payment_method': {'token': s, 'verification_value': s}}},
    'an invitation': lambda s: {'c': 7, 't': s, 'password': s},
    'a list for a body': lambda s: [{'password': s}],
    'an action, with params': lambda s: {'action': 'x', 'params': {'clientSecret': s, 'api-key': s}},
}


@pytest.mark.parametrize('kind', [None, 'transaction'], ids=['error', 'transaction'])
@pytest.mark.parametrize('body', BODIES)
def test_no_secret_in_a_body_is_reported(body, kind):
    secret = secrets.token_hex(16)
    assert secret not in reported(_request(BODIES[body](secret), kind))


def test_headers_and_the_address_carry_none():
    secret = secrets.token_hex(16)
    sent = reported(_request({}, headers={'X-Sync-Key': secret, 'Authorization': secret, 'Accept': 'text/html'},
                             query_string=f'page=2&token={secret}', cookies={'anything': secret}))
    assert secret not in sent and 'text/html' in sent and 'page=2' in sent
    sent = reported(_request({}, headers={'Referer': f'https://wc.invalid/accept?c=7&t={secret}'}))
    assert secret not in sent and 'https://wc.invalid/accept?[Filtered]' in sent


@pytest.fixture
def opened():
    from common import known_secrets
    before = dict(known_secrets._known)
    yield known_secrets.register
    known_secrets._known.clear()
    known_secrets._known.update(before)


PLACES = {
    'a message': lambda s: {'message': f'the call with {s} failed'},
    'a log line': lambda s: {'logentry': {'message': 'failed: %s', 'params': [s], 'formatted': f'failed: {s}'}},
    'an exception': lambda s: {'exception': {'values': [{'type': 'E', 'value': f'Max retries: /v1/x/{s}/y'}]}},
    'a breadcrumb': lambda s: {'breadcrumbs': {'values': [{'message': f'GET /x/{s}', 'data': {'url': f'https://a.invalid/{s}'}}]}},
    'a tuple': lambda s: {'extra': {'args': (1, ('x', s))}},
    'a tag': lambda s: {'tags': {'anything': s}},
}


@pytest.mark.parametrize('shape', ['plain', 'needs quoting', 'short'])
@pytest.mark.parametrize('place', PLACES)
def test_a_key_this_process_opened_is_in_no_text_that_is_reported(opened, place, shape):
    secret = {'plain': secrets.token_hex(16), 'needs quoting': f'{secrets.token_hex(6)} +/=&', 'short': 'q7x'}[shape]
    opened(secret)
    assert secret not in reported(PLACES[place](secret))


@pytest.mark.parametrize('kind', [None, 'transaction'], ids=['error', 'transaction'])
def test_what_follows_an_address_and_a_gateways_token_are_not_reported(kind):
    secret = secrets.token_hex(16)              # never opened here: it is where it stands that tells
    spans = [{'description': f'POST https://core.spreedly.com/v1/gateways/{secret}/purchase.json', 'span_id': 'c' * 16,
              'data': {'http.query': f'q={secret}', 'url': f'https://a.invalid/v1?q={secret}'}}]
    event = {**_request({}, kind), 'message': f'failed: /v1/validate?q={secret} and https://a.invalid/b?{secret}'}
    event.update({'spans': spans} if kind else {'breadcrumbs': {'values': spans}})
    sent = reported(event)
    assert secret not in sent and 'purchase.json' in sent


@pytest.mark.parametrize('body', ['{"keys": {"x": "@"}}', 'page=2&t=@', 'only @'], ids=['json', 'form', 'text'])
def test_a_body_held_as_text_carries_none(body):
    secret = secrets.token_hex(16)
    assert secret not in reported(_request(body.replace('@', secret)))


def test_a_log_line_and_its_traceback_hold_no_opened_key(opened):
    import logging
    import sys
    from django.conf import settings
    from common.known_secrets import Formatter
    secret = opened(secrets.token_hex(16))
    try:
        raise RuntimeError(f'/gateways/{secret}/x')
    except RuntimeError:
        record = logging.LogRecord('x', logging.ERROR, 'f', 1, 'call %s', (secret,), sys.exc_info())
    written = Formatter('{message}', style='{').format(record)
    assert secret not in written and 'RuntimeError' in written
    assert settings.LOGGING['formatters']['verbose']['()'] == 'common.known_secrets.Formatter'
    assert {h['formatter'] for h in settings.LOGGING['handlers'].values()} == {'verbose'}


def test_the_rest_of_a_request_is_still_reported():
    sent = reported(_request({'action': 'ship_order', 'params': {'order_id': 1095, 'lines': [{'quantity': 3}]}}))
    assert 'ship_order' in sent and '1095' in sent and 'quantity' in sent


def test_the_values_in_running_code_are_not_reported():
    """A key is held under any name there (value, sent, held), so no name tells it."""
    assert error_reports.options()['include_local_variables'] is False
