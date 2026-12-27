"""The Package record (Bill, 2026-12-26: "lets add the package model now"): a package filled over time, what
becomes of it when its invoice or its order goes, its insurance, who reads it, and that a database holding
packages still balances, packs and loads."""
import importlib
import json
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import transaction

from apps.core.models import Setting
from apps.core.services import access
from apps.core.services.balance_checker import check_balances
from apps.core.services.delete import delete_record
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Order, OrderLine, Package
from tests.command_roles import login, rep_of, result, run, shipped_access  # noqa: F401
from tests.test_packing import _client, _do, _item, _order, _pack, _refused

pytestmark = pytest.mark.django_db
WHEN = 1790000000000


def _open(order, line, quantity, **more):
    """One package kept open."""
    [pk] = _do(order, 'pack', close=False, packages=[{'items': [{'line_id': line.pk, 'quantity': quantity}], **more}])['packages']
    return Package.objects.get(pk=pk)


def _on(package, verb, **data):
    return run_command(Actor.system(source='command'), verb, 'package', package.pk, data)


def _no(package, verb, **data):
    with pytest.raises(Refused) as caught:
        _on(package, verb, **data)
    return caught.value.code


def _read(client, package):
    """The package as this login reads it; None when it is not theirs to see."""
    return client.get(f'/wcapi/package/{package.pk}/').json()['data']['record']


def _left(order):
    return [row['left'] for row in _do(order, 'packing')['lines']]


# ── A package kept open ──────────────────────────────────────────────────────

def test_an_open_package_is_on_no_invoice_and_its_goods_are_set_aside():
    order, [line] = _order((_item('BOLT', weight=2), 10))
    package = _open(order, line, 6, weight=12.5)
    assert (package.status, package.invoice_id, package.dt_packed) == ('open', 0, 0) and not Invoice.objects.exists()
    assert (package.ida, package.customer_id, package.security_level) == (f'{order.ida}-b1', order.customer_id, order.security_level)
    assert _left(order) == [4] and _do(order, 'pick')['lines'][0]['qty'] == 4
    assert _refused(order, 'pack', packages=[{'items': [{'line_id': line.pk, 'quantity': 5}]}]) == 'more_than_left'
    line.refresh_from_db()
    assert line.quantity['remaining'] == 10, 'nothing has left the order'


def test_an_open_package_is_filled_checked_again_and_closed_onto_an_invoice():
    order, [line] = _order((_item('BOLT', weight=2), 10))
    package = _open(order, line, 6, weight=9, confirm_weight=True, length=12)
    more = {'package_id': package.pk, 'items': [{'line_id': line.pk, 'quantity': 8}]}
    assert _refused(order, 'pack', close=False, packages=[more]) == 'weight_differs', 'it was confirmed with six in it'
    assert _do(order, 'pack', close=False, packages=[{**more, 'weight': 17}])['packages'] == [package.pk]
    package.refresh_from_db()
    assert (package.measure['weight'], package.measure['length'], package.measure['weight_confirmed']) == (17, 12, False)
    made = _do(order, 'pack', packages=[{'package_id': package.pk}, {'items': [{'line_id': line.pk, 'quantity': 2}]}])
    invoice = Invoice.objects.get(pk=made['invoice_id'])
    assert invoice.lines.get().quantity['active'] == 10
    package.refresh_from_db()
    assert (package.status, package.invoice_id, package.measure['weight']) == ('closed', invoice.pk, 17) and package.dt_packed > WHEN
    assert _refused(order, 'pack', packages=[{'package_id': package.pk}]) == 'not_an_open_package'


def test_a_package_of_another_order_and_one_named_twice_are_refused():
    order, [line] = _order((_item('BOLT'), 10))
    other, [theirs] = _order((_item('NUT'), 10))
    package, foreign = _open(order, line, 1), _open(other, theirs, 1)
    for packages in ([{'package_id': foreign.pk}], [{'package_id': package.pk}] * 2, [{'package_id': 'x'}]):
        assert _refused(order, 'pack', packages=packages) == 'not_an_open_package'
    assert _refused(order, 'pack', packages=[{'package_id': package.pk, 'cartons': {'item_id': 1, 'quantity': 1}}]) == 'cartons_alone'
    assert _refused(order, 'pack', close='no', packages=[{'package_id': package.pk}]) == 'close_is_yes_or_no'
    assert not Invoice.objects.exists()


