"""Import on one route (plan §17.12–13; Bill, 2026-09-26).

Every row carries a uuid: known → update, unknown → a new record that keeps it. Alice's pre-import
changes nothing and shows look-alikes with their id, ida and uuid. Alice and Athena approve the
exact content. A superuser imports, all or nothing.
"""
import uuid

import pytest
from django.test import override_settings

from apps.core.models import Contact
from apps.products.models import Item
from apps.sync.models import Bundle, Connection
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


def _bundle(records):
    conn = Connection.objects.create(name='Outside cleanup', type='manual')
    return Bundle.objects.create(connection=conn, direction='push', model_name='item',
                                 payload={'records': records})


def _cmd(client, bundle, verb):
    r = client.post(f'/wcapi/bundle/{bundle.pk}/{verb}/', {}, content_type='application/json')
    body = r.json()
    return r.status_code, (body.get('data') or {}).get('result', body.get('data')), body


def _approve_both(client, django_user_model, bundle):
    for email in (ALICE, ATHENA):
        sign_out(client)
        _client(client, django_user_model, email, role='agent')
        status, _, body = _cmd(client, bundle, 'approve')
        assert status == 200, body


def test_the_door_matches_by_uuid_and_a_new_record_keeps_its_uuid():
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    known = Item.objects.create(name='Known', sku='K-1')
    save_record(Actor.system(), {'model_name': 'item', 'uuid': str(known.uuid), 'name': 'Known (renamed)'})
    known.refresh_from_db()
    assert known.name == 'Known (renamed)'
    fresh = uuid.uuid4()
    result = save_record(Actor.system(), {'model_name': 'item', 'uuid': str(fresh), 'name': 'Fresh'})
    item = Item.objects.get(pk=result.obj_id)
    assert item.uuid == fresh and item.ida, 'a new record keeps its uuid; id and ida are assigned'


def test_a_bad_uuid_is_refused():
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    with pytest.raises(Refused, match='is not a uuid'):
        save_record(Actor.system(), {'model_name': 'item', 'uuid': 'not-a-uuid', 'name': 'x'})


def test_the_pre_import_changes_nothing_and_shows_look_alikes(client, django_user_model):
    known = Item.objects.create(name='Widget', sku='W-100')
    b = _bundle([{'model_name': 'item', 'uuid': str(known.uuid), 'name': 'Widget v2'},
                 {'model_name': 'item', 'uuid': str(uuid.uuid4()), 'name': 'Widget', 'sku': 'W-101'}])
    _client(client, django_user_model, 'boss@wc.test', is_superuser=True, role='admin')
    count = Item.objects.count()
    status, result, body = _cmd(client, b, 'preview')
    assert status == 200, body
    assert Item.objects.count() == count and Item.objects.get(pk=known.pk).name == 'Widget', 'rolled back'
    assert result['summary']['update'] == 1 and result['summary']['new'] == 1
    look = result['rows'][1]['look_alikes'][0]
    assert (look['id'], look['uuid'], look['matched_on']) == (known.pk, str(known.uuid), 'name')


def test_alice_holds_look_alikes_and_athena_refuses_authority_fields(client, django_user_model):
    Item.objects.create(name='Gear', sku='G-1')
    b = _bundle([{'model_name': 'item', 'uuid': str(uuid.uuid4()), 'name': 'Gear', 'sku': 'G-2'}])
    _client(client, django_user_model, 'boss2@wc.test', is_superuser=True, role='admin')
    _cmd(client, b, 'preview')
    sign_out(client); _client(client, django_user_model, ALICE, role='agent')
    status, _, body = _cmd(client, b, 'approve')
    assert status == 409 and body['error']['code'] == 'look_alikes'

    b2 = _bundle([{'model_name': 'contact', 'uuid': str(uuid.uuid4()), 'email': 'new@x.test', 'role': 'admin'}])
    sign_out(client); _client(client, django_user_model, 'boss3@wc.test', is_superuser=True, role='admin')
    # Refused when the bundle is read, so by the preview, by Athena and by the import alike (B1).
    status, _, body = _cmd(client, b2, 'preview')
    assert status == 409 and body['error']['code'] == 'authority_fields'
    sign_out(client); _client(client, django_user_model, ATHENA, role='agent')
    status, _, body = _cmd(client, b2, 'approve')
    assert status == 409 and body['error']['code'] == 'authority_fields'


