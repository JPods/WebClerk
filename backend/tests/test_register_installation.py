"""Installation registration and subscribe answer only on WCHQ, are rate-limited per address,
and subscribe records what was asked without recording money (audit R-001, R-002, S1-004,
S1-021: every installation answered, with no limit, and subscribe made a completed Cash row for
whatever amount the caller named)."""
import json
import uuid
from unittest import mock

import pytest
from django.core.cache import cache
from django.test import Client

from apps.core.models import Contact
from apps.core.services import security_check
from apps.core.views import register_installation_view as view
from apps.orgs.models import OrgBase
from apps.sync.models import Connection
from apps.sync.services import connection_keys
from apps.transactions.models import Cash

pytestmark = pytest.mark.django_db

REGISTER = '/wcapi/register-installation/'
SUBSCRIBE = '/wcapi/register-installation/subscribe/'


@pytest.fixture(autouse=True)
def _fresh_counts():
    cache.clear()
    yield
    cache.clear()


def _post(path, body, hq=True, ip='203.0.113.7'):
    with mock.patch.object(view, 'IS_HQ', hq):
        return Client().post(path, json.dumps(body), content_type='application/json', HTTP_X_FORWARDED_FOR=ip)


#: Not a token registration would issue: SecretGuardMiddleware refuses a JSON body that carries
#: one of those (422) before the view runs, so the view is tested with a word the guard lets by (one plain lowercase word).
TOKEN = 'testtoken'


def _registered():
    """A registered installation's Connection, as RegisterInstallationView leaves it."""
    return Connection.objects.create(
        uuid=uuid.uuid4(), ida='wchq-conn-zzhotfix', name='WCHQ: zz Install Co', type='wchq-installation',
        status='active', encryption={connection_keys.REGISTRATION: connection_keys.token_hash(TOKEN)},
        config={'installation_id': 'zz-hotfix-install',
                                 'subscribed': False, 'staff_count': 0, 'price_monthly': 0})


def _registration():
    return {'installation_id': str(uuid.uuid4()), 'contact': {'name_first': 'Zz', 'name_last': 'Tester',
                                                              'email': 'zz-install@example.com'},
            'company': {'name': 'zz Install Co'}}


def _data(r):
    return r.json()['data']              # the response middleware wraps every body


def test_an_installation_that_is_not_hq_registers_nobody():
    before = (Contact.objects.count(), OrgBase.objects.count(), Connection.objects.count())
    r = _post(REGISTER, _registration(), hq=False)
    assert r.status_code == 404, r.content
    assert 'token' not in r.content.decode()
    assert (Contact.objects.count(), OrgBase.objects.count(), Connection.objects.count()) == before


def test_an_installation_that_is_not_hq_takes_no_subscription():
    _registered()
    r = _post(SUBSCRIBE, {'athena_token': TOKEN, 'subscribed': True, 'staff_count': 3}, hq=False)
    assert r.status_code == 404, r.content
    conn = Connection.objects.get(type='wchq-installation')
    assert conn.config['subscribed'] is False and 'history' not in conn.config


def test_hq_still_registers_an_installation():
    body = _registration()
    r = _post(REGISTER, body)
    assert r.status_code == 201, r.content
    data = _data(r)
    assert data['status'] == 'registered' and len(data['token']) == 64
    conn = Connection.objects.get(pk=data['connection_id'])
    assert conn.type == 'wchq-installation' and conn.config['installation_id'] == body['installation_id']
    assert OrgBase.objects.get(pk=data['customer_id']).company == 'zz Install Co'


@pytest.mark.parametrize('path', [REGISTER, SUBSCRIBE])
def test_each_address_is_limited(path, settings):
    limit = int(settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']['registration'].split('/')[0])
    answers = [_post(path, {}).status_code for _ in range(limit + 1)]
    assert 429 not in answers[:limit] and answers[limit] == 429
    assert _post(path, {}, ip='203.0.113.8').status_code != 429       # another address is not held up


def test_register_and_subscribe_share_the_one_limit_and_say_so_when_not_hq(settings):
    limit = int(settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']['registration'].split('/')[0])
    for _ in range(limit):
        assert _post(REGISTER, {}, hq=False).status_code == 404
    assert _post(SUBSCRIBE, {}, hq=False).status_code == 429


def test_subscribe_records_the_request_and_no_cash():
    _registered()
    before = Cash.objects.count()
    r = _post(SUBSCRIBE, {'athena_token': TOKEN, 'subscribed': True, 'staff_count': 2, 'donation_amount': 5000})
    assert r.status_code == 200, r.content
    data = _data(r)
    assert data['subscribed'] is True and data['price_monthly'] == 1800
    assert data['donation_recorded'] is False
    assert Cash.objects.count() == before
    conn = Connection.objects.get(type='wchq-installation')
    assert conn.config['history'][-1]['donation_requested'] == 5000
    assert conn.config['subscribed'] is True


def test_subscribe_without_a_donation_says_nothing_of_one():
    _registered()
    data = _data(_post(SUBSCRIBE, {'athena_token': TOKEN, 'subscribed': True, 'staff_count': 1}))
    assert 'donation_recorded' not in data
    conn = Connection.objects.get(type='wchq-installation')
    assert 'donation_requested' not in conn.config['history'][-1]


def test_a_donation_that_is_not_a_number_is_refused():
    _registered()
    r = _post(SUBSCRIBE, {'athena_token': TOKEN, 'donation_amount': '5000'})
    assert r.status_code == 400 and Cash.objects.count() == 0


def test_subscribe_refuses_a_token_it_did_not_issue():
    assert _post(SUBSCRIBE, {'athena_token': 'f' * 64, 'donation_amount': 10}).status_code == 401
    assert Cash.objects.count() == 0


def test_both_routes_are_named_public_and_only_post():
    assert security_check.check_doors() == []
    with mock.patch.object(view, 'IS_HQ', True):
        assert Client().get(REGISTER).status_code == 405
        assert Client().get(SUBSCRIBE).status_code == 405
