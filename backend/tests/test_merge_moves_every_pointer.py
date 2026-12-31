"""A merge refuses every kind of record whose deletion moves money or stock, and moves every pointer to an
organization or a contact, wherever it is kept, or is refused whole (review of fix/s2-records, A1 to A3)."""
import time
import typing

import pytest
from django.apps import apps
from django.db import models
from django.utils.crypto import get_random_string
from pydantic import BaseModel as Schema

from apps.accounts.models import Ledger
from apps.core.models import Action, Contact, Lesson, Pending, Setting
from apps.core.services import merge_links, record_dedup
from apps.core.services.bundle_references import _CONTACT, _ORG, _SAID_BY, references
from apps.core.services.door import Actor, Refused
from apps.core.services.save import save_record
from apps.docs.models import LinkageEntry
from apps.orgs.models import Customer, OrgBase, Rep, Vendor
from apps.products.models import Catalog, Item, Serial
from apps.transactions.models import Cash, Invoice, InvoiceLine, Order, OrderLine, TimeSheet

pytestmark = pytest.mark.django_db
POSTED = 1_798_000_000_000


@pytest.fixture(autouse=True)
def journal(tmp_path, monkeypatch):
    monkeypatch.setattr(record_dedup, 'DEDUP_JOURNAL_DIR', tmp_path)


@pytest.fixture
def boss(django_user_model):
    return Actor(user=django_user_model.objects.create_superuser(
        email='merger@example.com', password=get_random_string(20), name_first='M', name_last='G'))


@pytest.fixture
def admin(django_user_model):
    user = django_user_model.objects.create_user(
        email='adm@example.com', password=get_random_string(20), name_first='A', name_last='D')
    django_user_model.objects.filter(pk=user.pk).update(role='admin', is_staff=True, is_employee=True)
    user.refresh_from_db()
    return Actor(user=user)


def _merge(actor, model, winner, *losers):
    return record_dedup.merge_records(actor, model, winner.pk, [x.pk for x in losers])


def _two(model, **fields):
    return [model.objects.create(**{name: n}, **fields) for n in 'WL'
            for name in ('name_first' if model is Contact else 'company',)]


def _refused(actor, model, winner, loser):
    with pytest.raises(Refused) as caught:
        _merge(actor, model, winner, loser)
    assert type(loser).objects.filter(pk=loser.pk).exists()
    return caught.value


# ── A1: the kinds ─────────────────────────────────────────────────────

@pytest.mark.parametrize('who', ['boss', 'admin'])
def test_two_payments_are_not_merged_nor_offered_as_duplicates(request, who):
    actor, customer = request.getfixturevalue(who), Customer.objects.create(company='C')
    kept, lost = [Cash.objects.create(customer=customer, amount=n, available=n) for n in (10, 25)]
    ledger = sorted(Ledger.objects.values_list('model_name', 'parent_id', 'value_available'))
    said = _refused(actor, 'cash', kept, lost)
    assert said.code == 'kind_not_merged' and 'reverse' in said.message
    assert sorted(Ledger.objects.values_list('model_name', 'parent_id', 'value_available')) == ledger
    with pytest.raises(Refused, match='not merged'):
        record_dedup.find_duplicates(actor, 'cash', ['amount'])


@pytest.mark.parametrize('name', ['invoice', 'order'])
def test_documents_without_lines_are_not_merged(boss, name):
    customer = Customer.objects.create(company='C')
    model = apps.get_model('transactions', name)
    assert _refused(boss, name, *[model.objects.create(customer=customer) for _ in 'WL']).code == 'kind_not_merged'


def test_a_bare_item_is_not_merged(boss):
    assert _refused(boss, 'item', *[Item.objects.create(name='Nut', sku=f'NUT-{n}') for n in 'WL']).code == 'kind_not_merged'


def test_only_organizations_and_contacts_merge_and_the_search_reads_the_same_list(boss):
    from apps.core.constants.model_registry import MODEL_REGISTRY
    merges = set()
    for key in MODEL_REGISTRY:
        try:
            merge_links.mergeable(key)
            merges.add(key)
        except Refused:
            with pytest.raises(Refused):
                record_dedup.find_duplicates(boss, key, ['ida'])
    assert merges == set(merge_links.MERGEABLE)
    for key in merges:
        assert record_dedup.find_duplicates(boss, key, ['ida'])['groups'] is not None


# ── A2: pointers inside JSON ──────────────────────────────────────────

