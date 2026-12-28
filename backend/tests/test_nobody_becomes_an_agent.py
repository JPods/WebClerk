"""A warehouse login became Athena by three ordinary saves and cleared a held file (review of
fix/s2-doors, R1): it moved her Email row's address, then her contact's, then took the address.
Two things stop it. An agent's login is changed by an admin or a superuser only, by whatever road;
and the doors that open for one agent read the mark on its contact, never the address."""
import json
import uuid
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils.crypto import get_random_string
from rest_framework.test import APIClient

from apps.communications.models import Email
from apps.core.models import Contact
from apps.core.services.agent_logins import AGENTS, agent_key, agent_login, is_agent_login
from apps.docs.models import Document
from tests.helpers.agents import mark
from tests.utils import sign_in

pytestmark = pytest.mark.django_db
SHIPPED = Path(__file__).resolve().parents[1] / 'init-bundle.json'
STAFF = ['warehouse', 'sales', 'accounting', 'production', 'support']


@pytest.fixture(autouse=True)
def shipped_access(db):
    """The roles as a new installation has them: with no definitions a warehouse login finds no contact at
    all, and every road would look shut."""
    from apps.core.models import Setting
    from apps.core.services.access import clear_cache
    for row in json.loads(SHIPPED.read_text())['settings']:
        if row.get('purpose') == 'wc:model' and row.get('parent_model') in ('contact', 'email', 'document'):
            Setting.objects.filter(purpose='wc:model', parent_model=row['parent_model']).delete()
            Setting.authorized_create(name=row['name'], purpose='wc:model', parent_model=row['parent_model'], role='all',
                                   is_active=True, security_level=1, config=row['config'])
    clear_cache()
    yield
    clear_cache()


@pytest.fixture
def agents(settings):
    made = {}
    for key, prefix in AGENTS.items():
        address = f'{key}@gates-test.internal'
        setattr(settings, f'{prefix}_EMAIL', address)
        setattr(settings, f'{prefix}_PASSWORD', get_random_string(20))
        made[key] = Contact.objects.create_user(email=address, password=get_random_string(20), name_first=key.title(),
                                                role='agent', security_level=4, config=mark(key))
    Email.objects.filter(contact__in=made.values()).update(security_level=1)
    Contact.objects.filter(pk__in=[c.pk for c in made.values()]).update(security_level=1)
    return made


def _person(role, **fields):
    fields.setdefault('security_level', 1)
    return Contact.objects.create(email=f'{role}-{uuid.uuid4().hex[:8]}@example.com', role=role, **fields)


def _as(who):
    return sign_in(APIClient(), who)


def _row(contact):
    return Email.objects.get(pk=Contact.objects.get(pk=contact.pk).email_id)


def _attack(thief, agent):
    """The three saves, as the reviewer made them; the answers."""
    client, address = _as(thief), agent.email
    return [client.put(f'/wcapi/email/{_row(agent).pk}/', {'email': 'gone@example.com'}, format='json').status_code,
            client.put(f'/wcapi/contact/{agent.pk}/', {'email': 'gone2@example.com'}, format='json').status_code,
            client.put(f'/wcapi/contact/{thief.pk}/', {'email': address}, format='json').status_code]


def test_the_three_saves_do_not_make_a_warehouse_login_athena(agents):
    from apps.docs.services.document_commands import is_athena
    from apps.core.services.door import Actor
    thief = _person('warehouse')
    held = Document.objects.create(name='held.png', mime_type='image/png', security_level=1, config={
        'quarantine': {'status': 'sanitized', 'sanitized': True}})
    assert _attack(thief, agents['athena']) == [403, 403, 409]
    answer = _as(thief).post(f'/wcapi/document/{held.pk}/clear/', {}, format='json')
    assert answer.status_code == 403 and 'athena_only' in answer.content.decode(), answer.content
    assert not is_athena(Actor(user=Contact.objects.get(pk=thief.pk)))
    assert agent_login('athena').email == 'athena@gates-test.internal'


def test_the_three_saves_do_not_make_a_warehouse_login_andi(agents):
    from apps.core.models import Setting
    thief = _person('warehouse')
    assert _attack(thief, agents['andi']) == [403, 403, 409]
    thief.refresh_from_db()
    answer = _as(thief).post('/wcapi/ai/device-status/', {'cpu_temp_max_c': 1}, format='json')
    assert answer.status_code == 403 and not Setting.objects.filter(purpose='device_status').exists()


