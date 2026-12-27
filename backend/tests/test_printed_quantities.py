"""A printed document shows its lines' quantities (Bill, 2026-12-17, Q306).

render_report read quantity.ordered and quantity.shipped, which no line has, so every document
printed 0. A line's quantity is active, and the document gives it its meaning; what an order
line still owes is remaining (docs transactions/line-quantity.md).
"""
import re

import pytest

from apps.core.services import render_report as rr

pytestmark = pytest.mark.django_db

ITEM = {'item_id': 1, 'description': 'Widget'}


def _document(model, active, **line):
    """A saved document with one line of `active`; returns (document, line)."""
    from django.apps import apps
    doc = apps.get_model('transactions', model).objects.create()
    made = apps.get_model('transactions', f'{model}Line').objects.create(
        **{model.lower(): doc}, item=ITEM, quantity={'active': active}, **line)
    return doc, made


def _to_a_customer(order):
    """What To Invoice, and so packing, asks of an order."""
    from apps.orgs.models import OrgBase
    order.customer = OrgBase.objects.create(company='Print Buyer', org_type='customer', is_active=True)
    order.terms = 'N30'
    order.save()


def _cells(template, model, doc):
    """The text of the document's one printed line, cell by cell."""
    data = rr._load_single_record(model, doc.pk)
    html = (rr._TEMPLATE_MAP[template](data, rr._get_company_info()) if template
            else rr._template_generic(data, rr._get_company_info(), model))
    row = next(r for r in re.findall(r'<tr>(.*?)</tr>', html, re.S) if 'Widget' in r)
    return [re.sub(r'<[^>]+>', '', c).strip() for c in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]


@pytest.mark.parametrize('template, model, column', [
    ('invoice', 'Invoice', 2), ('order_confirmation', 'Order', 2), ('purchase_order', 'Purchase', 2),
    ('proforma_invoice', 'Order', 4), (None, 'Quote', 3), (None, 'Receipt', 3), (None, 'WorkOrder', 3),
])
def test_the_quantity_column_is_the_lines_active(template, model, column):
    doc, _line = _document(model, 7)
    assert _cells(template, model.lower(), doc)[column] == '7'


def test_a_part_quantity_prints_its_decimals():
    doc, _line = _document('Invoice', 2.5)
    assert _cells('invoice', 'invoice', doc)[2] == '2.50'


def test_an_order_part_shipped_picks_what_is_left():
    order, ordered = _document('Order', 10)
    invoice, _shipped = _document('Invoice', 6, refs={'source': {'order_line_id': ordered.pk}})
    ordered.refresh_from_db()
    assert ordered.quantity['remaining'] == 4
    assert _cells('order_confirmation', 'order', order)[2] == '10'
    assert _cells('pick_list', 'order', order)[3] == '4'
    assert _cells('packing_slip', 'order', order)[2:] == ['10', '0']       # nothing was packed
    assert _cells('packing_slip', 'invoice', invoice)[2:] == ['6', '6']


def test_an_orders_packing_slip_shows_what_was_packed_in_that_shipment():
    """Bill, 2026-12-18, Q314: not everything invoiced so far. It is the last invoice of boxes."""
    from apps.core.services.door import Actor
    from apps.core.services.verbs import run_command
    from apps.transactions.services.fulfillment.fulfillment_pack import pack
    from apps.products.models import Item
    item = Item.objects.create(name='Widget')
    order, line = _document('Order', 10)
    line.item_fk, line.item = item, {**ITEM, 'item_id': item.pk}
    line.save()
    _to_a_customer(order)
    order.refresh_from_db()

    def shown():
        data = run_command(Actor.system(), 'packed', 'order', order.pk, {})
        printed = _cells('packing_slip', 'order', order)[3]
        assert float(printed) == data['lines'].get(str(line.pk), 0)      # the browser's figure is the server's
        return printed

    first = pack(order, {'packages': [{'items': [{'line_id': line.pk, 'quantity': 4}, {'line_id': line.pk, 'quantity': 2}]}]}, Actor.system())
    assert shown() == '6'
    run_command(Actor.system(), 'tracking', 'package', first['packages'][0], {'dt_shipped': 1790000000000})
    assert shown() == '6'
    order.refresh_from_db()
    pack(order, {'packages': [{'items': [{'line_id': line.pk, 'quantity': 3}]}]}, Actor.system())
    assert shown() == '3'
    assert _cells('pick_list', 'order', order)[3] == '1'


