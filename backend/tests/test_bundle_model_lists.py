"""A bundle is packed from a named list of models. The demo list is what WebClerk ships, with the
journal its balances are made from, and holds no projects or actions; the operations list adds what a company that builds and maintains things
keeps. The loader reads the list from the bundle, and removal covers both."""
import json

import pytest
from django.apps import apps
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.models import Action
from apps.core.services.demo_bundle import (BUNDLE_MODEL_LISTS, INFRASTRUCTURE_MODELS, DEMO_BUNDLE_MODELS, OPERATIONS_BUNDLE_MODELS,
                                            demo_tables_children_first, tag_column)
from apps.transactions.models import Project, WorkOrder

ADDED = {'accounts.Currency', 'products.Serial', 'transactions.Receipt', 'transactions.ReceiptLine', 'transactions.Project', 'core.Action'}
JOURNAL = {'products.InventoryLayer', 'products.InventoryMovement', 'transactions.WorkOrder', 'core.Pending'}


def test_the_operations_list_is_the_demo_list_and_the_added_models():
    assert set(OPERATIONS_BUNDLE_MODELS) - set(DEMO_BUNDLE_MODELS) == ADDED
    assert not ADDED & set(DEMO_BUNDLE_MODELS) and JOURNAL <= set(DEMO_BUNDLE_MODELS)
    assert [m for m in OPERATIONS_BUNDLE_MODELS if m not in ADDED] == DEMO_BUNDLE_MODELS
    assert len(set(OPERATIONS_BUNDLE_MODELS)) == len(OPERATIONS_BUNDLE_MODELS)


@pytest.mark.parametrize('name', sorted(BUNDLE_MODEL_LISTS))
def test_every_model_of_a_list_can_be_told_apart_and_tagged(name):
    """The loader skips a row it has by uuid; removal finds a row by the demo_source of its tag column."""
    for label in BUNDLE_MODEL_LISTS[name]:
        Model = apps.get_model(label)
        assert {'uuid', tag_column(Model)} <= {f.attname for f in Model._meta.concrete_fields}, label
        assert tag_column(Model) == ('config' if label == 'core.Pending' else 'refs')


def test_an_added_model_comes_after_the_models_it_points_at():
    place = {label: i for i, label in enumerate(OPERATIONS_BUNDLE_MODELS)}
    for label in ADDED:
        for field in apps.get_model(label)._meta.concrete_fields:
            target = field.related_model and field.related_model._meta.label
            if target and target != label:
                assert place[target] < place[label], (label, target)


def _work():
    project = Project.objects.create(name='Guideway')
    action = Action.objects.create(project_id=project.pk, ida='act-guideway')
    order = WorkOrder.objects.create()
    return project, action, order


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_operations_records_are_packed_loaded_and_removed(tmp_path):
    rows = _work()
    out = tmp_path / 'operations.json'
    call_command('pack_demo_bundle', '--all', '--models', 'operations', '--demo-source', 'operations-test',
                 '--output', str(out))
    bundle = json.loads(out.read_text())
    assert bundle['models'] == OPERATIONS_BUNDLE_MODELS
    for row in rows:
        assert row.pk in [r['id'] for r in bundle['data'][row._meta.label]], row._meta.label
        type(row).objects.filter(pk=row.pk).delete()

    call_command('load_demo_data', input=str(out), data_only=True)
    for row in rows:
        assert type(row).objects.get(pk=row.pk).refs['demo_source'] == 'operations-test', row._meta.label

    mine = Project.objects.create(name='Mine')
    call_command('remove_demo_data', source='operations-test')
    for row in rows:
        assert not type(row).objects.filter(pk=row.pk).exists(), row._meta.label
    assert Project.objects.filter(pk=mine.pk).exists()


@pytest.mark.django_db
def test_the_demo_list_is_the_default_and_packs_no_project(tmp_path):
    _work()
    out = tmp_path / 'demo.json'
    call_command('pack_demo_bundle', '--all', '--output', str(out))
    bundle = json.loads(out.read_text())
    assert bundle['models'] == DEMO_BUNDLE_MODELS == list(bundle['data'])


def test_packing_every_row_is_asked_for(tmp_path):
    with pytest.raises(CommandError, match='say so with --all'):
        call_command('pack_demo_bundle', '--models', 'operations', '--output', str(tmp_path / 'x.json'))


def test_removal_covers_every_added_table():
    assert {apps.get_model(label)._meta.db_table for label in ADDED - INFRASTRUCTURE_MODELS} <= {table for table, _ in demo_tables_children_first()}
