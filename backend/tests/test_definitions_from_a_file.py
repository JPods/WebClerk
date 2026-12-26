"""Settings and Reports are put to the same row check as records: what this release ships is read, and a
pointer at a record of the installation is refused in them as anywhere."""
import json
from pathlib import Path

import pytest

from apps.core.services.row_refusals import RowsRefused, refuse_rows

pytestmark = pytest.mark.django_db
BACKEND = Path(__file__).resolve().parents[1]
LABELS = ('core.Setting', 'core.Report')


def _wrong(data):
    try:
        refuse_rows(data, LABELS, keeps_ids=False)
    except RowsRefused as refused:
        return refused.wrong
    return []


@pytest.mark.parametrize('name', sorted(p.name for p in BACKEND.glob('*-bundle.json')))
def test_what_this_release_ships_is_read(name):
    from django.apps import apps
    bundle = json.loads((BACKEND / name).read_text())
    data = {}
    for label, part in zip(LABELS, ('settings', 'reports')):
        columns = {f.name for f in apps.get_model(label)._meta.concrete_fields} - {'id'}
        data[label] = [{k: v for k, v in row.items() if k in columns} for row in bundle.get(part) or []]
    assert data['core.Setting']
    assert _wrong(data) == []


@pytest.mark.parametrize('config, says', [
    ({'tax': {'default_jurisdiction_id': 5}}, 'config.tax.default_jurisdiction_id 5 names'),
    ({'primary_org': {'id': 5}}, 'config.primary_org.id 5 names'),
    ({'service': [{'connection_id': 5}]}, 'config.service.connection_id 5 names a sync.Connection'),
    ({'customer': 5}, 'config.customer 5 names a orgs.OrgBase'),
    ({'customer_id': True}, 'config.customer_id True is not an id'),
    ({'tax': {'collect_tax_ids': 5}}, 'config.tax.collect_tax_ids 5 names'),
])
@pytest.mark.parametrize('label', LABELS)
def test_a_definition_names_no_record_of_this_installation(label, config, says):
    [wrong] = _wrong({label: [{'ida': 'theirs', 'config': config}]})
    assert says in wrong


@pytest.mark.parametrize('config', [
    {'tax': {'collect_tax_ids': True}}, {'widths': {'ours': 5}}, {'tiers': {'first': {'order': 1}}},
    {'show': {'customer': True}}, {'qa_templates': {'Press': {'questions': [{'id': 5, 'answers': [{'id': 6}]}]}}}])
@pytest.mark.parametrize('label', LABELS)
def test_its_figures_flags_and_own_numbering_are_not_ids(label, config):
    assert not _wrong({label: [{'ida': 'theirs', 'config': config}]})