def test_a_customers_contract_catalog_prices_for_the_winner(boss):
    from apps.products.services.price_resolver import _assigned_catalogs
    winner, loser = _two(Customer)
    both, one = [Catalog.objects.create(code=c, name=c, applies_to={'customers': ids}, dt_effective_start=1)
                 for c, ids in (('BOTH', [winner.pk, loser.pk]), ('ONE', [loser.pk]))]
    _merge(boss, 'customer', winner, loser)
    both.refresh_from_db(), one.refresh_from_db()
    assert both.applies_to['customers'] == one.applies_to['customers'] == [winner.pk]
    assert len(_assigned_catalogs(winner, '', int(time.time() * 1000))) == 2


def test_a_reps_commission_and_customers_are_the_winners(boss):
    winner, loser = _two(Rep)
    customer = Customer.objects.create(company='C')
    commission = {'reps': [{'rep_id': loser.pk, 'name': 'L', 'amount': 50}], 'total': 50}
    order = Order.objects.create(customer=customer, rep_id=loser.pk, commission=commission)
    line = OrderLine.objects.create(order=order, rep_id=loser.pk, commission=commission, quantity={'active': 1})
    held = line.commission['reps'][0]['amount']
    OrgBase.objects.filter(pk=customer.pk).update(refs={'links': {'reps': [{'id': loser.pk}, {'id': winner.pk}]}},
                                                  relations={'rep_ids': [loser.pk]})
    _merge(boss, 'rep', winner, loser)
    for row in (order, line, customer):
        row.refresh_from_db()
    assert order.rep_id == line.rep_id == winner.pk
    assert order.commission['reps'][0]['rep_id'] == line.commission['reps'][0]['rep_id'] == winner.pk
    assert line.commission['reps'][0]['amount'] == held
    assert [e['id'] for e in customer.refs['links']['reps']] == [winner.pk] == customer.relations['rep_ids']


@pytest.mark.parametrize('where', ['header', 'line'])
def test_a_second_rep_on_a_posted_invoice_is_not_merged_away(boss, where):
    winner, loser = _two(Rep)
    main = Rep.objects.create(company='Main')
    split = {'reps': [{'rep_id': main.pk, 'amount': 5}, {'rep_id': loser.pk, 'amount': 50}], 'total': 55}
    invoice = Invoice.objects.create(customer=Customer.objects.create(company='C'), rep_id=main.pk)
    line = InvoiceLine.objects.create(invoice=invoice, quantity={'active': 1})
    (type(invoice) if where == 'header' else InvoiceLine).objects.filter(
        pk=(invoice if where == 'header' else line).pk).update(commission=split)
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=POSTED)
    said = _refused(boss, 'rep', winner, loser)
    assert 'posted' in said.message and 'commission.reps.rep_id' in said.message


def test_hours_and_serials_go_to_the_winner(boss):
    from apps.core.services.action_clock import bill_to
    winner, loser = _two(Customer)
    action = Action.objects.create(action={'en': 'x'}, config={'billable': {'is_billable': True, 'customer_id': loser.pk, 'company': 'L'}})
    sheet = TimeSheet.objects.create(contact=Contact.objects.create(name_first='P'), dt_begin=1,
                                     config={'lines': [{'key': 'a', 'customer_id': loser.pk}]})
    serial = Serial.objects.create(serial_ida='S-1')
    Serial.objects.filter(pk=serial.pk).update(site={'customer_id': loser.pk}, config={'actions': [{'org_id': loser.pk}]})
    _merge(boss, 'customer', winner, loser)
    for row in (action, sheet, serial):
        row.refresh_from_db()
    assert bill_to(action)[1] == {'customer_id': winner.pk}
    assert sheet.config['lines'][0]['customer_id'] == serial.site['customer_id'] == serial.config['actions'][0]['org_id'] == winner.pk


