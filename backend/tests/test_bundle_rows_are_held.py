"""What the row importer holds a bundle to before anything is written (bundle door review B2's model
list, B5, B6 and the preview of B1).

- Only the listed models come in; the commands' registration reads the same list.
- The preview says, per row, the model, whether it makes or changes a record, and every field.
- A bundle imported once is not imported again.
- A received bundle is held to its Connection: active and this database's own, or it is refused; a row outside
  the Connection's role or scope is left out and told (Bill, 2026-12-26, Q680; before that ruling it was refused).
"""
import uuid

import pytest

from apps.core.constants.model_registry import MODEL_REGISTRY
from apps.core.models import Contact
from apps.core.services import access
from apps.core.services.verbs import COMMANDS
from apps.orgs.models import Customer
from apps.products.models import Item
from apps.sync.models import Bundle, Connection
from apps.sync.services import bundle_import
from tests.utils import sign_in, sign_out

pytestmark = pytest.mark.django_db
ALICE, ATHENA = 'alice@wc.test', 'athena@wc.test'


@pytest.fixture(autouse=True)
def agents(settings):
    settings.ALICE_WC_EMAIL, settings.ATHENA_WC_EMAIL = ALICE, ATHENA


def _client(client, django_user_model, email, **kw):
    from tests.helpers.agents import role_or_mark
    user = django_user_model.objects.create_user(email=email, password='x', username='', config=role_or_mark(email), **kw)
    sign_in(client, user)
    return client


def _boss(client, django_user_model):
    return _client(client, django_user_model, f'boss-{Contact.objects.count()}@wc.test', is_superuser=True, role='admin')


def _bundle(records, direction='push', **conn):
    connection = Connection.objects.create(**{'name': 'Outside cleanup', 'type': 'manual', **conn})
    return Bundle.objects.create(connection=connection, direction=direction, model_name='item',
                                 payload={'records': records})


def _cmd(client, bundle, verb):
    r = client.post(f'/wcapi/bundle/{bundle.pk}/{verb}/', {}, content_type='application/json')
    body = r.json()
    return r.status_code, (body.get('data') or {}).get('result', body.get('data')), body


def _approve_both(client, django_user_model, bundle):
    for email in (ALICE, ATHENA):
        sign_out(client)
        user = Contact.objects.filter(email=email).first()
        if user:
            sign_in(client, user)
        else:
            _client(client, django_user_model, email, role='agent')
        status, _, body = _cmd(client, bundle, 'approve')
        assert status == 200, body


def _item(**kw):
    return {'model_name': 'item', 'uuid': str(uuid.uuid4()), 'name': 'zz Widget', **kw}


# ── the model list ──────────────────────────────────────────────────────

def test_the_registration_and_the_reader_use_one_list():
    for verb in ('preview', 'import'):
        assert set(bundle_import.IMPORTABLE) <= set(COMMANDS[('bundle', verb)]['posts'])
    assert not set(bundle_import.IMPORTABLE) & set(bundle_import.NEVER_IMPORTED)
    assert set(bundle_import.IMPORTABLE) | set(bundle_import.NEVER_IMPORTED) <= set(MODEL_REGISTRY)


@pytest.mark.parametrize('key', sorted(set(MODEL_REGISTRY) - set(bundle_import.IMPORTABLE)))
def test_every_model_not_on_the_list_is_refused_by_name(key):
    b = _bundle([_item(), {'model_name': key, 'uuid': str(uuid.uuid4()), 'name': 'zz'}])
    with pytest.raises(bundle_import.Refused) as refused:
        bundle_import._records(b)
    assert refused.value.code == 'model_not_importable' and key in refused.value.message
    assert refused.value.details['rows'] == [1]