def test_a_package_keeps_where_it_went_when_the_invoice_is_readdressed():
    order, [line] = _order((_item('BOLT'), 10))
    Order.objects.filter(pk=order.pk).update(ship_via='UPS', addresses={'ship_to': {
        'company': 'Dock Co', 'attention': 'Ann', 'full_address': '1 Dock St', 'instructions': 'ring'}})
    invoice = Invoice.objects.get(pk=_pack(order, (line, 6))['invoice_id'])
    Invoice.objects.filter(pk=invoice.pk).update(addresses={'ship_to': {'full_address': 'Elsewhere'}})
    package = Package.objects.get()
    assert package.ship_to == {'company': 'Dock Co', 'attention': 'Ann', 'full_address': '1 Dock St', 'phone': ''}
    assert package.carrier == 'UPS'


def test_an_open_package_is_given_up_and_its_tag_is_not_given_again():
    order, [line] = _order((_item('BOLT'), 10))
    package = _open(order, line, 6)
    _on(package, 'void')
    package.refresh_from_db()
    assert package.status == 'void' and _left(order) == [10]
    assert _no(package, 'void') == _no(package, 'tracking', tracking='X') == _no(package, 'insure', insured=False) == 'package_is_void'
    assert _open(order, line, 1).ida == f'{order.ida}-b2'
    _pack(order, (line, 1))
    closed = Package.objects.get(status='closed')
    assert _no(closed, 'void') == 'package_is_invoiced'


def test_a_package_holds_only_what_its_schemas_say():
    from pydantic import ValidationError
    order, [line] = _order((_item('BOLT'), 10))
    for column, value in (('label', {'token': 'secret'}), ('measure', {'weight': -1}), ('measure', {'weight': float('nan')}),
                          ('contents', {'items': [{'line_id': line.pk, 'quantity': 0}]}), ('events', [{'dt': 1, 'pallet': 2}])):
        with pytest.raises(ValidationError):
            Package.objects.create(order_id=order.pk, **{column: value})


# ── Insurance and the carrier's bill ─────────────────────────────────────────

def test_insurance_starts_from_the_declared_value_and_is_settled_before_the_package_is_closed():
    order, [line] = _order((_item('BOLT'), 10))
    package = _open(order, line, 6, declared_value=143.52)
    assert _no(package, 'tracking', dt_shipped=WHEN) == 'package_is_open'
    assert _no(package, 'insure', claim={'number': 'C1'}) == 'nothing_to_claim'
    _on(package, 'insure', insured=True, provider='UPS')
    package.refresh_from_db()
    assert (package.insurance['insured_value'], package.insurance['provider']) == (143.52, 'UPS')
    _on(package, 'insure', insured_value=200)
    _do(order, 'pack', packages=[{'package_id': package.pk}])
    assert _no(package, 'insure', insured_value=300) == 'package_is_closed'
    _on(package, 'insure', premium=4.4, claim={'number': 'C1', 'amount': 90, 'dt_filed': WHEN, 'state': 'open'})
    package.refresh_from_db()
    assert (package.insurance['insured_value'], package.costs['insurance'], package.insurance['claim']['amount']) == (200, 4.4, 90)
    assert '4.4' not in str(package.comments), 'the premium is a cost'


def test_goods_are_not_insured_for_nothing_and_a_wrong_word_is_named():
    order, [line] = _order((_item('BOLT'), 10))
    package = _open(order, line, 6)
    assert _no(package, 'insure', insured=True) == 'insured_for_nothing'
    assert _no(package, 'insure', insured='yes') == 'insured_is_yes_or_no'
    assert _no(package, 'insure', premuim=4) == _no(package, 'insure') == 'nothing_to_record'