def test_what_a_person_is_named_on_names_the_winner(boss):
    from apps.ai_assistant.models import AiMessage
    from apps.docs.models import QuestionAnswer
    winner, loser = _two(Contact)
    message = AiMessage.objects.create(sender_contact_id=loser.pk, receiver_contact_id=loser.pk)
    question = QuestionAnswer.objects.create(question='q', put_to=[{'id': loser.pk}], asked_by={'id': loser.pk})
    action = Action.objects.create(action={'en': 'x'})
    Action.objects.filter(pk=action.pk).update(
        assigned_to=[{'id': loser.pk}, {'id': winner.pk}], updated_by=[{'id': loser.pk, 'dt': 1}, {'id': winner.pk, 'dt': 2}],
        actions={'who': loser.pk}, comments={'process': [{'user_id': loser.pk, 'comment': 'c'}]},
        config={'inquiry': {'contact_id': loser.pk}})
    order = Order.objects.create(customer=Customer.objects.create(company='C'))
    Order.objects.filter(pk=order.pk).update(
        addresses={'ship_to': {'contact_id': loser.pk, 'city': 'Tulsa'}},
        config={'signoff': {'required': True, 'assigned_to': [{'contact_id': loser.pk}], 'approvals': []}})
    _merge(boss, 'contact', winner, loser)
    for row in (message, question, action, order):
        row.refresh_from_db()
    assert message.sender_contact_id == message.receiver_contact_id == winner.pk
    assert question.put_to[0]['id'] == question.asked_by['id'] == winner.pk
    assert [p['id'] for p in action.assigned_to] == [winner.pk]                    # on it once
    assert [s['dt'] for s in action.updated_by if s['id'] == winner.pk] == [1, 2]     # each change is kept
    assert (action.actions['who'], action.comments['process'][0]['user_id'], action.config['inquiry']['contact_id']) == (winner.pk,) * 3
    assert order.addresses['ship_to']['contact_id'] == order.config['signoff']['assigned_to'][0]['contact_id'] == winner.pk
    assert order.addresses['ship_to']['city'] == 'Tulsa'


def test_a_contact_named_inside_a_posted_document_is_refused_and_the_message_says_why(boss):
    winner, loser = _two(Contact)
    invoice = Invoice.objects.create(customer=Customer.objects.create(company='C'))
    Invoice.objects.filter(pk=invoice.pk).update(addresses={'bill_to': {'contact_id': loser.pk}}, dt_journaled=POSTED)
    assert 'not decided yet' in _refused(boss, 'contact', winner, loser).message


def test_a_signed_checklist_keeps_who_signed_it(boss):
    from apps.docs.models import QuestionAnswer
    winner, loser = _two(Contact)
    QuestionAnswer.objects.create(question='s', purpose='signoff', answered_by={'id': loser.pk})
    assert 'signed checklist' in _refused(boss, 'contact', winner, loser).message


def test_a_number_that_is_not_the_id_is_left_and_the_winner_is_not_its_own_parent(boss):
    """A count under a kind's name, another system's account number, an amount, and what an earlier merge kept."""
    from apps.sync.models import Connection
    winner, loser = _two(Customer)
    n = loser.pk
    setting = Setting(purpose='zz:merge', name='z', config={'columns': {'customer': n}, 'width': n, 'org_id': n})
    setting._setting_create_authorized = True
    setting.save()
    carrier = Connection.objects.create(name='Carrier', type='internal')
    Connection.objects.filter(pk=carrier.pk).update(config={'customer_id': str(n)})
    order = Order.objects.create(customer=loser)
    Order.objects.filter(pk=order.pk).update(totals={'total': n, 'customer': n}, config={'z': {'customers': n}})
    OrgBase.objects.filter(pk=winner.pk).update(relations={'parents': [n], 'children': []}, rep_id=n)
    record_dedup.merge_records(boss, 'customer', winner.pk, [n])
    for row in (setting, carrier, order, winner):
        row.refresh_from_db()
    assert setting.config == {'columns': {'customer': n}, 'width': n, 'org_id': winner.pk}
    assert carrier.config['customer_id'] == str(n) and order.config['z'] == {'customers': n}
    assert winner.relations['parents'] == [] and winner.rep_id is None


def test_a_name_the_merge_could_not_move_undoes_it(boss, monkeypatch):
    winner, loser = _two(Customer)
    action = Action.objects.create(action={'en': 'x'}, config={'billable': {'customer_id': loser.pk}})
    monkeypatch.setattr(merge_links, 'follow', lambda *a: {})
    said = _refused(boss, 'customer', winner, loser)
    assert said.code == 'merge_incomplete' and f'action #{action.pk} config.billable.customer_id' in said.message


# ── A3: both records hold what only one may ───────────────────────────

