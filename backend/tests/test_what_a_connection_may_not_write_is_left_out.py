"""What a Connection's role or scope does not allow is left out and told (Bill, 2026-12-26, Q680: "send what is
allow. Alert or log what is not send so users can adjust veiw/edit as needed").

The rest of the bundle is imported. What no file brings at all still refuses the whole bundle. The preview shows
the same split the import makes, the approvals are of it, and the admins get one Action that says what was left out.
"""
import uuid

import pytest

from apps.core.models import Action, Contact, Setting
from apps.orgs.models import Customer
from apps.products.models import Item
from apps.sync.models import Bundle
from apps.sync.services import bundle_import, bundle_left_out
from tests.test_bundle_rows_are_held import (_approve_both, _boss, _cmd, _customer_row, _grant, _item, _received,  # noqa: F401
                                             _split, agents, two_customers)
from tests.utils import sign_in, sign_out

pytestmark = pytest.mark.django_db


def _told():
    return Action.objects.filter(refs__has_key='bundle_left_out')


def _boss_again(client, boss):
    sign_out(client)
    sign_in(client, boss)


def _approved(client, django_user_model, bundle):
    """Previewed by a superuser and approved by both; the superuser is signed in again."""
    _boss(client, django_user_model)
    status, shown, body = _cmd(client, bundle, 'preview')
    assert status == 200, body
    boss = Contact.objects.get(is_superuser=True)
    _approve_both(client, django_user_model, bundle)
    _boss_again(client, boss)
    return shown, boss


def test_the_neighbours_import_and_the_admins_are_told(client, django_user_model, two_customers):
    mine, other = two_customers
    b = _received([_customer_row(other), _customer_row(mine, attention='zz a private value')], mine)
    shown, boss = _approved(client, django_user_model, b)
    assert [r['action'] for r in shown['rows']] == ['left_out', 'update']
    assert (shown['summary']['left_out_rows'], shown['summary']['left_out_fields'], shown['summary']['update']) == (1, 1, 1)

    status, result, body = _cmd(client, b, 'import')

    assert status == 200, body
    assert (result['updated'], result['left_out_rows'], result['left_out_fields']) == (1, 1, 1)
    mine.refresh_from_db(), other.refresh_from_db()
    assert (mine.company, mine.attention or '', other.company) == ('zz Theirs Ltd', '', 'zz Another')

    action = _told().get()
    assert result['left_out_action_id'] == action.pk
    assert [a['id'] for a in action.assigned_to] == [boss.pk], 'the admins who are people, never Alice or Athena'
    text = action.description['en']
    conn = b.connection
    for said in (f'Bundle {b.pk}', f'Connection {conn.pk} (Partner, role sales)',
                 f'Row 0 (customer {other.uuid}): the row is left out', f'Row 1 (customer {mine.uuid}): attention left out',
                 'config.access.roles.sales', *shown['left_out']):
        assert said in text, text
    assert 'zz a private value' not in text
    b.refresh_from_db()
    said = [c['mgs'] for c in b.comments['process']]
    assert any(f'Action {action.pk}' in m and all(line in m for line in shown['left_out']) for m in said), said
    assert any('1 row(s) and 1 field(s) left out' in m for m in said), said


def test_nothing_left_out_raises_no_action(client, django_user_model, two_customers):
    mine, _ = two_customers
    b = _received([_customer_row(mine)], mine)
    shown, _boss_ = _approved(client, django_user_model, b)
    assert shown['left_out'] == []
    status, result, body = _cmd(client, b, 'import')
    assert status == 200 and result['left_out_action_id'] is None, body
    assert not _told().exists()


