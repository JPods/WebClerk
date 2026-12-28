"""The save door takes a value, or refuses it, or says it was not kept: nothing sent is dropped without a word
(L9-004, L9-012, L9-022, L9-024 to L9-028, L9-101, L9-103)."""
import pytest
from django.utils.crypto import get_random_string

from apps.core.models import Action, Contact
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.orgs.models import Customer
from apps.products.models import Item
from apps.transactions.models import Order, OrderLine
from tests.test_admitted_commands import role_block  # noqa: F401
from tests.test_time_entry import new_york, steve  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def boss(django_user_model):
    return Actor(user=django_user_model.objects.create_superuser(
        email='saver@example.com', password=get_random_string(20), name_first='S', name_last='R'))


def _save(actor, record, **data):
    key = record._meta.model_name
    return save_record(actor, data, model_key=key, record_id=record.pk)


def _refused(actor, record, **data):
    with pytest.raises(Refused) as caught:
        _save(actor, record, **data)
    record.refresh_from_db()
    return caught.value


# ── a record's own fields ──────────────────────────────────────────────

@pytest.mark.parametrize('sent, kept', [('-5', -5), (' 12 ', 12), ('12.0', 12), (7, 7)])
def test_a_whole_number_typed_as_text_is_that_number(boss, sent, kept):
    order = Order.objects.create()
    assert _save(boss, order, line_increment=sent).obj.line_increment == kept


@pytest.mark.parametrize('sent', ['1,200', 'abc', '12.7', 12.7, {'n': 1}])
def test_what_is_no_whole_number_is_refused_not_guessed(boss, sent):
    order = Order.objects.create(line_increment=10)
    refused = _refused(boss, order, line_increment=sent)
    assert refused.code == 'invalid_field' and 'line_increment' in refused.details[0]
    assert order.line_increment == 10


def test_a_mode_there_is_not_and_text_for_an_object_are_refused(boss):
    order = Order.objects.create(config={})
    assert "'append' is not a mode" in _refused(boss, order, status={'mode': 'append', 'value': 'x'}).details[0]
    assert 'an object or a list' in _refused(boss, order, config='abc').details[0]
    # an object with a key of its own beside "mode" is a value
    action = Action.objects.create(action={'en': 'x'})
    assert _save(boss, action, action={'mode': 'word', 'en': 'y'}).obj.action['en'] == 'y'


def test_a_path_that_leads_nowhere_is_refused(boss):
    contact = Contact.objects.create(name_first='P', prefs={'tags': ['a']})
    assert 'leads to nothing' in _refused(boss, contact, **{'prefs.tags.7': 'b'}).details[0]


def test_a_null_that_clears_nothing_is_said(boss):
    order = Order.objects.create(customer=Customer.objects.create(company='Kept Co'))
    saved = _save(boss, order, customer=None, status='open')
    assert saved.obj.customer_id and any('Not cleared: customer' in m for m in saved.messages)
    assert not any('Not cleared' in m for m in _save(boss, order, vendor=None).messages)      # it was empty


def test_a_dotted_path_is_judged_as_the_same_key_sent_whole_is(boss):
    order = Order.objects.create()
    whole = _refused(boss, order, config={'no_such_key': 1})
    dotted = _refused(boss, order, **{'config.no_such_key': 1})
    assert (whole.code, dotted.code) == ('envelope_invalid',) * 2
    # A record stored before its schema knew the key is not held up by it.
    Order.objects.filter(pk=order.pk).update(config={'no_such_key': 1})
    assert _save(boss, order, **{'prefs.tags': ['a'], 'config.no_such_key': 2}).obj.prefs['tags'] == ['a']


@pytest.mark.parametrize('prefs', [{'userdefined': 'abc'}, {'tags': 'x'}, {'search': 'x'}])
def test_a_wrong_type_in_an_envelope_is_refused_not_read_as_empty(boss, prefs):
    assert _refused(boss, Order.objects.create(), prefs=prefs).code == 'envelope_invalid'


def test_every_registered_model_is_checked_by_its_own_schema():
    from apps.core.constants.model_registry import MODEL_REGISTRY
    from apps.core.services.door import resolve_model
    from common.schemas.defaults import _APP_SCHEMA_MAP, schema_classes
    asked = [key for key in MODEL_REGISTRY if key in _APP_SCHEMA_MAP]
    assert len(asked) > 40
    assert [key for key in asked if schema_classes(resolve_model(key)[1]) != schema_classes(key)] == []


# ── what the role may not keep ─────────────────────────────────────────