def test_the_address_alone_opens_nothing(agents):
    """Were the address ever taken, by a road nobody has thought of, it would still not be the agent."""
    for key, agent in agents.items():
        Contact.objects.filter(pk=agent.pk).update(email=f'moved-{key}@example.com')
        thief = _person('agent')
        Contact.objects.filter(pk=thief.pk).update(email=f'{key}@gates-test.internal')
        thief.refresh_from_db()
        assert not is_agent_login(thief, key) and is_agent_login(Contact.objects.get(pk=agent.pk), key)


def _agent_with_no_mark():
    """An agent login made by hand, as most of an installed database's are: the role, a password, no mark."""
    helper = _person('agent')
    helper.set_password(get_random_string(20))
    helper.save()
    Email.objects.filter(contact=helper).update(security_level=1)
    return helper


@pytest.mark.parametrize('marked', [True, False], ids=['marked', 'role-only'])
@pytest.mark.parametrize('role', STAFF + ['agent', 'rep', 'customer'])
def test_every_road_to_an_agents_login_is_shut(agents, role, marked):
    athena, client = agents['athena'] if marked else _agent_with_no_mark(), _as(_person(role))
    before = Contact.objects.filter(pk=athena.pk).values().get()
    row = _row(athena)
    for body in ({'email': 'a@example.com'}, {'email': {'mode': 'update', 'value': 'a@example.com'}}, {'email_id': 1},
                 {'password': get_random_string(20)}, {'role': 'admin'}, {'security_level': 0}, {'title': 'x'},
                 {'config.agent.key': ''}, {'config': {'agent': None}}, {'config': {'mode': 'delete'}}):
        answer = client.put(f'/wcapi/contact/{athena.pk}/', body, format='json')
        assert answer.status_code in (403, 404), (body, answer.content)
    for body in ({'email': 'a@example.com'}, {'contact_id': None}, {'contact_id': _person('customer').pk}):
        answer = client.put(f'/wcapi/email/{row.pk}/', body, format='json')
        assert Email.objects.filter(pk=row.pk, contact_id=athena.pk, email=athena.email).exists(), (body, answer.content)
    made = client.post('/wcapi/email/', {}, format='json')
    if made.status_code == 200:
        assert client.put(f"/wcapi/email/{made.json()['data']['id']}/", {'contact_id': athena.pk, 'email': 'b@example.com'},
                          format='json').status_code == 403
    assert client.delete(f'/wcapi/email/{row.pk}/').status_code in (403, 404)
    assert client.delete(f'/wcapi/contact/{athena.pk}/').status_code in (403, 404)
    for verb in ('delink', 'invite', 'uninvite'):
        assert client.post(f'/wcapi/contact/{athena.pk}/{verb}/', {'model': 'customer'}, format='json').status_code in (403, 404)
    after = Contact.objects.filter(pk=athena.pk).values().get()
    kept = lambda row: {k: v for k, v in row.items() if k not in ('refs', 'version', 'dt_modified')}      # links are echoes
    assert kept(after) == kept(before)
    assert list(Email.objects.filter(contact_id=athena.pk).values_list('email', flat=True)) == [athena.email]


@pytest.mark.parametrize('marked', [True, False], ids=['marked', 'role-only'])
def test_a_merge_does_not_reach_an_agents_login(agents, marked):
    from apps.core.services.door import Actor, Refused
    from apps.core.services.record_dedup import merge_records
    athena, clerk, spare = agents['athena'] if marked else _agent_with_no_mark(), _person('sales'), _person('customer')
    with pytest.raises(Refused) as into:
        merge_records(Actor(user=clerk), 'Contact', athena.pk, [spare.pk])
    assert into.value.code == 'agent_login'
    with pytest.raises(Refused):
        merge_records(Actor(user=clerk), 'Contact', spare.pk, [athena.pk])
    assert Contact.objects.filter(pk__in=[athena.pk, spare.pk]).count() == 2


def test_nobody_marks_a_login_as_an_agent_by_a_save(agents):
    boss = _person('admin', is_superuser=True)
    clerk = _person('sales')
    for who, target in ((clerk, clerk), (boss, clerk), (boss, boss)):
        for body in ({'config': {'agent': {'key': 'athena'}}}, {'config.agent': {'key': 'athena'}},
                     {'config.agent.key': 'athena'}, {'config.agent.key': 'athena', '_unlock': ['config.agent']}):
            _as(who).put(f'/wcapi/contact/{target.pk}/', body, format='json')
            assert agent_key(Contact.objects.get(pk=target.pk)) == '', body
    assert agent_login('athena') == agents['athena']