@pytest.mark.parametrize('model_key', ['contact', 'customer'])
def test_two_records_edited_a_moment_ago_merge(boss, model_key):
    name = 'name_last' if model_key == 'contact' else 'company'
    kept, lost = [save_record(boss, {'name_first': 'Pat', name: 'Lee'} if model_key == 'contact' else {name: 'Lee'},
                              model_key=model_key).obj for _ in 'WL']
    for row in (kept, lost):
        save_record(boss, {name: 'Leeds'}, model_key=model_key, record_id=row.pk)
    waiting = Pending.objects.filter(purpose='links-refresh', dt_processed=0, record_id__in=[str(kept.pk), str(lost.pk)])
    assert waiting.count() == 2
    assert _merge(boss, model_key, kept, lost)['merged'] == 1
    assert [p.record_id for p in waiting] == [str(kept.pk)]


def test_two_lessons_on_one_subject_become_one(boss):
    winner, loser = _two(Contact)
    for person, seen, when, details in ((winner, 2, 5, {'a': 1, 'b': 1}), (loser, 3, 9, {'b': 2})):
        Lesson.objects.create(agent='alice', contact_id=person.pk, subject_type='model', subject_key='order',
                              observation_count=seen, dt_last_updated=when, summary=f'at {when}', config={'details': details})
    _merge(boss, 'contact', winner, loser)
    [lesson] = Lesson.objects.filter(subject_key='order')
    assert (lesson.contact_id, lesson.observation_count, lesson.summary) == (winner.pk, 5, 'at 9')
    assert lesson.config['details'] == {'a': 1, 'b': 2}


def test_a_place_in_a_linkage_group_is_kept_once_and_two_groups_are_refused(boss):
    winner, loser = _two(Customer)
    for row, group in ((winner, 1), (loser, 2)):
        LinkageEntry.objects.create(group_id=group, model_name='customer', record_id=row.pk)
    assert _refused(boss, 'customer', winner, loser).code == 'merge_both_have'
    LinkageEntry.objects.update(group_id=1)
    _merge(boss, 'customer', winner, loser)
    assert list(LinkageEntry.objects.values_list('record_id', flat=True)) == [winner.pk]


def test_two_vendors_with_a_catalog_of_one_code_are_refused_in_words(boss):
    winner, loser = _two(Vendor)
    for vendor in (winner, loser):
        Catalog.objects.create(code='2027', name='c', orgbase=vendor, dt_effective_start=1)
    said = _refused(boss, 'vendor', winner, loser)
    assert (said.status, said.code) == (409, 'merge_both_have') and 'catalog' in said.message


def test_a_persons_own_setting_moves_and_two_of_one_name_are_refused(boss):
    winner, loser = _two(Contact)

    def own(person):
        setting = Setting(purpose='zz:mine', name='mine', scope='user', contact_id=person.pk, config={})
        setting._setting_create_authorized = True
        setting.save()
        return setting
    mine, theirs = own(winner), own(loser)
    assert _refused(boss, 'contact', winner, loser).code == 'merge_both_have'
    Setting.objects.filter(pk=mine.pk).update(contact_id=0)
    _merge(boss, 'contact', winner, loser)
    theirs.refresh_from_db()
    assert theirs.contact_id == winner.pk


# ── The registry knows every place ────────────────────────────────────

#: Columns and schema leaves that are ids of records, and never of an organization or a contact.
NEITHER = {
    'group_id': 'a linkage group', 'linkage_id': 'a linkage group', 'linkage': 'a linkage group',
    'stack_id': 'a run of the adjuster', 'refs.variants.parent_id': "an item's", 'specification_id': "an item's",
    'refs.related_ids': 'written by nothing', 'config.wchq_bundle_id': "WC_HQ's own", 'config.background.guesses.id': 'its own number',
    'impact.refs.transactions.id': 'a document, by its model', 'cash_id': 'a payment', 'batch_id': 'a posting',
}


def _probe(annotation, depth=0):
    """A value of a schema with 7 in every place a whole number may stand."""
    from apps.core.services.field_leaves import _unwrap
    t = _unwrap(annotation)
    origin, args = typing.get_origin(t), typing.get_args(t)
    if isinstance(t, type) and issubclass(t, Schema):
        return {f.alias or n: _probe(f.annotation, depth + 1) for n, f in t.model_fields.items()} if depth < 9 else None
    if origin is list:
        return [_probe(args[0], depth + 1)] if args else []
    if origin is dict:
        return {'key': _probe(args[1], depth + 1)} if len(args) == 2 else {}
    return 7 if t is int or int in args else None