def test_import_needs_both_approvals_of_this_content_and_a_superuser(client, django_user_model):
    known = Item.objects.create(name='Bolt', sku='B-1')
    fresh = uuid.uuid4()
    b = _bundle([{'model_name': 'item', 'uuid': str(known.uuid), 'name': 'Bolt M8'},
                 {'model_name': 'item', 'uuid': str(fresh), 'name': 'Nut M8', 'sku': 'N-8'}])
    boss = 'boss4@wc.test'
    _client(client, django_user_model, boss, is_superuser=True, role='admin')
    status, _, body = _cmd(client, b, 'import')
    assert status == 409 and body['error']['code'] == 'approval_required'
    _cmd(client, b, 'preview')
    _approve_both(client, django_user_model, b)

    sign_out(client); _client(client, django_user_model, 'clerk@wc.test', role='admin')   # admin, not superuser
    status, _, body = _cmd(client, b, 'import')
    assert status == 403 and body['error']['code'] == 'superuser_required'

    sign_out(client); sign_in(client, django_user_model.objects.get(email=boss))
    status, result, body = _cmd(client, b, 'import')
    assert status == 200 and (result['created'], result['updated']) == (1, 1), body
    assert Item.objects.get(pk=known.pk).name == 'Bolt M8'
    assert Item.objects.get(uuid=fresh).sku == 'N-8'


def test_a_record_changed_since_export_is_never_overwritten(client, django_user_model):
    """Readme 103 (Bill, 11-02): the base is the record as it stands. A row exported at version v
    whose record has moved on is named by the pre-import and refused — before approval and again
    at import — so a person settles it; the change made here is never written over."""
    known = Item.objects.create(name='Gear', sku='G-1')
    exported_at = known.version
    b = _bundle([{'model_name': 'item', 'uuid': str(known.uuid), 'version': exported_at,
                  'name': 'Gear (from the other copy)'}])
    boss = 'boss9@wc.test'
    _client(client, django_user_model, boss, is_superuser=True, role='admin')

    _cmd(client, b, 'preview')                               # unchanged: nothing to flag
    _approve_both(client, django_user_model, b)
    known.name = 'Gear (changed here)'
    known.save()                                             # the record moves after approval
    sign_out(client); sign_in(client, django_user_model.objects.get(email=boss))
    status, _, body = _cmd(client, b, 'import')
    assert status == 409 and body['error']['code'] == 'changed_since_export', body

    status, result, body = _cmd(client, b, 'preview')
    assert status == 200 and result['summary']['changed_since_export'] == 1, body
    known.refresh_from_db()
    assert result['rows'][0]['changed_since_export'] == {'exported': exported_at, 'current': known.version}
    sign_out(client); sign_in(client, django_user_model.objects.get(email=ALICE))
    status, _, body = _cmd(client, b, 'approve')
    assert status == 409 and body['error']['code'] == 'changed_since_export'
    assert Item.objects.get(pk=known.pk).name == 'Gear (changed here)'


def test_a_changed_bundle_voids_its_approvals(client, django_user_model):
    b = _bundle([{'model_name': 'item', 'uuid': str(uuid.uuid4()), 'name': 'Washer'}])
    boss = 'boss5@wc.test'
    _client(client, django_user_model, boss, is_superuser=True, role='admin')
    _cmd(client, b, 'preview')
    _approve_both(client, django_user_model, b)
    Bundle.objects.filter(pk=b.pk).update(payload={'records': [
        {'model_name': 'item', 'uuid': str(uuid.uuid4()), 'name': 'Something else'}]})
    sign_out(client); sign_in(client, django_user_model.objects.get(email=boss))
    status, _, body = _cmd(client, b, 'import')
    assert status == 409 and body['error']['code'] == 'approval_required'


def test_one_refused_row_imports_nothing(client, django_user_model, monkeypatch):
    from apps.core.services.door import Refused
    from apps.sync.services import bundle_import
    a, z = uuid.uuid4(), uuid.uuid4()
    b = _bundle([{'model_name': 'item', 'uuid': str(a), 'name': 'First'},
                 {'model_name': 'item', 'uuid': str(z), 'name': 'Second'}])
    boss = 'boss6@wc.test'
    _client(client, django_user_model, boss, is_superuser=True, role='admin')
    _cmd(client, b, 'preview')
    _approve_both(client, django_user_model, b)
    real = bundle_import._row_for_door

    def refuse_second(row):
        if row['uuid'] == str(z):
            raise Refused(400, 'test_refusal', 'refused for the test', {})
        return real(row)
    monkeypatch.setattr(bundle_import, '_row_for_door', refuse_second)
    sign_out(client); sign_in(client, django_user_model.objects.get(email=boss))
    status, _, body = _cmd(client, b, 'import')
    assert status == 400 and 'Row 1' in body['message'] and 'Nothing was imported' in body['message']
    assert not Item.objects.filter(uuid__in=[a, z]).exists()


