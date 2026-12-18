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


def test_an_order_part_shipped_picks_what_is_left_and_shows_what_went():
    order, ordered = _document('Order', 10)
    invoice, _shipped = _document('Invoice', 6, refs={'source': {'order_line_id': ordered.pk}})
    ordered.refresh_from_db()
    assert ordered.quantity['remaining'] == 4
    assert _cells('order_confirmation', 'order', order)[2] == '10'
    assert _cells('pick_list', 'order', order)[3] == '4'
    assert _cells('packing_slip', 'order', order)[2:] == ['10', '6']
    assert _cells('packing_slip', 'invoice', invoice)[2:] == ['6', '6']


def test_a_sample_document_prints_its_quantities():
    sample = rr._normalize_sample_data({'lines': [{'item': ITEM, 'quantity': {'active': 48}}]})
    html = rr._TEMPLATE_MAP['packing_slip'](sample, rr._get_company_info())
    assert re.findall(r'<td class="text-right">(\d+)</td>', html) == ['48', '48']
