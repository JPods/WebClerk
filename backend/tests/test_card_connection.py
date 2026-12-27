"""Card payments find their Spreedly Connection directly (Bill, 2026-12-27, Q748): the Connection is the one
doorway to the payment service, and no Setting names it. Every key here is made up; no test reaches Spreedly."""
import secrets

import pytest
from django.core.management import call_command

from apps.core.models import Setting
from apps.sync.models import Connection
from apps.sync.services.connections import credentials, set_credentials
from apps.transactions.services.cash import cash_commands, spreedly_gateway as sg
from tests.utils import sign_in

pytestmark = pytest.mark.django_db
IDA = 'conn-pay-spreedly'


@pytest.fixture
def stub(db):
    call_command('seed_connections', only=IDA, verbosity=0)
    return Connection.objects.get(ida=IDA)


def _keys(conn, status='active', **changes):
    keys = {'client_id': secrets.token_hex(8), 'client_secret': secrets.token_hex(8), 'token': secrets.token_hex(8)}
    set_credentials(conn, keys)
    conn.status = status
    for name, value in changes.items():
        setattr(conn, name, value)
    conn.save()
    return keys


def _refused():
    with pytest.raises(cash_commands.CannotCharge) as e:
        cash_commands._gateway()
    return str(e.value)


def test_the_stub_is_a_draft_in_test_mode_with_no_keys_and_says_what_goes_in_each(stub):
    assert (stub.status, stub.config['provider'], stub.config['settings']['test_mode']) == ('draft', 'spreedly', True)
    assert not any(credentials(stub).values())
    said = stub.comments['public'][0]['text']
    for slot, holds in (('Client ID', 'environment key'), ('Client secret', 'access secret'), ('Token', 'gateway')):
        assert slot in said and holds in said


def test_a_second_seed_leaves_the_owners_connection_as_it_is(stub):
    keys = _keys(stub)
    call_command('seed_connections', only=IDA, verbosity=0)
    again = Connection.objects.get(ida=IDA)
    assert again.status == 'active' and credentials(again)['token'] == keys['token']


def test_an_active_connection_with_its_keys_charges_and_no_setting_names_it(stub):
    keys = _keys(stub)
    Setting.objects.filter(purpose='wc:cash_gateway').delete()
    service = cash_commands._gateway()
    assert (service.env_key, service.access_secret, service.gateway_token) == tuple(keys.values())
    assert service.test_mode is True


@pytest.mark.parametrize('how', [{'status': 'draft'}, {'status': 'paused'}, {'status': 'active', 'is_active': False}])
def test_one_that_is_not_in_use_charges_nothing_though_it_holds_keys(stub, how):
    _keys(stub, **how)
    with pytest.raises(sg.NoneInUse):
        sg.SpreedlyService.from_connection()
    assert _refused() == cash_commands.NONE_IN_USE and 'set its status to active' in cash_commands.NONE_IN_USE


def test_with_no_spreedly_connection_at_all_the_refusal_is_the_same(db):
    assert _refused() == cash_commands.NONE_IN_USE


@pytest.mark.parametrize('missing', ['client_id', 'client_secret', 'token'])
def test_an_active_one_missing_a_key_is_refused_as_no_keys(stub, missing):
    _keys(stub)
    set_credentials(stub, {missing: None})
    stub.save()
    with pytest.raises(sg.KeysMissing):
        sg.SpreedlyService.from_connection()
    assert _refused() == cash_commands.NO_KEYS


def test_two_active_ones_are_refused_and_neither_is_chosen(stub):
    _keys(stub)
    _keys(Connection(name='Another Spreedly', type='api', config={'provider': 'spreedly'}))
    with pytest.raises(sg.SeveralInUse):
        sg.SpreedlyService.from_connection()
    said = _refused()
    assert said == cash_commands.SEVERAL_IN_USE and 'paused' in said


def test_a_second_one_that_is_paused_does_not_stand_in_the_way(stub):
    keys = _keys(stub)
    _keys(Connection(name='Another Spreedly', type='api', config={'provider': 'spreedly'}), status='paused')
    assert cash_commands._gateway().gateway_token == keys['token']


def test_a_setting_that_points_at_a_connection_is_not_followed(db):
    """The old way: a gateway entry of type spreedly with a connection_id. It names nothing now."""
    other = Connection(name='Partner', type='api', config={})
    _keys(other)
    Setting.objects.filter(purpose='wc:cash_gateway').delete()
    Setting.authorized_create(purpose='wc:cash_gateway', name='Gateway', config={
        'gateway': [{'name': 'zz', 'type': 'spreedly', 'connection_id': other.pk}]})
    assert _refused() == cash_commands.NONE_IN_USE


def test_no_refusal_and_no_log_line_holds_a_key(stub, caplog):
    keys = _keys(stub)
    set_credentials(stub, {'token': None})
    stub.save()
    said = _refused()
    assert not any(k in said or k in caplog.text for k in keys.values())


def test_the_seeded_setting_names_no_connection_and_no_test_mode():
    from apps.transactions.management.commands.seed_cash_gateway import CASH_GATEWAY_CONFIG
    assert 'test_mode' not in CASH_GATEWAY_CONFIG
    assert all(set(g) == {'name', 'type', 'account', 'gl_account', 'is_default'} and g['type'] == 'manual'
               for g in CASH_GATEWAY_CONFIG['gateway'])


def _told(client):
    """The answer as the screen reads it: in the envelope's data (cashApi.fetchGatewayConfig)."""
    return client.get('/wcapi/cash/gateway-config/').json()['data']


def test_the_card_form_is_told_the_connections_environment_key_and_test_mode(client, django_user_model, stub):
    sign_in(client, django_user_model.objects.create_user(email='zz@wc.test', password='x', username='', role='admin'))
    Setting.objects.filter(purpose='wc:cash_gateway').delete()
    Setting.authorized_create(purpose='wc:cash_gateway', name='Gateway', config={'currency': 'CAD', 'test_mode': True})

    def told():
        return {k: _told(client)[k] for k in ('environment_key', 'test_mode', 'currency')}
    assert told() == {'environment_key': '', 'test_mode': True, 'currency': 'CAD'}       # a draft
    keys = _keys(stub, config={'provider': 'spreedly', 'settings': {'test_mode': False}})
    assert told() == {'environment_key': keys['client_id'], 'test_mode': False, 'currency': 'CAD'}
    assert keys['client_secret'] not in client.get('/wcapi/cash/gateway-config/').content.decode()


def test_the_card_form_is_told_why_in_the_words_a_pay_is_refused_with(client, django_user_model, stub):
    """One source for the words: the screen shows what the server says, for each of the three cases."""
    sign_in(client, django_user_model.objects.create_user(email='zz@wc.test', password='x', username='',
                                                          role='accounting'))
    assert _told(client)['why_not'] == cash_commands.NONE_IN_USE == _refused()            # a draft
    _keys(stub)
    assert (_told(client)['why_not'], _told(client)['environment_key'] != '') == ('', True)
    set_credentials(stub, {'token': None})
    stub.save()
    assert _told(client)['why_not'] == cash_commands.NO_KEYS == _refused()
    _keys(stub)
    _keys(Connection(name='Another Spreedly', type='api', config={'provider': 'spreedly'}))
    assert _told(client)['why_not'] == cash_commands.SEVERAL_IN_USE == _refused()
    assert _told(client)['environment_key'] == ''