def test_lines_match_by_uuid_so_a_second_import_adds_nothing():
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.orgs.models import OrgBase
    from apps.transactions.models import Order, OrderLine
    buyer = OrgBase.objects.create(company='Line Buyer', org_type='customer', is_active=True)
    order_uuid, line_uuid = uuid.uuid4(), uuid.uuid4()
    row = {'model_name': 'order', 'uuid': str(order_uuid), 'customer_id': buyer.pk,
           'lines': [{'uuid': str(line_uuid), 'quantity': {'active': 2}, 'price': {'unit': 5.0}}]}
    save_record(Actor.system(), dict(row))
    save_record(Actor.system(), dict(row, lines=[dict(row['lines'][0], quantity={'active': 3})]))
    order = Order.objects.get(uuid=order_uuid)
    lines = OrderLine.objects.filter(order=order)
    assert lines.count() == 1 and lines.get().uuid == line_uuid
    assert lines.get().quantity.get('active') == 3


def test_a_hand_written_approval_does_not_count(client, django_user_model):
    """Fable: bundle.config is editable, so an approval must be one the route signed."""
    from apps.sync.services.bundle_import import _records, content_hash
    b = _bundle([{'model_name': 'item', 'uuid': str(uuid.uuid4()), 'name': 'Forged'}])
    h = content_hash(b, _records(b), [])
    forged = {'content_hash': h, 'approvals': {n: {'content_hash': h} for n in ('alice', 'athena')}}
    Bundle.objects.filter(pk=b.pk).update(config={'import_run': forged})
    _client(client, django_user_model, 'boss7@wc.test', is_superuser=True, role='admin')
    status, _, body = _cmd(client, b, 'import')
    assert status == 409 and body['error']['code'] == 'approval_required'


def test_a_person_with_alices_email_is_not_alice(client, django_user_model):
    b = _bundle([{'model_name': 'item', 'uuid': str(uuid.uuid4()), 'name': 'Imposter'}])
    _client(client, django_user_model, 'boss8@wc.test', is_superuser=True, role='admin')
    _cmd(client, b, 'preview')
    sign_out(client); _client(client, django_user_model, ALICE, role='admin')
    status, _, body = _cmd(client, b, 'approve')
    assert status in (403, 404) and body['error']['code'] in ('approver_required', 'not_found')


def test_a_malformed_uuid_is_refused_by_the_preview(client, django_user_model):
    b = _bundle([{'model_name': 'item', 'uuid': 'nope', 'name': 'Bad'}])
    _client(client, django_user_model, 'boss9@wc.test', is_superuser=True, role='admin')
    status, _, body = _cmd(client, b, 'preview')
    assert status == 400 and body['error']['code'] == 'bad_uuid'


def test_the_nightly_digest_writes_each_import_outside_the_database(client, django_user_model, tmp_path, monkeypatch):
    import json as _json
    from apps.sync.services.bundle_import import write_digest
    from django.conf import settings as dj
    monkeypatch.setattr(dj, 'WORK_DIR', str(tmp_path))
    b = _bundle([{'model_name': 'item', 'uuid': str(uuid.uuid4()), 'name': 'Digest'}])
    boss = 'boss10@wc.test'
    _client(client, django_user_model, boss, is_superuser=True, role='admin')
    _cmd(client, b, 'preview')
    _approve_both(client, django_user_model, b)
    sign_out(client); sign_in(client, django_user_model.objects.get(email=boss))
    assert _cmd(client, b, 'import')[0] == 200
    b.refresh_from_db()
    day = b.config['import_run']['imported']['dt'][:10]
    result = write_digest(day)
    assert result['imports'] == 1
    line = _json.loads((tmp_path / 'imports' / 'digest' / f'{day}.jsonl').read_text().splitlines()[0])
    assert line['bundle'] == b.pk and set(line['approvals']) == {'alice', 'athena'}


# ── pointers between rows, by uuid (Bill, 2026-12-13) ─────────────────

def _door_row(row):
    from apps.sync.services.bundle_import import _row_for_door
    return _row_for_door(row)