def _places():
    """(references, unknown) over every id column and every schema leaf of every model of ours."""
    from apps.core.services.field_leaves import LEAF, _ref_for, canonical_key, schema_for
    known, unknown = set(), set()
    for model in apps.get_models():
        if not model.__module__.startswith('apps.'):
            continue
        fields, label = model._meta.concrete_fields, model._meta.concrete_model._meta.label
        names, key = {f.name for f in fields}, canonical_key(model._meta.model_name)
        row = {f.attname: 7 for f in fields if isinstance(f, (models.IntegerField, models.ForeignKey)) and not f.primary_key}
        for f in fields:
            schema = schema_for(key, f.name) if key and isinstance(f, models.JSONField) and _ref_for(key, f.name) != LEAF else None
            if schema:
                row[f.name] = _probe(schema)
        for ref in references(label, row):
            leaf = ref.path.split('.')[-1]
            if ref.label in (_ORG, _CONTACT):
                known.add((label, ref.path, ref.label))
            elif ref.path in NEITHER or ref.label:
                continue
            elif leaf[:-3] in _SAID_BY and leaf.endswith('_id'):          # only with the field that says what it names
                if '.' not in ref.path and not names & set(_SAID_BY[leaf[:-3]]):
                    unknown.add((label, ref.path))
            elif leaf == 'id' and ref.path.split('.')[-2] in ('source', 'used', 'credits'):
                continue                                                 # its entry says the model
            elif ref.fault != 'is a number under a name bundle_references does not know' or leaf.endswith(('_id', '_by', '_ids')):
                unknown.add((label, ref.path))
    return known, unknown


def test_the_registry_knows_every_id_a_model_or_schema_declares():
    """A new pointer under a name bundle_references cannot place fails here: teach it the name, or, when
    it is no organization and no contact, say so in NEITHER."""
    known, unknown = _places()
    assert not unknown, sorted(unknown)
    print('pointer places', len(known), 'on', len({k[0] for k in known}), 'models')
    assert len(known) > 400


def test_a_pointer_under_an_unknown_name_is_seen(monkeypatch):
    from apps.core.models.action_pydantic import ActionConfig
    from apps.core.services import field_leaves

    class WithNew(ActionConfig):
        championed_by_whom_id: typing.Optional[int] = None
    real = field_leaves.schema_for
    monkeypatch.setattr(field_leaves, 'schema_for', lambda key, name: WithNew if (key, name) == ('action', 'config') else real(key, name))
    assert ('core.Action', 'config.championed_by_whom_id') in _places()[1]


@pytest.mark.parametrize('label, column, value, names', [
    ('products.Catalog', 'applies_to', {'customers': [7]}, _ORG),
    ('transactions.Invoice', 'commission', {'reps': [{'rep_id': 7}]}, _ORG),
    ('transactions.OrderLine', 'commission', {'reps': [{'rep_id': 7}]}, _ORG),
    ('orgs.OrgBase', 'refs', {'links': {'reps': [{'id': 7}]}}, _ORG),
    ('orgs.OrgBase', 'relations', {'rep_ids': [7]}, _ORG),
    ('orgs.OrgBase', 'relations', {'linked_ids': [7]}, _ORG),
    ('products.ItemXRef', 'refs', {'partner': {'org_id': 7}}, _ORG),
    ('transactions.Cash', 'refs', {'customer_id': 7}, _ORG),
    ('core.Action', 'refs', {'alice': {'named': {'id': 7}}}, _CONTACT),
    ('core.Setting', 'config', {'system_admin': {'id': 7}}, _CONTACT),
    ('core.Report', 'metadata', {'used': [{'who': {'id': 7}}]}, _CONTACT),
    ('core.Report', 'metadata', {'used': [{'id': 7, 'model': 'customer'}]}, _ORG),
    ('core.Pending', 'changes', {'acted_by': 7}, _CONTACT),
    ('transactions.Order', 'metadata', {'history': {'created': {'contact_id': 7}}}, _CONTACT)])
def test_a_pointer_no_schema_describes_is_known_by_its_name(label, column, value, names):
    [ref] = references(label, {column: value})
    assert (ref.label, ref.value, ref.sure) == (names, 7, True)


# ── What a merge reads, and how long it may take ──────────────────────

def test_every_place_the_registry_finds_is_in_a_column_the_merge_reads():
    unread = [(label, path) for label, path, names in _places()[0]
              if (model := apps.get_model(label)) and model._meta.model_name not in merge_links.LEFT
              and (model._meta.model_name, path.split('.')[0]) not in merge_links.OUTSIDE
              and isinstance(model._meta.get_field(path.split('.')[0]), models.JSONField)
              and path.split('.')[0] not in merge_links._columns(model, names)]
    assert not unread, unread