def test_a_safety_refusal_still_refuses_everything(client, django_user_model, two_customers):
    """A login flag, a record's number and a model off the list, each beside a good row and one out of scope."""
    mine, other = two_customers
    _boss(client, django_user_model)
    for bad, code in (({'model_name': 'contact', 'uuid': str(uuid.uuid4()), 'is_staff': True}, 'authority_fields'),
                      (_customer_row(mine, rep_id=1), 'rows_refused'),
                      (_customer_row(mine, _unlock=['ida']), 'signal_refused'),
                      ({'model_name': 'setting', 'uuid': str(uuid.uuid4()), 'name': 'zz'}, 'model_not_importable')):
        b = _received([_customer_row(mine), _customer_row(other), bad], mine, name=f'Partner {code}')
        for verb in ('preview', 'import'):
            status, _, body = _cmd(client, b, verb)
            assert status == 409 and body['error']['code'] == code, body
    mine.refresh_from_db()
    assert mine.company == 'zz Theirs' and not _told().exists()


def _edit_more(bundle, mine):
    _grant('customer', 'sales', {'view': ['id', 'uuid', 'company', 'attention'], 'edit': ['company', 'attention'],
                                 'scope': {'id__in': '$user.org_ids.customer'}})


def _edit_nothing(bundle, mine):
    _grant('customer', 'sales', {'view': ['id', 'uuid', 'company'], 'edit': [], 'scope': {'id__in': '$user.org_ids.customer'}})


@pytest.mark.parametrize('change', [_edit_more, _edit_nothing])
def test_a_role_changed_since_the_preview_is_previewed_again(client, django_user_model, two_customers, change):
    mine, _ = two_customers
    b = _received([_customer_row(mine, attention='zz')], mine)
    _shown, _b = _approved(client, django_user_model, b)

    change(b, mine)
    status, _, body = _cmd(client, b, 'import')

    assert status == 409 and body['error']['code'] == 'changed_since_preview', body
    mine.refresh_from_db()
    assert mine.company == 'zz Theirs' and not mine.attention


def test_the_list_of_what_is_left_out_is_not_edited_by_hand(client, django_user_model, two_customers):
    mine, other = two_customers
    b = _received([_customer_row(mine), _customer_row(other)], mine)
    _approved(client, django_user_model, b)
    b.refresh_from_db()
    run = {**b.config['import_run'], 'left_out': []}
    Bundle.objects.filter(pk=b.pk).update(config={**b.config, 'import_run': run})
    status, _, body = _cmd(client, b, 'import')
    assert status == 409 and body['error']['code'] == 'approval_required', body


def test_a_new_record_that_would_land_outside_the_scope_is_left_out_with_what_points_to_it(client, django_user_model, two_customers):
    """Only the save itself can tell where a new record lands. The second row names the first, so it goes too."""
    mine, _ = two_customers
    b = _received([], mine)
    _grant('customer', 'sales', {'view': ['id', 'uuid', 'company'], 'edit': ['company'], 'create': True,
                                 'scope': {'id__in': '$user.org_ids.customer'}})
    _grant('project', 'sales', {'view': ['id', 'name', 'refs.links'], 'edit': ['name', 'refs.links'],
                                'create': True, 'scope': {}})
    new = {'model_name': 'customer', 'uuid': str(uuid.uuid4()), 'company': 'zz Newcomer'}
    after = {'model_name': 'project', 'uuid': str(uuid.uuid4()), 'name': 'zz Theirs', '_points_to': {'customer': new['uuid']}}
    Bundle.objects.filter(pk=b.pk).update(payload={'records': [new, after, _customer_row(mine)]})
    b.refresh_from_db()

    shown, _b = _approved(client, django_user_model, b)

    assert [r['action'] for r in shown['rows']] == ['left_out', 'left_out', 'update'], shown
    assert 'names row 0, which is left out' in shown['rows'][1]['reason']
    status, result, body = _cmd(client, b, 'import')
    assert status == 200 and (result['created'], result['updated'], result['left_out_rows']) == (0, 1, 2), body
    assert not Customer.objects.filter(company='zz Newcomer').exists()


def test_a_row_that_cannot_be_saved_without_a_field_left_out_is_left_out(client, django_user_model, two_customers):
    mine, _ = two_customers
    b = _received([], mine)
    _grant('customer', 'sales', {'view': ['id', 'uuid', 'company', 'attention'], 'edit': ['attention'], 'create': True, 'scope': {}})
    new = {'model_name': 'customer', 'uuid': str(uuid.uuid4()), 'company': 'zz Newcomer', 'attention': 'zz'}
    Bundle.objects.filter(pk=b.pk).update(payload={'records': [new, {**_customer_row(mine), 'attention': 'zz Ann'}]})
    b.refresh_from_db()
    writes, left = _split(b)
    assert writes[0] is None and writes[1]['attention'] == 'zz Ann' and 'company' not in writes[1]
    assert any(e['whole'] and 'cannot be saved without company' in e['why'] for e in left), left