# ── When its invoice or its order goes ───────────────────────────────────────

@pytest.mark.parametrize('door', ['http', 'model', 'queryset'])
def test_an_order_with_an_invoice_is_not_deleted_by_any_door(door):
    """Bill, Q735: "it is reversed by credit memo"."""
    order, [line] = _order((_item('BOLT'), 10))
    invoice = Invoice.objects.get(pk=_do(order, 'to_invoice', lines=[{'line_id': line.pk, 'qty': 6}])['invoice_id'])
    if door == 'http':
        answer = _client().delete(f'/wcapi/order/{order.pk}/')
        assert answer.status_code == 409 and invoice.ida in str(answer.content) and 'credit memo' in str(answer.content), answer.content
    else:
        with pytest.raises(ValueError, match='credit memo'), transaction.atomic():
            order.delete() if door == 'model' else Order.objects.filter(pk=order.pk).delete()
    assert OrderLine.objects.filter(order_id=order.pk).count() == 1
    delete_record(Actor.system(source='command'), 'invoice', invoice.pk)
    assert delete_record(Actor.system(source='command'), 'order', order.pk).deleted, 'with its invoice gone it is an order as any other'


def test_an_order_never_invoiced_goes_with_its_open_package_and_leaves_its_void_ones():
    order, [line] = _order((_item('BOLT'), 10))
    given_up, waiting = _open(order, line, 1), _open(order, line, 2)
    _on(given_up, 'void')
    assert _client().delete(f'/wcapi/order/{order.pk}/').status_code == 200
    assert list(Package.objects.values_list('pk', 'status')) == [(given_up.pk, 'void')], waiting.ida


def test_a_deleted_invoice_voids_its_packages_by_every_door_and_says_so():
    order, [line] = _order((_item('BOLT'), 10))
    invoice = Invoice.objects.get(pk=_pack(order, (line, 6))['invoice_id'])
    Invoice.objects.filter(pk=invoice.pk).delete()
    package = Package.objects.get()
    assert (package.status, package.invoice_id) == ('void', 0) and invoice.ida in str(package.comments['process'])


def test_the_record_of_what_was_shipped_or_paid_for_is_not_deleted():
    order, [line] = _order((_item('BOLT'), 10))
    invoice = Invoice.objects.get(pk=_pack(order, (line, 6))['invoice_id'])
    package, client = Package.objects.get(), _client()
    assert client.delete(f'/wcapi/package/{package.pk}/').status_code == 409
    Package.objects.filter(pk=package.pk).update(label={**package.label, 'state': 'voided', 'dt_bought': WHEN})
    invoice.delete()
    answer = client.delete(f'/wcapi/package/{package.pk}/')
    assert answer.status_code == 409 and 'label' in str(answer.content), answer.content
    waiting = _open(order, line, 1)
    Package.objects.filter(pk=waiting.pk).update(label={**waiting.label, 'state': 'bought'})
    assert _no(waiting, 'void') == 'label_bought'
    assert Order.objects.filter(pk=order.pk).exists()
    with pytest.raises(ValueError, match='label'), transaction.atomic():
        order.delete()


# ── Who reads it ─────────────────────────────────────────────────────────────

SECRET = '4242.42'


def _shipped(buyer):
    order, [line] = _order((_item('BOLT'), 10))
    Order.objects.filter(pk=order.pk).update(customer_id=buyer.pk, rep_id=buyer.rep_id)
    order.refresh_from_db()
    waiting = _open(order, line, 1, tracking='WAITING')
    _pack(order, (line, 6), tracking='1Z9', declared_value=77)
    package = Package.objects.get(status='closed')
    _on(package, 'tracking', carrier='UPS', dt_shipped=WHEN, freight_cost=float(SECRET))
    _on(package, 'insure', premium=float(SECRET))
    package.refresh_from_db()
    package.events = [{'dt': WHEN, 'status': 'in transit', 'location': 'Tulsa', 'message': ''}]
    package.save()
    return order, package, waiting