def test_a_row_points_at_an_earlier_row_of_the_same_bundle(client, django_user_model):
    """Converted data arrives related: a customer, its project, the project's action and a
    sub-project, none of which has an id until it is saved."""
    from apps.core.models import Action
    from apps.transactions.models.project import Project
    from apps.orgs.models import OrgBase
    cust, proj, sub, act = (str(uuid.uuid4()) for _ in range(4))
    b = _bundle([
        {'model_name': 'customer', 'uuid': cust, 'company': 'Pointed At Co'},
        {'model_name': 'project', 'uuid': proj, 'name': 'Converted project', '_points_to': {'customer': cust}},
        {'model_name': 'project', 'uuid': sub, 'name': 'Week 1', '_points_to': {'parent': proj}},
        {'model_name': 'action', 'uuid': act, 'action': 'Detail weekly tasks', '_points_to': {'project': sub}},
    ])
    _client(client, django_user_model, 'boss21@wc.test', is_superuser=True, role='admin')
    status, result, body = _cmd(client, b, 'preview')
    assert status == 200 and result['summary']['refused'] == 0, body
    assert not Project.objects.filter(uuid__in=[proj, sub]).exists(), 'the pre-import keeps nothing'
    _approve_both(client, django_user_model, b)
    sign_out(client)
    _client(client, django_user_model, 'boss22@wc.test', is_superuser=True, role='admin')
    status, result, body = _cmd(client, b, 'import')
    assert status == 200 and result['created'] == 4, body
    customer = OrgBase.objects.get(uuid=cust)
    project, week = Project.objects.get(uuid=proj), Project.objects.get(uuid=sub)
    assert [l['id'] for l in project.refs['links']['customer']] == [customer.pk]
    assert week.parent_id == project.pk
    assert Action.objects.get(uuid=act).project_id == week.pk
    customer.refresh_from_db()
    assert project.pk in [l['id'] for l in customer.refs['links']['project']], 'the link is two-sided'


def test_a_pointer_names_a_record_already_here():
    from apps.orgs.models import OrgBase
    buyer = OrgBase.objects.create(company='Already Here', org_type='customer', is_active=True)
    row = _door_row({'model_name': 'order', 'uuid': str(uuid.uuid4()), '_points_to': {'customer': str(buyer.uuid)}})
    assert row['customer_id'] == buyer.pk and '_points_to' not in row


def test_a_row_before_what_it_points_to_is_refused(client, django_user_model):
    cust, proj = str(uuid.uuid4()), str(uuid.uuid4())
    b = _bundle([
        {'model_name': 'project', 'uuid': proj, 'name': 'Too early', '_points_to': {'customer': cust}},
        {'model_name': 'customer', 'uuid': cust, 'company': 'Comes Second'},
    ])
    _client(client, django_user_model, 'boss23@wc.test', is_superuser=True, role='admin')
    status, result, body = _cmd(client, b, 'preview')
    assert status == 200 and result['summary']['refused'] == 1, body
    refused = result['rows'][0]
    assert refused['code'] == 'pointer_not_found' and 'bundle order' in refused['reason']


def test_a_pointer_that_names_nothing_is_refused():
    target = str(uuid.uuid4())
    from apps.core.services.door import Refused
    with pytest.raises(Refused, match='has no pointer field'):
        _door_row({'model_name': 'project', 'uuid': str(uuid.uuid4()), '_points_to': {'nonsense': target}})


def test_pointers_are_checked_when_the_bundle_is_read(client, django_user_model):
    b = _bundle([{'model_name': 'project', 'uuid': str(uuid.uuid4()), 'name': 'x', '_points_to': {'customer': 'nope'}}])
    _client(client, django_user_model, 'boss24@wc.test', is_superuser=True, role='admin')
    status, _, body = _cmd(client, b, 'preview')
    assert status == 400 and 'is not a uuid' in body['message']


def test_the_pre_import_of_an_order_leaves_no_work_behind(client, django_user_model):
    """An order that previews cleanly marks its links and totals for later; that work is done
    inside the rollback, not after it (it answered 500: Order matching query does not exist)."""
    from apps.transactions.models import Order
    cust, order, item = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    b = _bundle([
        {'model_name': 'item', 'uuid': item, 'name': 'Contract task', 'sku': 'SVC-T'},
        {'model_name': 'customer', 'uuid': cust, 'company': 'Contract Client'},
        {'model_name': 'order', 'uuid': order, '_points_to': {'customer': cust},
         'lines': [{'uuid': str(uuid.uuid4()), 'quantity': {'active': 1}, 'price': {'unit': 500.0},
                    '_points_to': {'item': item}}]},
    ])
    _client(client, django_user_model, 'boss25@wc.test', is_superuser=True, role='admin')
    status, result, body = _cmd(client, b, 'preview')
    assert status == 200 and result['summary'] == dict(result['summary'], new=3, refused=0), body
    assert not Order.objects.filter(uuid=order).exists()