def test_a_save_that_keeps_nothing_writes_nothing(steve, role_block):
    role_block('order', steve.role, view=['id', 'status', 'priority'], edit=['status'], scope={}, edit_scope={})
    order = Order.objects.create(priority='low')
    saved = _save(Actor(user=steve), order, priority='high')
    assert any(m.startswith('Not saved: priority') for m in saved.messages)
    assert saved.version == order.version


# ── what follows the save ──────────────────────────────────────────────

def test_a_failed_keyword_build_keeps_the_words_it_had_and_is_said(boss, monkeypatch):
    from apps.core.services import record_keywords
    order = Order.objects.create()
    before = _save(boss, order, status='open').obj.refs['keywords']
    assert before
    monkeypatch.setattr(record_keywords, 'build_keywords_for_record', lambda *a: [])
    saved = _save(boss, order, priority='high')
    assert any('search words could not be refreshed' in m for m in saved.messages)
    order.refresh_from_db()
    assert order.refs['keywords'] == before


def test_a_failed_org_copy_undoes_the_save(boss, monkeypatch):
    from apps.transactions.services import denormalize_org_links as module
    order = Order.objects.create(priority='low')

    def broken(*a):
        raise RuntimeError('org copy')
    monkeypatch.setattr(module, 'denormalize_org_links', broken)
    with pytest.raises(RuntimeError):
        _save(boss, order, priority='high')
    order.refresh_from_db()
    assert order.priority == 'low'


def test_an_action_hook_that_fails_is_told_and_its_half_work_undone(boss, monkeypatch):
    from apps.core.services import action_links
    from apps.docs.models import LinkageEntry
    action = Action.objects.create(action={'en': 'x'})

    def broken(*a, **k):
        raise RuntimeError('no schedule')
    monkeypatch.setattr(action_links, 'check_and_reschedule_children', broken)
    _save(boss, action, duration=3, _attachments=[1, 2])
    action.refresh_from_db()
    assert action.duration == 3                                      # the base stands
    assert not LinkageEntry.objects.filter(record_id=action.pk, model_name='action').exists()
    assert Action.objects.filter(refs__hook_fault__record_id=action.pk).exists()      # and the admins are told


def test_an_attachment_that_is_no_document_is_refused(boss):
    action = Action.objects.create(action={'en': 'x'})
    assert _refused(boss, action, _attachments=[1, 'two']).code == 'attachment_not_an_id'


# ── a line's values are read as a header's are ─────────────────────────

@pytest.fixture
def order():
    order = Order.objects.create()
    OrderLine.objects.create(order=order, item_fk=Item.objects.create(name='Nut', sku='JUDGED-NUT'), quantity={'active': 1})
    return order


@pytest.mark.parametrize('sent, code, said', [
    ({'line_number': 'abc'}, 'invalid_field', 'whole number'),
    ({'price': 'abc'}, 'invalid_field', 'an object or a list'),
    ({'price_level': 'gold'}, 'invalid_price_level', 'Line 10'),
    ({'config': {'no_such_key': 1}}, 'envelope_invalid', 'no_such_key'),
    ({'prefs': {'tags': 'x'}}, 'envelope_invalid', 'tags'),
])
@pytest.mark.parametrize('new', [False, True])
def test_a_lines_value_is_refused_where_a_headers_is(order, sent, code, said, new):
    line = order.lines.get()
    OrderLine.objects.filter(pk=line.pk).update(line_number=10)
    named = {'item': {'item_id': line.item_fk_id}, **({'line_number': 10} if 'line_number' not in sent else {})} if new else {'id': line.pk}
    # The server's own save (a conversion, an import): a person's undeclared keys stop at the role's list first.
    refused = _refused(Actor.system(source='test'), order, lines=[{**named, **sent}])
    assert (refused.code, said in refused.message) == (code, True), refused.message
    assert order.lines.count() == 1


def test_a_lines_good_values_are_kept_and_an_empty_number_changes_nothing(boss, order):
    line = order.lines.get()
    _save(boss, order, lines=[{'id': line.pk, 'line_number': '30', 'price_level': 'RETAIL', 'price': {'unit': 5}}])
    line.refresh_from_db()
    assert (line.line_number, line.price_level, float(line.price['unit'])) == (30, 'retail', 5.0)
    _save(boss, order, lines=[{'id': line.pk, 'line_number': '', 'description': 'x'}] if hasattr(line, 'description')
          else [{'id': line.pk, 'line_number': ''}])
    line.refresh_from_db()
    assert line.line_number == 30