@pytest.mark.parametrize('role', ['customer', 'buyer'])
def test_a_customer_reads_where_their_packages_are_and_nothing_else(shipped_access, role):
    buyer = OrgBase.objects.create(company='Box Buyer', org_type='customer', is_active=True, security_level=1)
    other = OrgBase.objects.create(company='Someone Else', org_type='customer', is_active=True, security_level=1)
    _order_, package, waiting = _shipped(buyer)
    _person, client = login(role, customer=buyer)
    seen = client.get(f'/wcapi/package/{package.pk}/')
    assert seen.status_code == 200 and '1Z9' in str(seen.content) and 'Tulsa' in str(seen.content), seen.content
    for hidden in (SECRET, 'BOLT', 'insurance', 'costs', 'contents', 'declared_value', 'UPS', 'label'):
        assert hidden not in str(seen.content), hidden
    listed = client.get('/wcapi/package/')
    assert '1Z9' in str(listed.content) and 'WAITING' not in str(listed.content)
    assert _read(client, waiting) is None, 'an open package is not shipped'
    client.patch(f'/wcapi/package/{package.pk}/', {'tracking': 'MINE', 'purpose': 'user-defined'}, format='json')
    package.refresh_from_db()
    assert (package.tracking, package.purpose) == ('1Z9', None)
    stranger = login(role, customer=other)[1]
    assert _read(stranger, package) is None
    assert '1Z9' not in str(stranger.get('/wcapi/package/').content)


def test_a_rep_reads_the_packages_of_their_own_orders_with_their_costs(shipped_access):
    buyer = OrgBase.objects.create(company='Box Buyer', org_type='customer', is_active=True, security_level=1)
    other = OrgBase.objects.create(company='Someone Else', org_type='customer', is_active=True, security_level=1)
    _rep, client = rep_of(buyer)
    _order_, package, _waiting = _shipped(buyer)
    seen = client.get(f'/wcapi/package/{package.pk}/')
    assert seen.status_code == 200 and '1Z9' in str(seen.content), seen.content
    record = Package.objects.get(pk=package.pk)
    assert (record.costs['actual'], record.costs['insurance']) == (float(SECRET), float(SECRET))
    assert str(seen.content).count(SECRET) >= 2, 'Q741: a rep reads the freight and the premium'
    client.patch(f'/wcapi/package/{package.pk}/', {'purpose': 'user-defined'}, format='json')
    package.refresh_from_db()
    assert package.purpose is None, 'they edit none'
    assert '1Z9' in str(client.get('/wcapi/package/').content)
    _rep, stranger = rep_of(other)
    assert _read(stranger, package) is None
    assert '1Z9' not in str(stranger.get('/wcapi/package/').content)


@pytest.mark.parametrize('role', ['vendor', 'manufacturer', 'assignee'])
def test_anyone_else_outside_reads_no_package(shipped_access, role):
    buyer = OrgBase.objects.create(company='Box Buyer', org_type='customer', is_active=True, security_level=1)
    _order_, package, _waiting = _shipped(buyer)
    client = login(role)[1]
    answer = client.get(f'/wcapi/package/{package.pk}/')
    assert answer.status_code in (403, 404) or answer.json()['data']['record'] is None
    assert '1Z9' not in str(client.get('/wcapi/package/').content)


@pytest.mark.parametrize('role', ['admin', 'warehouse', 'sales', 'agent'])
def test_nobody_types_a_package_and_staff_may_tag_one(shipped_access, role):
    buyer = OrgBase.objects.create(company='Box Buyer', org_type='customer', is_active=True, security_level=1)
    _order_, package, _waiting = _shipped(buyer)
    client = login(role)[1]
    assert client.post('/wcapi/package/', {}, format='json').status_code == 403
    answer = client.patch(f'/wcapi/package/{package.pk}/', {'purpose': 'user-defined', 'invoice_id': 0}, format='json')
    assert answer.status_code == 200, answer.content
    package.refresh_from_db()
    assert package.purpose == 'user-defined' and package.invoice_id