def test_the_pre_import_tells_no_one(client, django_user_model):
    """A previewed order is rolled back; its "order created" mail must not wait for the commit."""
    from django.db import connection
    cust = str(uuid.uuid4())
    b = _bundle([
        {'model_name': 'customer', 'uuid': cust, 'company': 'Never Told'},
        {'model_name': 'order', 'uuid': str(uuid.uuid4()), '_points_to': {'customer': cust},
         'lines': [{'uuid': str(uuid.uuid4()), 'quantity': {'active': 1}, 'price': {'unit': 5.0}}]},
    ])
    _client(client, django_user_model, 'boss26@wc.test', is_superuser=True, role='admin')
    before = len(connection.run_on_commit)
    status, result, body = _cmd(client, b, 'preview')
    assert status == 200 and result['summary']['refused'] == 0, body
    assert len(connection.run_on_commit) == before


def test_a_document_mail_goes_to_its_contact_not_to_the_person_numbered_like_its_customer():
    from apps.orgs.models import OrgBase
    from apps.transactions.models import Order
    from apps.transactions.services.notify_email import TransactionEmailService as mailer
    buyer = OrgBase.objects.create(company='Buyer Org', org_type='customer', is_active=True)
    person = Contact.objects.create(email='buyer.person@wc.test')
    order = Order.objects.create(customer=buyer, contact_id=person.pk, purpose='Fish passage design')
    assert mailer.get_recipient_emails(order.contact_id) == ['buyer.person@wc.test']
    assert mailer.get_recipient_emails(0) == [] and mailer.get_recipient_emails(None) == []
    assert mailer.subject('Order Created', order) == f'Order Created - {order.ida} Fish passage design'
    order.purpose = ''
    assert mailer.subject('Order Created', order) == f'Order Created - {order.ida}'


def test_a_line_points_at_its_item_by_uuid():
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.orgs.models import OrgBase
    from apps.transactions.models import Order, OrderLine
    buyer = OrgBase.objects.create(company='Item Buyer', org_type='customer', is_active=True)
    item = Item.objects.create(name='Design hours', sku='SVC-D')
    order = uuid.uuid4()
    row = _door_row({'model_name': 'order', 'uuid': str(order), '_points_to': {'customer': str(buyer.uuid)},
                     'lines': [{'uuid': str(uuid.uuid4()), 'quantity': {'active': 1}, 'price': {'unit': 9.0},
                                '_points_to': {'item': str(item.uuid)}}]})
    assert '_points_to' not in row['lines'][0]
    save_record(Actor.system(), row)
    assert OrderLine.objects.get(order=Order.objects.get(uuid=order)).item_fk_id == item.pk


def test_an_imported_order_has_its_totals(client, django_user_model):
    """A contract comes in with fixed prices on lines that point at their items; the order's
    total is on it when the import answers, not left at zero for a later recalculation."""
    from apps.orgs.models import OrgBase
    from apps.transactions.models import Order
    buyer = OrgBase.objects.create(company='Contract Buyer', org_type='customer', is_active=True)
    item, order, project = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    b = _bundle([
        {'model_name': 'item', 'uuid': str(item), 'name': 'Contract task', 'sku': 'SVC-C'},
        {'model_name': 'project', 'uuid': str(project), 'name': 'Contract work'},
        {'model_name': 'order', 'uuid': str(order), '_points_to': {'customer': str(buyer.uuid)},
         'lines': [{'uuid': str(uuid.uuid4()), 'line_number': 1, 'quantity': {'active': 1},
                    'price': {'unit': 1500.0, 'is_fixed': True}, '_points_to': {'item': str(item)}},
                   {'uuid': str(uuid.uuid4()), 'line_number': 2, 'quantity': {'active': 2},
                    'price': {'unit': 250.0, 'is_fixed': True}, '_points_to': {'item': str(item)}}]},
        {'model_name': 'project', 'uuid': str(project), '_points_to': {'order': str(order)}}])
    boss = 'boss-totals@wc.test'
    _client(client, django_user_model, boss, is_superuser=True, role='admin')
    _cmd(client, b, 'preview')
    _approve_both(client, django_user_model, b)
    sign_out(client); sign_in(client, django_user_model.objects.get(email=boss))
    status, _, body = _cmd(client, b, 'import')
    assert status == 200, body
    assert Order.objects.get(uuid=order).totals['total'] == 2000.0
