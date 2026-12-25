"""A payload key is read one way, by the door's judgement and by the assignment (L9-020).

A key is a field name, or a dotted path into one of the record's JSON fields; a selector picks an
element of a list inside the JSON. A key that is neither is refused, and nothing is written. One
case per guard that reads a key by its name: the edit list, the system fields, the system dates,
ida, id, the server-kept leaves and a document's lock.
"""
import pytest

from apps.core.models import Contact
from apps.core.services.door import Actor, Refused
from apps.core.services.json_ops import PathRefused, apply_json_op, parse_path, plain_path
from apps.core.services.save import save_record
from apps.docs.models import Document
from apps.orgs.models import OrgBase
from apps.transactions.models import Order

pytestmark = pytest.mark.django_db

SELECT = '[a=b]'


@pytest.fixture
def world():
    mine = OrgBase.objects.create(company='Acme', org_type='customer', security_level=1)
    me = Contact.objects.create(email='buyer@acme.example', role='customer', customer_id=mine.pk,
                                security_level=1)
    admin = Contact.objects.create(email='admin@seller.example', role='admin')
    order = Order.objects.create(customer_id=mine.pk, security_level=1, ida='SO-A1', terms='N30',
                                 status='open', attention='Pat')
    return {'me': Actor(user=me), 'admin': Actor(user=admin), 'order': order}


def _stored(order):
    return Order.objects.filter(pk=order.pk).values().get()


def _refused(actor, model, pk, key, value):
    with pytest.raises(Refused) as refused:
        save_record(actor, {'model_name': model, 'id': pk, key: value})
    assert refused.value.status == 400 and refused.value.code == 'unknown_field'
    return refused.value


# ── the parser ────────────────────────────────────────────────────────

def test_a_field_name_and_a_path_into_json_are_understood():
    assert parse_path('status') == [{'key': 'status'}]
    assert parse_path('config.views[name=Bill].list') == [
        {'key': 'config'}, {'key': 'views', 'selector': ('name', 'Bill')}, {'key': 'list'}]
    assert plain_path('config.views[name=Bill].list') == 'config.views.list'


@pytest.mark.parametrize('key', ['status' + SELECT, 'config' + SELECT + '.x', 'config.', '.config',
                                 'config..x', 'config.views[', 'config.views]x', 'config.views[a]',
                                 'config.views[a=b]c', 'config._x', ''])
def test_a_key_that_is_neither_is_refused_by_the_parser(key):
    with pytest.raises(PathRefused):
        parse_path(key)


def test_a_path_still_writes_inside_json_and_nowhere_else():
    held = {'config': {'views': [{'name': 'Bill', 'list': []}]}}
    assert apply_json_op(held, 'config.views[name=Bill].list', 'update', ['ida'])
    assert held['config']['views'][0]['list'] == ['ida']
    with pytest.raises(PathRefused):
        apply_json_op(held, 'config', 'update', {})                  # a field alone is no path
    order = Order(status='open')
    with pytest.raises(PathRefused):
        apply_json_op(order, 'status.x', 'update', 'y')              # not a JSON field
    assert order.status == 'open'


# ── the door, one case per guard ──────────────────────────────────────

@pytest.mark.parametrize('column, value', [
    ('terms', 'COD'),               # not in the customer's edit list
    ('status', 'complete'),
    ('security_level', 2),
    ('version', 1),                 # a system field
    ('is_archived', True),
    ('dt_created', 1),              # a system date
    ('dt_journaled', 1),
    ('ida', 'SO-Z9'),               # identity
    ('uuid', '00000000-0000-4000-8000-000000000000'),
    ('id', 1),
    ('customer', 1),
])
def test_a_column_with_a_selector_is_refused_and_nothing_is_written(world, column, value):
    order, before = world['order'], _stored(world['order'])
    for actor in (world['me'], world['admin'], Actor.system()):
        _refused(actor, 'order', order.pk, column + SELECT, value)
        assert _stored(order) == before


def test_the_refusal_says_what_a_key_is(world):
    refusal = _refused(world['me'], 'order', world['order'].pk, 'terms' + SELECT, 'COD')
    assert 'terms' in refusal.message and 'selector' in refusal.message


def test_a_save_the_role_may_make_still_goes_through(world):
    save_record(world['me'], {'model_name': 'order', 'id': world['order'].pk, 'attention': 'Lee'})
    assert _stored(world['order'])['attention'] == 'Lee'


def test_a_lock_is_not_lifted_by_a_save(world):
    order = world['order']
    lock = {'dt': 1, 'by': {'id': None, 'name': 'Sam'}, 'reason': 'audit', 'status_before': 'open'}
    Order.objects.filter(pk=order.pk).update(status='locked', metadata={'health': {'lock': lock}})
    before = _stored(order)
    for actor in (world['me'], world['admin']):
        _refused(actor, 'order', order.pk, 'metadata' + SELECT, {})
        assert _stored(order) == before
    assert _stored(order)['metadata']['health']['lock'] == lock


def test_a_server_kept_leaf_is_kept_however_the_key_is_written(world):
    doc = Document.objects.create(name='a.txt', path={'local': 'documents/a.txt'},
                                  config={'quarantine': {'status': 'held'}})
    for key, value in (('path' + SELECT, {}), ('config.quarantine' + SELECT, {'status': 'clean'}),
                       ('config.quarantine.status', 'clean')):
        try:
            save_record(world['admin'], {'model_name': 'document', 'id': doc.pk, key: value})
        except Refused as refused:
            assert refused.status == 400
        doc.refresh_from_db()
        assert doc.path == {'local': 'documents/a.txt'}
        assert doc.config['quarantine'] == {'status': 'held'}


def test_a_dotted_path_under_a_column_that_is_not_json_is_refused_for_our_own_code_too(world):
    order, before = world['order'], _stored(world['order'])
    with pytest.raises(Refused) as refused:
        save_record(Actor.system(), {'model_name': 'order', 'id': order.pk, 'status.x': 'y'})
    assert refused.value.status == 400
    assert _stored(order) == before
