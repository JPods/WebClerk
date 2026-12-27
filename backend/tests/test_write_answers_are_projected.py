"""The answer to a save, and to a command, shows the record as a read would (L9-001).

The answer was built apart from the read and carried every column. It now passes through the
role's view list, so a person who may save a record learns nothing from the answer that the
record's own page would not show them.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Action, Contact
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.docs.models import Document
from apps.orgs.models import OrgBase
from apps.transactions.models import Order
from tests.utils import wcapi_get

pytestmark = pytest.mark.django_db


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def world():
    mine = OrgBase.objects.create(company='Acme', org_type='customer', security_level=1)
    me = Contact.objects.create(email='buyer@acme.example', role='customer', customer_id=mine.pk,
                                security_level=1)
    admin = Contact.objects.create(email='admin@seller.example', role='admin')
    order = Order.objects.create(customer_id=mine.pk, security_level=1, ida='SO-A1', terms='N30',
                                 attention='Pat', totals={'total': 10})
    return {'me': me, 'admin': admin, 'order': order, 'mine': mine}


def test_a_customers_save_answer_holds_what_their_read_holds(world):
    client, order = _client(world['me']), world['order']
    read = wcapi_get(client, {'model_name': 'order', 'id': order.pk}).json()['data']['record']
    assert 'terms' not in read                                       # hidden from the customer
    assert read['totals']['total'] == 10 and not {'cost', 'margin'} & set(read['totals'])    # what they owe is not

    response = client.put(f'/wcapi/order/{order.pk}/', {'attention': 'Lee'}, format='json')

    assert response.status_code == 200, response.json()
    record = response.json()['data']['record']
    assert record['attention'] == 'Lee'                              # the save went through
    assert record['id'] == order.pk
    for hidden in ('terms', 'customer', 'refs', 'metadata', 'comments', 'security_level'):
        assert hidden not in record
    assert set(record) <= set(read) and set(record.get('totals') or {}) <= set(read['totals'])


def test_an_admins_save_answer_still_holds_the_columns(world):
    order = world['order']
    response = _client(world['admin']).put(f'/wcapi/order/{order.pk}/', {'attention': 'Lee'},
                                           format='json')
    assert response.status_code == 200, response.json()
    record = response.json()['data']['record']
    assert record['terms'] == 'N30' and record['attention'] == 'Lee'
    assert record['customer'] == world['mine'].pk
    assert 'totals' in record and 'refs' in record


def test_a_login_with_no_role_gets_no_columns_back_from_their_own_contact(world):
    plain = Contact.objects.create(email='plain@example.com', role='user')
    response = _client(plain).put(f'/wcapi/contact/{plain.pk}/', {'title': 'Buyer'}, format='json')
    assert response.status_code == 200, response.json()
    data = response.json()['data']
    assert data['id'] == plain.pk and data['record'] == {}
    assert Contact.objects.get(pk=plain.pk).title == 'Buyer'


def test_no_save_answer_carries_the_password_or_a_files_content(world):
    result = save_record(Actor(user=world['admin']),
                         {'model_name': 'contact', 'id': world['me'].pk, 'title': 'Buyer'})
    assert 'password' not in result.record and result.record['title'] == 'Buyer'

    doc = Document.objects.create(name='held.txt', config={'inline_content_b64': 'aGVsZA==',
                                                           'inline_encoding': 'base64'})
    result = save_record(Actor(user=world['admin']),
                         {'model_name': 'document', 'id': doc.pk, 'description': 'a note'})
    assert 'inline_content_b64' not in (result.record.get('config') or {})
    assert 'inline_encoding' not in (result.record.get('config') or {})


def test_our_own_code_still_gets_the_columns(world):
    result = save_record(Actor.system(), {'model_name': 'order', 'id': world['order'].pk,
                                          'attention': 'Lee'})
    assert result.record['terms'] == 'N30' and 'totals' in result.record


def test_a_customers_command_answer_holds_what_their_read_holds(world):
    action = Action.objects.create(security_level=1, contact_id=world['me'].pk,
                                   refs={'links': {'customer': [{'id': world['mine'].pk}]}})
    client = _client(world['me'])
    read = wcapi_get(client, {'model_name': 'action', 'id': action.pk}).json()['data']['record']

    response = client.post(f'/wcapi/action/{action.pk}/comment/', {'text': 'Still leaking.'},
                           format='json')

    assert response.status_code == 200, response.json()
    record = response.json()['data']['record']
    assert record['id'] == action.pk
    for hidden in ('refs', 'metadata', 'contact', 'assigned_to', 'security_level'):
        assert hidden not in record
    assert set(record) <= set(read) | {'comments'}
    assert set(record.get('comments') or {}) <= {'public'}


def _echoing(model_key, *names):
    """A command that hands back the named columns of its record, and one word of its own."""
    from apps.core.services.verbs import command_spec

    def base(ctx):
        return {**{name: getattr(ctx.obj, name) for name in names}, 'checked': 1}
    return command_spec(model_key, base, says=('checked',))


def test_a_commands_own_result_holds_no_leaf_the_customers_read_hides(world, monkeypatch):
    from apps.core.services.verbs import COMMANDS
    monkeypatch.setitem(COMMANDS, ('action', 'comment'), _echoing('action', 'id', 'security_level', 'refs'))
    action = Action.objects.create(security_level=1, contact_id=world['me'].pk,
                                   refs={'links': {'customer': [{'id': world['mine'].pk}]}})

    response = _client(world['me']).post(f'/wcapi/action/{action.pk}/comment/', {}, format='json')

    assert response.status_code == 200, response.json()
    assert response.json()['data']['result'] == {'id': action.pk, 'checked': 1}


def test_no_command_answer_carries_a_connections_secret_even_to_an_admin(monkeypatch, django_user_model):
    from apps.core.services.verbs import COMMANDS
    from apps.sync.models import Connection
    monkeypatch.setitem(COMMANDS, ('connection', 'clocks'), _echoing('connection', 'name', 'encryption'))
    conn = Connection(name='Partner', type='api', status='active')
    conn.set_sync_key('harmless-value')
    conn.save()
    boss = django_user_model.objects.create_user(email='boss@wc.test', password='x', username='',
                                                 is_superuser=True, role='admin')

    response = _client(boss).post(f'/wcapi/connection/{conn.pk}/clocks/', {}, format='json')

    assert response.status_code == 200, response.json()
    data = response.json()['data']
    assert data['result'] == {'name': 'Partner', 'checked': 1}
    assert data['record']['name'] == 'Partner' and 'encryption' not in data['record']
    assert 'harmless-value' not in response.content.decode() and 'fernet' not in response.content.decode()


def test_a_commands_one_number_for_a_structured_column_goes_to_a_role_that_views_it(world, monkeypatch, django_user_model):
    from apps.core.services.verbs import COMMANDS, command_spec
    base = lambda ctx: {'metadata': 2, 'checked': 1}  # noqa: E731
    monkeypatch.setitem(COMMANDS, ('action', 'comment'), command_spec('action', base, says=('checked',)))
    action = Action.objects.create(security_level=1, contact_id=world['me'].pk,
                                   refs={'links': {'customer': [{'id': world['mine'].pk}]}})
    boss = django_user_model.objects.create_user(email='boss@wc.test', password='x', username='',
                                                 is_superuser=True, role='admin')

    hers = _client(boss).post(f'/wcapi/action/{action.pk}/comment/', {}, format='json')
    mine = _client(world['me']).post(f'/wcapi/action/{action.pk}/comment/', {}, format='json')

    assert hers.json()['data']['result'] == {'metadata': 2, 'checked': 1}
    assert mine.json()['data']['result'] == {'checked': 1}