def test_a_bundle_with_every_row_left_out_is_not_approved(client, django_user_model, two_customers):
    mine, other = two_customers
    b = _received([_customer_row(other)], mine)
    _boss(client, django_user_model)
    status, shown, body = _cmd(client, b, 'preview')
    assert status == 200 and shown['summary']['left_out_rows'] == 1, body
    sign_out(client)
    sign_in(client, django_user_model.objects.create_user(email=bundle_import.settings.ALICE_WC_EMAIL, password='x',
                                                          username='', role='agent', config={'agent': {'key': 'alice'}}))
    status, _, body = _cmd(client, b, 'approve')
    assert status == 409 and body['error']['code'] == 'nothing_to_import', body


def test_a_fault_in_a_row_is_no_matter_of_authority_and_still_stops_the_bundle(client, django_user_model, two_customers):
    mine, _ = two_customers
    b = _received([_customer_row(mine, attention='zz', zz_no_such_field=1)], mine)
    _boss(client, django_user_model)
    status, shown, body = _cmd(client, b, 'preview')
    stopped = status == 409 or shown['rows'][0]['action'] == 'refused'
    assert stopped, body


def test_a_removed_line_the_role_may_not_remove_is_not_turned_into_a_change():
    from types import SimpleNamespace
    lines = [{'uuid': str(uuid.uuid4()), '_delete': True, 'quantity': {'active': 3}}]

    def denies(actor, model_key, payload, prefix=''):
        return ['lines._delete'] if '_delete' in payload else []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr('apps.transactions.views.wcapi._not_enumerated', denies)
        patch.setattr('apps.core.services.save_line_processing.drop_unseen_cost', lambda *a: '')
        out, edit, view = bundle_left_out._lines_allowed(SimpleNamespace(role='customer'), 'order', lines)
    assert out == [bundle_left_out.LEFT_OUT_LINE] and edit == ['lines[0]._delete'] and view == []


def test_a_cost_the_role_is_not_shown_is_named_by_the_view_list(client, django_user_model, two_customers):
    from tests.test_a_received_row_is_saved_as_its_connection import _order
    mine, _ = two_customers
    b = _received([], mine)
    fields = ['id', 'uuid', 'customer_id', 'lines.item.item_id', 'lines.quantity.active', 'lines.cost.unit']
    _grant('order', 'sales', {'view': fields, 'edit': fields[2:], 'create': True, 'scope': {}})
    _grant('item', 'sales', {'view': ['id', 'uuid', 'name'], 'edit': ['name'], 'scope': {}})
    item = Item.objects.create(name='zz Widget', sku='ZZ-W1', security_level=1, price={'base': 10.0, 'retail': 10.0})
    row = {**_order(mine, item, cost={'unit': 1.5}), '_points_to': {'customer': str(mine.uuid)}}
    Bundle.objects.filter(pk=b.pk).update(payload={'records': [row]})
    b.refresh_from_db()
    writes, [left] = _split(b)
    assert (left['list'], left['fields']) == ('view', ['lines[0].cost.unit'])
    assert 'cost' not in writes[0]['lines'][0]


def test_the_paths_taken_out_of_a_row():
    sent = {'a': {'b': 1, 'c': 2}, 'd': [{'e': 1, 'f': 2}], 'g': {'h': 3}}
    kept = bundle_left_out._without(sent, ['a.b', 'd.e', 'g.h'])
    assert kept == {'a': {'c': 2}, 'd': [{'f': 2}]}
    assert bundle_left_out._lost(sent, kept) == ['a.b', 'd.e', 'g.h']
    assert sent == {'a': {'b': 1, 'c': 2}, 'd': [{'e': 1, 'f': 2}], 'g': {'h': 3}}, 'the row as read is not touched'