def test_the_tables_are_read_once_however_many_go_and_the_last_check_opens_no_json(boss):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    counts = []
    for n in (1, 3):
        winner, losers = Customer.objects.create(company='W'), [Customer.objects.create(company='L') for _ in range(n)]
        with CaptureQueriesContext(connection) as said:
            _merge(boss, 'customer', winner, *losers)
        reads = [q['sql'] for q in said.captured_queries if 'jsonb_path_exists' in q['sql']]
        counts.append(sum('age(xmin)' not in sql and '."id" IN (' not in sql for sql in reads))
    assert counts[0] == counts[1] > 40


def test_a_name_written_while_the_merge_runs_is_caught(boss, monkeypatch):
    """By any road: an update() moves no dt_modified, and the last check sees it by the row's xmin."""
    winner, loser = _two(Customer)
    action, real = Action.objects.create(action={'en': 'x'}), merge_links.settle_refresh

    def late(gone, kept):
        real(gone, kept)
        Action.objects.filter(pk=action.pk).update(config={'billable': {'customer_id': loser.pk}})
    monkeypatch.setattr(merge_links, 'settle_refresh', late)
    said = _refused(boss, 'customer', winner, loser)
    assert said.code == 'merge_incomplete' and f'action #{action.pk}' in said.message


def _manage(actor, action, **params):
    from rest_framework.test import APIClient
    from tests.utils import sign_in
    return sign_in(APIClient(), actor.user).post('/wcapi/_manage/', {'action': action, 'params': params}, format='json')


def test_a_merge_too_long_for_a_request_is_queued_and_its_answer_read_later(admin, monkeypatch):
    from types import SimpleNamespace
    from apps.core import tasks
    winner, loser = _two(Customer)
    results = {}

    def queue(args, retry):
        results['t1'] = SimpleNamespace(state='PENDING', result=None)
        results['run'] = lambda: tasks.merge_records_task(*args)
        return SimpleNamespace(id='t1')
    monkeypatch.setattr(record_dedup, 'MERGE_NOW_ROWS', -1)
    monkeypatch.setattr(tasks.merge_records_task, 'apply_async', queue)
    monkeypatch.setattr('celery.result.AsyncResult', results.get)
    asked = dict(model='customer', winner_id=winner.pk, loser_ids=[loser.pk])
    assert _manage(admin, 'merge_records', **asked).json()['data'] == {'queued': True, 'task_id': 't1'}
    assert Customer.objects.filter(pk=loser.pk).exists()
    assert _manage(admin, 'merge_result', task_id='t1').json()['data'] == {'state': 'waiting'}

    OrgBase.objects.filter(pk=loser.pk).update(security_level=4)
    results['t1'] = SimpleNamespace(state='SUCCESS', result=results['run']())
    refused = _manage(admin, 'merge_result', task_id='t1')
    assert refused.status_code == 409 and refused.json()['error']['code'] == 'merge_access_differs'

    OrgBase.objects.filter(pk=loser.pk).update(security_level=winner.security_level)
    results['t1'] = SimpleNamespace(state='SUCCESS', result=results['run']())
    done = _manage(admin, 'merge_result', task_id='t1').json()['data']
    assert (done['state'], done['merged']) == ('done', 1) and not Customer.objects.filter(pk=loser.pk).exists()


def test_a_queued_merge_asks_again_who_may(admin):
    from apps.core.tasks import merge_records_task
    winner, loser = _two(Customer)
    Contact.objects.filter(pk=admin.user.pk).update(role='sales')
    said = merge_records_task(admin.user.pk, 'customer', winner.pk, [loser.pk], 'fill_empty')
    assert said['refused']['code'] == 'role_required' and Customer.objects.filter(pk=loser.pk).exists()


def test_a_queue_that_is_down_says_so_and_nothing_merges(admin, monkeypatch):
    from apps.core import tasks

    def down(*a, **k):
        raise ConnectionError('refused')
    winner, loser = _two(Customer)
    monkeypatch.setattr(record_dedup, 'MERGE_NOW_ROWS', -1)
    monkeypatch.setattr(tasks.merge_records_task, 'apply_async', down)
    answer = _manage(admin, 'merge_records', model='customer', winner_id=winner.pk, loser_ids=[loser.pk])
    assert answer.status_code == 503 and answer.json()['error']['code'] == 'merge_not_queued'