def test_an_admin_and_a_superuser_change_an_agents_login_and_the_mark_stays(agents):
    for who, address in ((_person('admin'), 'alice@farm.example'), (_person('admin', is_superuser=True), 'alice2@farm.example')):
        answer = _as(who).put(f"/wcapi/contact/{agents['alice'].pk}/", {'email': address, 'title': 'Agent'}, format='json')
        assert answer.status_code == 200, answer.content
        assert agent_login('alice').email == address


def test_an_agent_keeps_its_own_preferences_and_not_its_own_address_or_password(agents):
    athena = agents['athena']
    client = _as(athena)
    assert client.put(f'/wcapi/contact/{athena.pk}/', {'prefs': {'language': 'es'}}, format='json').status_code == 200
    for body in ({'email': 'me@example.com'}, {'password': get_random_string(20)}, {'role': 'admin'}):
        assert client.put(f'/wcapi/contact/{athena.pk}/', body, format='json').status_code == 403, body


def test_an_agent_with_no_mark_does_not_change_its_own_address_or_password_and_an_admin_does(agents):
    helper = _agent_with_no_mark()
    client, path = _as(helper), f'/wcapi/contact/{helper.pk}/'
    for body in ({'email': 'me@example.com'}, {'password': get_random_string(20)}, {'role': 'admin'}):
        assert client.put(path, body, format='json').status_code == 403, body
    assert client.put(path, {'prefs': {'language': 'es'}}, format='json').status_code == 200
    assert _as(_person('admin')).put(path, {'email': 'helper@farm.example'}, format='json').status_code == 200


# ── X-WC-Act-As ──────────────────────────────────────────────────────────

def _token(who, **headers):
    """A real access token: act-as is read by the JWT authentication class, which sign_in passes by."""
    from rest_framework_simplejwt.tokens import RefreshToken
    token = RefreshToken.for_user(who).access_token
    token['role'] = who.role
    return APIClient(HTTP_AUTHORIZATION=f'Bearer {token}', **headers)


def test_a_warehouse_login_does_not_reach_an_admins_reading_through_an_agent(agents, monkeypatch):
    """The reviewer's chain: move the address of an agent login with no mark, ask for a new password at the
    new address, sign in, and read as admin by a header. Each step is shut by itself."""
    from apps.core.services.invitation import request_reset
    from common import outbound_mail
    sent = []
    monkeypatch.setattr(outbound_mail, 'send', lambda **k: sent.append(k))
    helper, thief = _agent_with_no_mark(), _person('warehouse')
    secret = _person('admin', security_level=9)
    assert _as(thief).put(f'/wcapi/contact/{helper.pk}/', {'email': 'thief@example.com'}, format='json').status_code == 403
    assert request_reset('thief@example.com') is False and not sent
    for reader in (_as(thief), _token(helper)):                 # a record out of reach is answered with none
        assert not reader.get(f'/wcapi/contact/{secret.pk}/').json()['data'].get('record')
    answer = _token(helper, HTTP_X_WC_ACT_AS='admin').get(f'/wcapi/contact/{secret.pk}/')
    assert answer.status_code == 403 and "installation's own agents" in answer.content.decode(), answer.content


def test_only_a_marked_agent_acts_as_another_role(agents):
    from rest_framework.exceptions import PermissionDenied
    from apps.core.services import access
    as_sales = {access.ACT_AS_HEADER: 'sales', 'REQUEST_METHOD': 'GET'}
    for agent in agents.values():
        assert access.act_as_role(agent, as_sales) == 'sales'
    for other in (_agent_with_no_mark(), _person('admin'), _person('warehouse')):
        with pytest.raises(PermissionDenied):
            access.act_as_role(other, as_sales)
    Contact.objects.filter(pk=agents['andi'].pk).update(config={})
    with pytest.raises(PermissionDenied):                       # the stored mark, not the one in hand
        access.act_as_role(agents['andi'], as_sales)


def test_a_marked_agent_reads_as_the_roles_below_admin_and_as_no_higher(agents):
    """Bill, 2026-12-28, Q818: below admin only."""
    from rest_framework.exceptions import PermissionDenied
    from apps.core.services import access
    secret = _person('admin', security_level=9)
    for agent in agents.values():
        for role in access.ROLES:
            asked = {access.ACT_AS_HEADER: role, 'REQUEST_METHOD': 'GET'}
            if role in ('admin', 'superuser'):
                with pytest.raises(PermissionDenied, match='cannot act as'):
                    access.act_as_role(agent, asked)
            else:
                assert access.act_as_role(agent, asked) == role
    for role in ('admin', ' Admin ', 'superuser'):
        answer = _token(agents['athena'], HTTP_X_WC_ACT_AS=role).get(f'/wcapi/contact/{secret.pk}/')
        assert answer.status_code == 403, answer.content