def test_a_connection_in_a_bundle_stops_preview_approval_and_import(client, django_user_model):
    marker = 'zz-harmless-marker'
    b = _bundle([_item(), {'model_name': 'connection', 'uuid': str(uuid.uuid4()), 'name': 'zz Second',
                           'type': 'api', 'status': 'active', 'encryption': {'note': marker}}])
    _boss(client, django_user_model)
    for verb in ('preview', 'import'):
        status, _, body = _cmd(client, b, verb)
        assert status == 409 and body['error']['code'] == 'model_not_importable', body
        assert marker not in str(body)
    sign_out(client)
    _client(client, django_user_model, ALICE, role='agent')
    status, _, body = _cmd(client, b, 'approve')
    assert status == 409 and body['error']['code'] == 'model_not_importable', body
    assert Connection.objects.count() == 1 and not Item.objects.filter(name='zz Widget').exists()
    b.refresh_from_db()
    assert marker not in str(b.config)


# ── the preview ─────────────────────────────────────────────────────────

def test_the_preview_names_the_model_what_happens_and_every_field(client, django_user_model):
    known = Item.objects.create(name='zz Known', sku='ZZ-K1', description='as it was')
    b = _bundle([{'model_name': 'item', 'uuid': str(known.uuid), 'name': 'zz Known', 'sku': 'ZZ-K2',
                  'description': 'as it was'},
                 _item(sku='ZZ-N1')])
    _boss(client, django_user_model)
    status, result, body = _cmd(client, b, 'preview')
    assert status == 200, body
    changes, makes = result['rows']
    assert (changes['model'], changes['action']) == ('item', 'update')
    assert changes['fields'] == ['sku'], 'only what differs from the stored record'
    assert changes['overwrites'] is True and result['summary']['overwrites'] == 1
    assert (makes['model'], makes['action']) == ('item', 'new')
    assert makes['fields'] == ['name', 'sku'] and 'overwrites' not in makes


def test_the_preview_names_a_field_and_never_its_value():
    person = Contact.objects.create(email='zz-person@example.com', name_first='Zz')
    stand_in = 'zz-not-a-real-value'
    row = {'model_name': 'contact', 'uuid': str(person.uuid), 'password': stand_in, '_points_to': {'customer': str(uuid.uuid4())}}
    fields = bundle_import.fields_of(row, person)
    assert fields == ['_points_to.customer', 'password'] and stand_in not in str(fields)
    nested = {'model_name': 'contact', 'uuid': str(person.uuid), 'name_first': 'Zz', 'config': {'zz_a': {'zz_b': 1}}}
    assert bundle_import.fields_of(nested, person) == ['config.zz_a.zz_b'], 'a branch by its leaves; what is unchanged is left out'


def test_a_documents_lines_are_named_in_the_preview():
    row = {'model_name': 'order', 'uuid': str(uuid.uuid4()), 'attention': 'zz',
           'lines': [{'quantity': {'active': 2}, '_points_to': {'item': str(uuid.uuid4())}}]}
    assert bundle_import.fields_of(row) == ['attention', 'lines[0]._points_to.item', 'lines[0].quantity.active']


# ── once ────────────────────────────────────────────────────────────────

def test_an_imported_bundle_is_not_imported_again_over_newer_work(client, django_user_model):
    row = _item(sku='ZZ-ONCE')
    b = _bundle([row])
    _boss(client, django_user_model)
    assert _cmd(client, b, 'preview')[0] == 200
    boss = Contact.objects.get(is_superuser=True)
    _approve_both(client, django_user_model, b)
    sign_out(client)
    sign_in(client, boss)
    status, result, body = _cmd(client, b, 'import')
    assert status == 200 and result['created'] == 1, body
    Item.objects.filter(uuid=row['uuid']).update(name='zz Changed here since')

    status, _, body = _cmd(client, b, 'import')

    assert status == 409 and body['error']['code'] == 'already_imported', body
    assert Item.objects.get(uuid=row['uuid']).name == 'zz Changed here since'


# ── the Connection a bundle came over ───────────────────────────────────

def _grant(model_key, role, block):
    from apps.core.models.setting import Setting
    setting = Setting.objects.filter(purpose='wc:model', parent_model=model_key).first()
    config = dict(setting.config or {})
    acc = dict(config.get('access') or {})
    acc['roles'] = {**(acc.get('roles') or {}), role: block}
    config['access'] = acc
    setting.config = config
    setting.save(update_fields=['config'])
    access.clear_cache()