def test_the_tag_is_the_ida_as_a_bar_code():
    order, [line] = _order((_item('BOLT'), 10))
    package = _open(order, line, 1)
    bars = result(run(_client(), 'package', package.pk, 'barcode'))['bars']
    assert set(bars) == {'0', '1'} and bars.startswith('11010010000') or bars.startswith('11010011100')
    assert bars.endswith('1100011101011'), 'a Code 128 stop'
    package.refresh_from_db()
    assert not package.comments.get('process'), 'it writes nothing'


# ── The books, and a database that holds packages ────────────────────────────

def _found():
    return sorted((f['check'], f['record_id']) for f in check_balances(scope=('packages',))['findings'])


def test_the_balance_check_names_a_package_of_nothing_and_a_line_packed_twice():
    order, [line] = _order((_item('BOLT'), 10))
    _pack(order, (line, 6))
    given_up = _open(order, line, 1)
    _on(given_up, 'void')
    assert _found() == []
    Package.objects.filter(pk=given_up.pk).update(order_id=987654321)
    assert _found() == [], 'a void package holds nothing'
    package = Package.objects.get(status='closed')
    Package.objects.filter(pk=package.pk).update(invoice_id=987654321)
    assert _found() == [('package.invoice_missing', package.pk)]
    assert check_balances(scope=('packages',))['balanced'], 'advice'
    Package.objects.filter(pk=package.pk).update(invoice_id=0, order_id=987654321)
    assert _found() == [('package.order_missing', package.pk)] and not check_balances(scope=('packages',))['balanced']
    Package.objects.filter(pk=package.pk).update(order_id=order.pk)
    OrderLine.objects.filter(pk=line.pk).update(quantity={**line.quantity, 'active': 5})
    [finding] = check_balances(scope=('packages',))['findings']
    assert (finding['check'], finding['record_id'], finding['have'], finding['expect']) == ('package.more_than_ordered', line.pk, 6, 5)


def test_a_database_with_packages_is_packed_loaded_and_removed(tmp_path):
    from apps.core.services.bundle_references import references
    from tests.test_bundle_keeps_the_balances import _empty
    item = _item('BOLT', weight=2)
    type(item).objects.filter(pk=item.pk).update(quantity={**item.quantity, 'on_hand': 0})   # no stock without its journal
    order, [line] = _order((item, 10))
    _pack(order, (line, 6), weight=13, tracking='1Z9', length=12, declared_value=100)
    package = Package.objects.get()
    package.contents['items'][0].update(serials=['100234', 'SN-7'], lot='77')
    package.label.update(carrier_shipment_id='998877')
    package.costs.update(freight=12, handling=3)
    package.insurance.update(insured=True, insured_value=100)
    package.events = [{'dt': WHEN, 'status': 'in transit', 'location': '', 'message': ''}]
    package.save()
    named = {(r.path, r.label, r.value) for r in references('transactions.Package', Package.objects.values().get())}
    assert named >= {('order_id', 'transactions.Order', order.pk), ('invoice_id', 'transactions.Invoice', package.invoice_id),
                     ('customer_id', 'orgs.OrgBase', order.customer_id),
                     ('contents.items.line_id', 'transactions.OrderLine', line.pk),
                     ('contents.items.item_id', 'products.Item', line.item_fk_id)}
    assert not [r for r in references('transactions.Package', Package.objects.values().get()) if r.fault]
    out, before = tmp_path / 'demo.json', Package.objects.values().get()
    call_command('pack_demo_bundle', '--all', '--demo-source', 'packages-test', '--output', str(out))
    assert [r['id'] for r in json.loads(out.read_text())['data']['transactions.Package']] == [package.pk]
    _empty()
    assert not Package.objects.exists() and not Order.objects.exists()
    call_command('load_demo_data', input=str(out), data_only=True)
    loaded = Package.objects.values().get()
    same = ('id', 'ida', 'order_id', 'invoice_id', 'customer_id', 'contents', 'measure', 'label', 'costs', 'insurance', 'events')
    assert [loaded[k] for k in same] == [before[k] for k in same] and loaded['refs']['demo_source'] == 'packages-test'
    Package.objects.get().save()
    call_command('remove_demo_data', source='packages-test')
    assert not Package.objects.exists()