def test_an_agents_address_is_kept_for_it_before_it_is_made(settings):
    settings.ATHENA_WC_EMAIL = 'athena@gates-test.internal'
    clerk = _person('sales')
    answer = _as(clerk).put(f'/wcapi/contact/{clerk.pk}/', {'email': 'Athena@gates-test.internal'}, format='json')
    assert answer.status_code == 409 and 'email_in_use' in answer.content.decode(), answer.content


def test_the_address_of_any_login_is_not_taken(agents):
    clerk, other = _person('warehouse'), _person('accounting')
    for address in (other.email, other.email.upper()):
        assert _as(clerk).put(f'/wcapi/contact/{clerk.pk}/', {'email': address}, format='json').status_code == 409


def test_staff_still_correct_a_colleagues_and_a_customers_address():
    """One with no password yet (Q659). A login is an admin's: test_only_an_admin_changes_anothers_login.py (Q812)."""
    for target in (_person('production'), _person('customer')):
        new = f'right-{uuid.uuid4().hex[:6]}@example.com'
        assert _as(_person('sales')).put(f'/wcapi/contact/{target.pk}/', {'email': new}, format='json').status_code == 200
        assert Contact.objects.get(pk=target.pk).email == new


def test_the_level_role_and_password_of_another_persons_login_are_an_admins(agents):
    colleague = _person('sales')
    colleague.set_password(get_random_string(20)); colleague.save()
    client = _as(_person('warehouse'))
    for body in ({'security_level': 5}, {'role': 'admin'}, {'password': get_random_string(20)}):
        assert client.put(f'/wcapi/contact/{colleague.pk}/', body, format='json').status_code == 403, body
    assert client.put(f'/wcapi/contact/{colleague.pk}/', {'security_level': 1, 'title': 'Lead'}, format='json').status_code == 200
    assert _as(_person('admin')).put(f'/wcapi/contact/{colleague.pk}/', {'security_level': 2}, format='json').status_code == 200


# ── who writes the mark ──────────────────────────────────────────────────

def _sync():
    out = StringIO()
    call_command('sync_agent_logins', stdout=out)
    return out.getvalue()


def test_the_command_marks_the_logins_and_finds_them_by_the_mark(agents, settings):
    Contact.objects.filter(role='agent').update(config={})          # as made before the mark
    assert _sync().count('marked as') == 3 and agent_login('athena') == agents['athena']
    assert 'repaired' not in _sync()
    settings.ATHENA_WC_EMAIL = 'athena@another-instance.internal'   # this database came from another installation
    assert 'address' in _sync()
    assert agent_login('athena').pk == agents['athena'].pk and agent_login('athena').email == settings.ATHENA_WC_EMAIL
    assert list(Email.objects.filter(contact_id=agents['athena'].pk).values_list('email', flat=True)) == [settings.ATHENA_WC_EMAIL]


def test_the_command_does_not_make_an_agent_of_a_person_at_its_address(agents):
    Contact.objects.filter(pk=agents['athena'].pk).delete()
    person = _person('warehouse')
    Contact.objects.filter(pk=person.pk).update(email='athena@gates-test.internal')
    with pytest.raises(CommandError, match='not Athena'):
        _sync()
    assert Contact.objects.get(pk=person.pk).role == 'warehouse' and agent_login('athena') is None


def test_two_contacts_with_one_mark_are_neither_until_the_command_has_run(agents):
    other = _person('agent', config=mark('athena'))
    assert agent_login('athena') is None
    assert 'mark taken off' in _sync()
    assert agent_login('athena') == agents['athena'] and agent_key(Contact.objects.get(pk=other.pk)) == ''


def test_the_migration_marks_an_installed_databases_logins_and_never_a_person(agents, capsys):
    from importlib import import_module
    from django.apps import apps
    forward = import_module('apps.core.migrations.0123_agent_logins_are_marked').mark
    Contact.objects.filter(role='agent').update(config={'ui': {}})
    Contact.objects.filter(pk=agents['athena'].pk).update(role='sales')
    forward(apps, None)
    assert agent_login('alice') and agent_login('andi') and agent_key(Contact.objects.get(pk=agents['athena'].pk)) == ''
    said = capsys.readouterr().out
    assert 'athena NOT marked' in said and 'marked 2, already marked 0' in said
    forward(apps, None)
    assert 'marked 0, already marked 2' in capsys.readouterr().out


def test_no_package_carries_the_mark(agents):
    from apps.core.services.demo_bundle import sanitize_contact, serialize_row
    assert 'agent' not in sanitize_contact(serialize_row(agents['athena']))['config']