def test_the_browsers_packed_reply_is_the_one_the_server_gives():
    """The browser's test reads orderPacked.json. A hand-written mock without `result` passed there
    while every order's packing slip printed blank (2026-12-19)."""
    import json
    from pathlib import Path
    from apps.core.services.door import Actor
    from tests.helpers.auth import make_authenticated_client
    from apps.transactions.services.fulfillment.fulfillment_pack import pack
    from apps.products.models import Item
    item = Item.objects.create(name='Widget')
    order, line = _document('Order', 10)
    line.item_fk, line.item = item, {**ITEM, 'item_id': item.pk}
    line.save()
    _to_a_customer(order)
    pack(order, {'packages': [{'items': [{'line_id': line.pk, 'quantity': 6}]}]}, Actor.system())
    reply = make_authenticated_client().post(f'/wcapi/order/{order.pk}/packed/', {}, format='json')
    assert reply.status_code == 200, reply.content
    got = reply.json()
    assert got['data'].pop('record')['id'] == order.pk
    fixture = json.loads((Path(rr.__file__).resolve().parents[4] / 'frontend/src/components/print/__fixtures__'
                          / 'orderPacked.json').read_text())
    fixture.pop('_about')
    fixture['data']['result'] = {'order_id': order.pk, 'lines': {str(line.pk): 6.0}}
    assert got == fixture


def test_the_saved_order_forms_name_the_same_figures():
    """The forms the browser prints: shipped in the bundles, and corrected on a live database."""
    import importlib
    import json
    from pathlib import Path
    from tests.shipped_reports import form
    fix = importlib.import_module('apps.core.migrations.0093_help_sends_and_order_forms').with_order_figures

    def quantities(form):
        return [c['field'] for s in form['sections'] if s['type'] == 'line_items'
                for c in s['columns'] if c['field'].startswith('quantity.')]
    assert quantities(form('MVP-PICK-TICKET')) == ['quantity.remaining']
    assert quantities(form('MVP-PACKING-SLIP')) == ['quantity.packed']
    expect = {'pick_list': ['quantity.remaining'], 'pick_request': ['quantity.remaining'],
              'packing_slip': ['quantity.packed']}
    backend, seen = Path(rr.__file__).resolve().parents[3], 0

    def walk(node):
        nonlocal seen
        if isinstance(node, dict):
            config = node.get('config')
            if node.get('target_model') == 'order' and isinstance(config, dict) and config.get('form') \
                    and config.get('template') in expect:
                assert quantities(config['form']) == expect[config['template']], node.get('name')
                seen += 1
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)
    for name in ('init-bundle.json', 'demo-bundle.json'):
        walk(json.loads((backend / name).read_text()))
    assert seen >= 4

    old = {'template': 'packing_slip', 'form': {'sections': [{'type': 'line_items', 'columns': [
        {'field': 'item.description'}, {'field': 'quantity.active', 'label': 'Qty Shipped'}]}]}}
    assert quantities(fix(old)['form']) == ['quantity.packed'] and quantities(old['form']) == ['quantity.active']
    ordered = {'template': 'packing_slip', 'form': {'sections': [{'type': 'line_items', 'columns': [
        {'field': 'quantity.active', 'label': 'Ordered'}]}]}}
    assert fix(ordered) == ordered                                        # a column a person labelled otherwise


def test_a_sample_document_prints_its_quantities():
    sample = rr._normalize_sample_data({'lines': [{'item': ITEM, 'quantity': {'active': 48}}]})
    html = rr._TEMPLATE_MAP['packing_slip'](sample, rr._get_company_info())
    assert re.findall(r'<td class="text-right">(\d+)</td>', html) == ['48', '48']