# ── What an installation is given ────────────────────────────────────────────

CORE = 'apps.core.migrations.0117_packages_have_their_own_record'


def test_an_installation_learns_that_a_package_is_a_record_and_a_second_run_changes_nothing():
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    from apps.core.models import Report
    from tests.shipped_reports import report
    # As the migration meets them: the models of its own point in the history, not today's guarded ones.
    then = MigrationExecutor(connection).loader.project_state(('core', CORE.rsplit('.', 1)[-1])).apps
    forward = lambda: importlib.import_module(CORE).forward(then, None)
    definition = lambda key: Setting.objects.get(purpose='wc:model', parent_model=key)
    order = definition('order')
    shipped = json.loads((Path(__file__).resolve().parents[1] / 'init-bundle.json').read_text())['settings']
    held = next(s['config'] for s in shipped if s.get('purpose') == 'wc:model' and s['parent_model'] == 'order')
    held['access']['sets']['all'] += ['shipping.packages.weight', 'shipping.package_count']
    held['access']['roles']['sales'] = {'view': ['id', 'shipping.packages.items.line_id'], 'edit': []}
    held['layout']['tabs'] = ['contacts', 'documents']
    for section in held['layout']['form']['default']['sections']:
        if section.get('type') == 'tabs':
            section['tabs'] = [{'label': 'mine', 'content': 'contacts'}, {'label': 'documents', 'content': 'documents'}]
    Setting.objects.filter(pk=order.pk).update(config=held)
    Setting.objects.filter(purpose='wc:model', parent_model='package').delete()
    Report.objects.all().delete()
    Report.objects.create(ida='SOME-REPORT', name='Some report', target_model='order')
    try:
        forward()
        config = definition('order').config
        assert 'shipping.package' not in json.dumps(config) and config['access']['roles']['sales']['view'] == ['id']
        assert config['layout']['tabs'] == ['contacts', 'packages', 'documents']
        [tabs] = [s['tabs'] for s in config['layout']['form']['default']['sections'] if s.get('type') == 'tabs']
        assert [t['label'] for t in tabs] == ['mine', 'packages', 'documents']
        made = definition('package')
        assert made.ida == 'wc-model-package' and not access.validate_access('package', made.config['access'])
        for ida in ('RPT-PACKAGE-SLIP', 'RPT-PACKAGE-TAG'):
            assert Report.objects.get(ida=ida).config == report(ida)['config']
        made.save()                                              # the door's own checks accept it
        before = list(Setting.objects.order_by('pk').values_list('pk', 'config')), Report.objects.count()
        forward()
        assert before == (list(Setting.objects.order_by('pk').values_list('pk', 'config')), Report.objects.count())
        Setting.objects.filter(purpose='wc:model').delete()
        Report.objects.all().delete()
        forward()
        assert not Setting.objects.filter(purpose='wc:model').exists() and not Report.objects.exists(), 'a new one is given them by its package'
    finally:
        access.clear_cache()


@pytest.mark.parametrize('name', ['init-bundle.json', 'settings-bundle.json', 'demo-bundle.json'])
def test_the_shipped_definitions_know_the_package_and_not_the_array(name):
    text = (Path(__file__).resolve().parents[1] / name).read_text()
    shipped = {s['parent_model']: s['config'] for s in json.loads(text)['settings'] if s.get('purpose') == 'wc:model'}
    assert 'shipping.package' not in text
    assert shipped['package']['access'] == access.default_access('package')
    for model in ('order', 'invoice', 'customer'):
        assert 'packages' in shipped[model]['layout']['tabs'], model


def test_a_document_that_still_holds_the_array_is_refused_by_name():
    from common.schemas.transaction_envelopes import TransactionShipping
    with pytest.raises(ValueError, match='packages'):
        TransactionShipping(packages=[])