@pytest.fixture
def two_customers():
    # Level 1: inside what a Connection's role reads at all (access.LEVEL_CEILING).
    yield (Customer.objects.create(company='zz Theirs', security_level=1),
           Customer.objects.create(company='zz Another', security_level=1))
    access.clear_cache()


def _received(records, mine, **conn):
    _grant('customer', 'sales', {'view': ['id', 'uuid', 'company'], 'edit': ['company'],
                                 'scope': {'id__in': '$user.org_ids.customer'}})
    return _bundle(records, direction='pull', **{'name': 'Partner', 'type': 'api', 'status': 'active',
                                                 'role': 'sales', 'scope': {'customer': [mine.pk]}, **conn})


def _customer_row(customer, **kw):
    return {'model_name': 'customer', 'uuid': str(customer.uuid), 'company': customer.company + ' Ltd', **kw}


def _split(bundle):
    from apps.sync.services import bundle_left_out
    return bundle_left_out.split(bundle, bundle_import._records(bundle))


def test_a_row_inside_the_connections_scope_is_read(two_customers):
    mine, _ = two_customers
    b = _received([_customer_row(mine)], mine)
    writes, left = _split(b)
    assert left == [] and writes == bundle_import._records(b)


def test_a_row_outside_the_connections_scope_is_left_out_by_name(two_customers, client, django_user_model):
    """Q680: it refused the whole bundle; it is now the one row that stays out."""
    mine, other = two_customers
    b = _received([_customer_row(mine), _customer_row(other)], mine)
    _boss(client, django_user_model)
    status, result, body = _cmd(client, b, 'preview')
    assert status == 200, body
    assert [r['action'] for r in result['rows']] == ['update', 'left_out']
    [said] = result['left_out']
    assert f'Row 1 (customer {other.uuid})' in said and 'scope' in said
    other.refresh_from_db()
    assert other.company == 'zz Another'


def test_a_pointer_outside_the_connections_scope_leaves_its_row_out(two_customers):
    mine, other = two_customers
    _grant('order', 'sales', {'view': ['id', 'customer_id'], 'edit': ['customer_id'], 'create': True, 'scope': {}})
    order = {'model_name': 'order', 'uuid': str(uuid.uuid4()), '_points_to': {'customer': str(other.uuid)}}
    writes, [left] = _split(_received([order], mine))
    assert writes == [None] and left['whole'] and left['list'] == 'scope'
    assert "_points_to.customer names a customer outside this Connection's scope" in left['why']
    inside = {**order, '_points_to': {'customer': str(mine.uuid)}}
    writes, left = _split(_received([inside], mine, name='Partner 2'))
    assert left == [] and writes[0]['_points_to'] == inside['_points_to']


def test_a_new_record_the_connections_role_may_not_create_is_left_out(two_customers):
    mine, _ = two_customers
    writes, [left] = _split(_received([_item()], mine))
    assert writes == [None] and (left['list'], left['why']) == ('create', 'role sales may not create a item')


@pytest.mark.parametrize('conn, says', [({'status': 'paused'}, 'not active'), ({'role': ''}, 'holds no role'),
                                        ({'owned_by': 'another-installation/another_db'}, 'belongs to database')])
def test_a_connection_that_is_paused_roleless_or_anothers_brings_nothing_in(two_customers, conn, says):
    mine, _ = two_customers
    owner = conn.pop('owned_by', None)
    b = _received([_customer_row(mine)], mine, **conn)
    if owner:
        Connection.objects.filter(pk=b.connection_id).update(owned_by=owner)
        b.connection.refresh_from_db()
    with pytest.raises(bundle_import.Refused) as refused:
        bundle_import._records(b)
    assert refused.value.code == 'outside_connection' and says in refused.value.message


def test_a_bundle_a_person_placed_here_is_not_held_to_a_connections_role(two_customers):
    mine, other = two_customers
    b = _bundle([_customer_row(other)])                     # direction push: made here, not received
    assert len(bundle_import._records(b)) == 1