@pytest.fixture
def shipped_customer():
    """A Connection acting as the customer role an installation ships with, and an item it may name."""
    import json
    import pathlib
    from apps.core.services import access
    from apps.sync.models import Connection
    shipped = json.loads((pathlib.Path(__file__).resolve().parent.parent / 'settings-bundle.json').read_text())['settings']
    for model in ('order', 'item'):
        [theirs] = [s for s in shipped if s.get('purpose') == 'wc:model' and s.get('parent_model') == model]
        setting = Setting.objects.get(purpose='wc:model', parent_model=model)
        setting.config = {**(setting.config or {}), 'access': theirs['config']['access']}
        setting._setting_create_authorized = True
        setting.save()
    access.clear_cache()
    mine = Customer.objects.create(company='zz Buyer', security_level=1)
    item = Item.objects.create(name='zz Widget', sku='ZZ-W1', security_level=1, price={'base': 10.0, 'retail': 10.0})
    yield (Connection.objects.create(name='Buyer', type='api', status='active', role='customer',
                                     scope={'customer': [mine.pk]}), mine, item)
    access.clear_cache()


def _order_bundle(conn, mine, widget, **line):
    from tests.test_a_received_row_is_saved_as_its_connection import _order
    row = _order(mine, widget)
    row['lines'][0].update(line)
    return Bundle.objects.create(connection=conn, direction='pull', model_name='order', payload={'records': [row]})


def test_an_order_comes_in_without_what_its_line_only_says_about_the_item(client, django_user_model, shipped_customer):
    """Read of fix/w15, M3: a description or an ida on a line left the whole order out, against Q680."""
    from apps.transactions.models import Order
    b = _order_bundle(*shipped_customer, item={'description': 'zz Their words', 'ida_item': 'THEIRS-1'}, price={'unit': 1})
    names = ['lines[0].item.description', 'lines[0].item.ida_item', 'lines[0].price.unit']
    _writes, [left] = _split(b)
    assert (left['whole'], sorted(left['fields'])) == (False, names)
    _shown, _b = _approved(client, django_user_model, b)
    status, result, body = _cmd(client, b, 'import')
    assert status == 200 and (result['created'], result['left_out_rows'], result['left_out_fields']) == (1, 0, 3), body
    [line] = Order.objects.get(uuid=b.payload['records'][0]['uuid']).lines.all()
    assert (line.item['item_id'], line.quantity['active']) == (shipped_customer[2].pk, 5)
    assert line.item['description'] != 'zz Their words' and float(line.price['unit']) == 10.0


@pytest.mark.parametrize('line, needs', [
    ({'item': {'unit_measure': 'CS', 'description': 'zz'}}, 'lines[0].item.unit_measure'),
    ({'quantity': {'staged': 5}}, 'lines[0].quantity.staged'),            # all it says of a quantity is left out
    ({'_points_to': {}, 'item': {'ida_item': 'THEIRS-1'}}, 'lines[0].item.ida_item')])        # and of an item
def test_an_order_whose_line_loses_what_makes_it_that_line_stays_out(shipped_customer, line, needs):
    writes, left = _split(_order_bundle(*shipped_customer, **line))
    [whole] = [e for e in left if e['whole']]
    assert writes == [None] and f'cannot be saved without {needs}, which' in whole['why'], left


@pytest.mark.parametrize('leaf', ['lines.item.item_id', 'lines.quantity.active'])
def test_an_order_whose_role_may_not_name_the_item_or_the_quantity_stays_out(shipped_customer, leaf):
    fields = ['lines.item.item_id', 'lines.quantity.active', 'lines.quantity.staged', 'lines.item.description']
    fields.remove(leaf)
    _grant('order', 'customer', {'view': ['id', *fields], 'edit': fields, 'create': True, 'scope': {}})
    b = _order_bundle(*shipped_customer, item={'description': 'zz'}, quantity={'active': 5, 'staged': 1})
    writes, left = _split(b)
    assert writes == [None] and any(e['whole'] for e in left), left
