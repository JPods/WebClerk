"""A column a shipped list shows can be filtered on by a role that views the whole record.

The list's filter box sends the column's own path. After S2-003 the door judges that path by the
caller's view list, and a path that names a branch (comments.process) or nothing a record carries
(a line's quantity.ordered) was refused for an admin too. A branch is now judged by the leaves
beneath it, and the lists no longer name what no record carries.
"""
import importlib
import json
from pathlib import Path

import pytest

from apps.core.layouts import designed
from apps.core.models import Setting
from apps.core.services import field_leaves as fl
from apps.core.services.door import Refused, resolve_model
from apps.core.views.wcapi import WCAPIGetView

pytestmark = pytest.mark.django_db

REPO = Path(__file__).resolve().parents[2]
BUNDLES = ('backend/init-bundle.json', 'backend/settings-bundle.json', 'backend/demo-bundle.json',
           'settings-bundle.json')


def _columns(layout):
    lists = (layout or {}).get('list') or {}
    groups = [lists] if isinstance(lists, list) else [
        (part or {}).get('columns') or [] for part in lists.values() if isinstance(part, dict)]
    return [c.get('field') if isinstance(c, dict) else c for columns in groups for c in columns]


def _layouts(source):
    if source == 'layouts.json':
        return list(designed().items())
    settings = json.loads((REPO / source).read_text())['settings']
    return [(s.get('parent_model'), (s.get('config') or {}).get('layout'))
            for s in settings if s.get('purpose') == 'wc:model']


def refused_for_a_role_that_views_everything(source):
    out = []
    for model_name, layout in _layouts(source):
        try:
            model_cls, model_key, _norm = resolve_model(model_name)
        except Refused:
            continue                                  # a Setting for a model this code no longer has
        everything = frozenset(fl.model_leaves(model_key)['leaves'])
        columns = {name for f in model_cls._meta.get_fields() for name in (f.name, getattr(f, 'attname', f.name))}
        for field in filter(None, _columns(layout)):
            # as the filter box sends it: an index is no part of the path
            parts = [p for p in field.replace('[', '.').replace(']', '').split('.') if not p.isdigit()]
            if parts[0] not in columns:
                continue                              # a computed column: the door names it unknown, as before
            if not WCAPIGetView._may_choose_by(model_key, model_cls, '.'.join(parts), everything):
                out.append(f'{model_name}.{field}')
    return sorted(set(out))


@pytest.mark.parametrize('source', ('layouts.json', *BUNDLES))
def test_every_shipped_list_column_can_be_chosen_by(source):
    assert refused_for_a_role_that_views_everything(source) == []


def test_a_branch_is_judged_by_the_leaves_beneath_it():
    order = resolve_model('order')[0]
    process = {leaf for leaf in fl.model_leaves('order')['leaves'] if leaf.startswith('comments.process.')}
    assert process
    may = WCAPIGetView._may_choose_by
    assert may('order', order, 'comments.process', frozenset(process))
    assert not may('order', order, 'comments.process', frozenset(sorted(process)[1:]))
    assert not may('order', order, 'comments', frozenset(process))          # comments.public is beneath it too


def test_a_branch_with_no_declared_leaf_is_no_ones():
    connection = resolve_model('connection')[0]
    everything = frozenset(fl.model_leaves('connection')['leaves'])
    assert not WCAPIGetView._may_choose_by('connection', connection, 'encryption', everything)


def test_stored_lists_lose_the_columns_no_record_carries():
    migration = importlib.import_module('apps.core.migrations.0104_lists_drop_columns_no_record_carries')
    setting = Setting.objects.get(purpose='wc:model', parent_model='item')
    setting.config = {**setting.config, 'layout': {'list': {'default': {'columns': [
        {'field': 'ida'}, {'field': 'quantity.committed'}, {'field': 'quantity.on_hand'}, 'quantity.on_order']}}}}
    setting.save()

    from django.apps import apps
    migration.forward(apps, None)

    setting.refresh_from_db()
    assert setting.config['layout']['list']['default']['columns'] == [{'field': 'ida'}, {'field': 'quantity.on_hand'}]


def test_no_page_reads_actions_by_a_key_no_action_carries():
    """The browser read its sprint list by metadata.quality_type, which no schema declares and
    nothing writes: the door refused it and the page showed an empty list without a word."""
    assert not any(leaf.startswith('metadata.quality_type') for leaf in fl.model_leaves('action')['leaves'])
    pages = [p for ext in ('*.ts', '*.tsx') for p in (REPO / 'frontend' / 'src').rglob(ext)]
    assert pages
    assert [str(p.relative_to(REPO)) for p in pages if 'metadata__quality_type' in p.read_text()] == []


# ── a computed column (browser pass 2026-12-26, defect 7) ─────────────────────────────────────

PARTY_LISTS = ('customer', 'vendor', 'rep', 'manufacturer', 'employee')


@pytest.fixture
def staff_client():
    from rest_framework.test import APIClient
    from apps.core.models import Contact
    from tests.utils import sign_in
    return sign_in(APIClient(), Contact.objects.create(email='lists@example.fake', role='admin'))


@pytest.mark.parametrize('model_name', PARTY_LISTS)
def test_a_party_list_is_filtered_by_the_name_column_it_ships(staff_client, model_name):
    """Every party list ships display_name as its name column. It is the company column's value,
    so the filter box under it filters company; it answered 400 unknown_filter."""
    model_cls = resolve_model(model_name)[0]
    model_cls.objects.create(company='Pinnacle Supply', security_level=1)
    model_cls.objects.create(company='Harbor Logistics', security_level=1)
    answer = staff_client.get(f'/wcapi/{model_name}/', {'display_name__icontains': 'Pinn'})
    assert answer.status_code == 200, answer.content
    data = answer.json()['data']
    rows = data.get('records') or data.get('results')
    assert [row['company'] for row in rows] == ['Pinnacle Supply']
    excluded = staff_client.get(f'/wcapi/{model_name}/', {'exclude__display_name__icontains': 'Pinn'})
    assert excluded.status_code == 200, excluded.content
    data = excluded.json()['data']
    assert 'Pinnacle Supply' not in [row['company'] for row in data.get('records') or data.get('results')]


def test_the_name_filter_is_judged_as_the_column_it_filters():
    """A role that may not view company may not choose rows by display_name either."""
    customer = resolve_model('customer')[0]
    view = WCAPIGetView()
    from apps.core.views.wcapi import NotViewableError
    everything = frozenset(fl.model_leaves('customer')['leaves'])
    assert view._parse_filters({'display_name__icontains': 'Pinn'}, 'customer', customer, everything) == {
        'company__icontains': 'Pinn'}
    with pytest.raises(NotViewableError):
        view._parse_filters({'display_name__icontains': 'Pinn'}, 'customer', customer, everything - {'company'})


def test_the_model_says_which_computed_columns_take_a_filter(staff_client):
    """The list offers a filter box under a computed column only where the model says the filter
    has a column to work on (frontend filterableColumns); a box under address_full or phone would
    answer 400."""
    answer = staff_client.get('/wcapi/_model_detail/', {'model_name': 'customer'})
    assert answer.status_code == 200, answer.content
    model = answer.json()['data']['model']
    assert model['filters_as'] == {'display_name': 'company'}
    assert 'display_name' not in [f['name'] for f in model['fields']]
    order = staff_client.get('/wcapi/_model_detail/', {'model_name': 'order'}).json()['data']['model']
    assert order['filters_as'] == {}
