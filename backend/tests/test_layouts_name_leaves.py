"""A form names what the record carries (readme 105 step 1, 2026-11-05).

A dotted form field must be a declared leaf: a dotted name no envelope declares is a guess,
and the field shows empty for everyone. The pending form named changes.doc_id, changes.line_id
and changes.reason; no pending carries them (its changes differ by purpose), so it shows
changes as one JSON field. The same check over every model in layouts.json is an audit, not a
test, until the line-card and panel fields are read against their own models (plan 101).
"""
import pytest

from apps.core.constants.model_registry import get_model_meta
from apps.core.layouts import designed
from apps.core.services import field_leaves as fl

pytestmark = pytest.mark.django_db


def _fields(node, out):
    if isinstance(node, dict):
        if isinstance(node.get('field'), str) and ('type' in node or 'width' in node or 'label' in node):
            out.add(node['field'])
        for v in node.values():
            _fields(v, out)
    elif isinstance(node, list):
        for x in node:
            _fields(x, out)
    return out


def unknown_fields(model_key, layout):
    """Names in `layout` that are neither a leaf, a field nor a property of the model."""
    leaves = fl.model_leaves(model_key)['leaves']
    model = get_model_meta(model_key).import_model()
    names = {f.name for f in model._meta.get_fields()} | {a for a in dir(model) if not a.startswith('_')}
    out = []
    for f in _fields(layout, set()):
        ok = f in leaves or any(l.startswith(f + '.') for l in leaves) or ('.' not in f and f in names)
        if not ok:
            out.append(f)
    return sorted(out)


def test_the_pending_form_names_what_a_pending_carries():
    assert unknown_fields('pending', designed()['pending']['form']) == []


CARD_FIELDS = {'email', 'phone', 'address_full', 'domain', 'attention'}   # opened in a card, never typed


def refused_on_save(model_key, layout):
    """Editable form fields the door would refuse: no concrete field, no declared leaf."""
    leaves = fl.model_leaves(model_key)['leaves']
    model = get_model_meta(model_key).import_model()
    concrete = {f.name for f in model._meta.concrete_fields} | {f.attname for f in model._meta.concrete_fields}
    out = []
    for sec in (layout.get('default') or {}).get('sections', []):
        for col in sec.get('columns', []):
            for f in col.get('fields', []):
                name = f.get('field')
                if not name or f.get('type') == 'readonly' or name in CARD_FIELDS:
                    continue
                ok = (name in concrete or name in leaves or any(l.startswith(name + '.') for l in leaves)
                      or ('.' in name and name.split('.')[0] in concrete))
                if not ok:
                    out.append(name)
    return sorted(out)


@pytest.mark.parametrize('model_key', sorted(designed().keys()))
def test_every_editable_form_field_is_one_the_door_accepts(model_key):
    """Bill, 2026-11-05: "saving customer is not working" — the form edited display_name, a
    property; the door refused it. A layout edits only what the model has."""
    assert refused_on_save(model_key, designed()[model_key].get('form') or {}) == []


BUNDLES = ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json', '../settings-bundle.json')


def _says_its_name(name, label):
    """A top-level field is labelled with its name. A nested one with its leaf's, or its branch's when the
    leaf only holds the value (Q804); or, where the leaf alone would mislead, with more of its own path."""
    if label == fl.leaf_label(name):
        return True
    more = label.lstrip('.')
    return '.' in label and name.split('.')[-1] not in fl.VALUE_LEAVES and f'.{name}'.endswith(f'.{more}')


def _synonyms(node, out):
    """(field, label) of every field labelled with other words than its name."""
    if isinstance(node, dict):
        name, label = node.get('field'), node.get('label')
        if isinstance(name, str) and isinstance(label, str) and not _says_its_name(name, label):
            out.append((name, label))
        for v in node.values():
            _synonyms(v, out)
    elif isinstance(node, list):
        for x in node:
            _synonyms(x, out)
    return out


def test_a_nested_field_is_called_by_the_part_that_says_something():
    """Q804: "if possible .bill_to, the number label adds not value"."""
    assert fl.leaf_label('phones.bill_to.number') == 'bill_to'
    assert fl.leaf_label('totals.tax') == 'tax' and fl.leaf_label('number') == 'number'
    assert not _says_its_name('phones.bill_to.number', 'phone')
    assert not _says_its_name('phones.bill_to.number', 'bill_to.number')


def test_a_shipped_layout_labels_a_field_with_its_own_name():
    """L8b-010 (Bill, 2026-11-28): "internally labels need to map to model understanding"; nested fields too
    since Q804 (Bill, 2026-12-28)."""
    assert _synonyms(designed(), []) == []


@pytest.mark.parametrize('name', BUNDLES)
def test_a_packaged_layout_labels_a_field_with_its_own_name(name):
    import json
    from tests.shipped_reports import BACKEND
    layouts = [s['config'].get('layout') for s in json.loads((BACKEND / name).read_text())['settings']
               if s.get('purpose') == 'wc:model']
    assert len(layouts) > 50 and _synonyms(layouts, []) == []


@pytest.mark.parametrize('name', ('layouts.json', *BUNDLES))
def test_the_item_form_names_the_stock_figures_the_system_writes(name):
    """Its boxes .on_order and .committed were always empty: no code writes those names. What is on purchase orders and
    on sales orders is quantity.on_po and quantity.on_so (live test 2027-01-01)."""
    import json
    from tests.shipped_reports import BACKEND
    from apps.products.models.item import QUANTITY_CANONICAL_KEYS
    layout = designed()['item']
    if name != 'layouts.json':
        layout = next(s['config']['layout'] for s in json.loads((BACKEND / name).read_text())['settings']
                      if s.get('purpose') == 'wc:model' and s['parent_model'] == 'item')
    figures = [f.split('.', 1)[1] for f in _fields(layout['form'], set()) if f.startswith('quantity.')]
    assert {'on_hand', 'on_po', 'on_so'} <= set(figures)
    assert set(figures) <= QUANTITY_CANONICAL_KEYS
