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
