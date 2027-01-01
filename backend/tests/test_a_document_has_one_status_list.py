"""One status list for each model, and canceled is on it for every document (walk-through list, 2026-12-29).

A model's definition (Setting wc:model) held two lists of statuses: ``config.selectlists.status`` and
``config.behaviors.status.options``. The first is the one the door checks (select_lists.lists) and every screen
shows (frontend fieldBehaviorsOf lays it over the behavior). The second was a copy left from before readme 105,
which no code writes (field_behaviors gives a select no options) and nothing reads while the first has an entry; the
two had drifted, so a reader of the definition saw canceled on an invoice in one list and not in the other.

The owner's rule speaks of canceling (Q849), the server takes void, delete and canceled as the three ways a document
is ended (validate_status.GONE), and a receipt and a payment offered only void and delete."""
import copy
import json
from pathlib import Path

import pytest

from apps.core.models import Setting
from apps.core.services import definition, select_lists
from apps.transactions.services.validate_status import GONE

BACKEND = Path(__file__).resolve().parents[1]
PACKAGES = ('init-bundle.json', 'demo-bundle.json', 'settings-bundle.json', '../settings-bundle.json')
DOCUMENTS = ('quote', 'order', 'invoice', 'purchase', 'receipt', 'cash')


def _definitions(name):
    return {s['parent_model']: s for s in json.loads((BACKEND / name).read_text())['settings']
            if s.get('purpose') == 'wc:model'}


@pytest.mark.parametrize('name', PACKAGES)
def test_no_shipped_definition_holds_a_second_status_list(name):
    second = [model for model, s in _definitions(name).items()
              if ((s['config'].get('selectlists') or {}).get('status'))
              and 'options' in ((s['config'].get('behaviors') or {}).get('status') or {})]
    assert second == []


@pytest.mark.parametrize('name', PACKAGES)
def test_every_document_lists_each_way_it_is_ended_once(name):
    found = _definitions(name)
    present = [kind for kind in DOCUMENTS if kind in found]
    # The older settings package at the top of the repository has no quote definition; the three shipped ones have all.
    assert present == list(DOCUMENTS) or name.startswith('..'), present
    for kind in present:
        listed = [o['value'] for o in found[kind]['config']['selectlists']['status']]
        assert listed.count('canceled') == 1, kind
        if not name.startswith('..'):       # the older package's order list has no delete; not changed here
            assert {word: listed.count(word) for word in GONE} == {word: 1 for word in GONE}, kind


def test_the_code_gives_a_select_no_list_of_its_own():
    from apps.core.services.field_behaviors import get_field_behaviors
    for kind in DOCUMENTS:
        assert 'options' not in get_field_behaviors(kind)['status'], kind


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['cash', 'receipt'])
def test_canceled_is_a_listed_status_on_an_installation_from_the_package(kind):
    shipped = _definitions('init-bundle.json')[kind]
    Setting.objects.filter(purpose='wc:model', parent_model=kind).delete()
    Setting.authorized_create(name=shipped['name'], parent_model=kind, purpose='wc:model', scope='system',
                              config=copy.deepcopy(shipped['config']))
    definition.clear()
    try:
        assert select_lists.unlisted(kind, {'status': 'canceled'}) == {}
        assert select_lists.label(kind, 'status', 'canceled') == 'canceled'
    finally:
        definition.clear()


@pytest.mark.parametrize('name', PACKAGES)
def test_no_shipped_list_offers_a_value_twice(name):
    """A project, a touch and a workorder offered Complete and complete, both stored as complete (live test 2026-12-31)."""
    twice = {}
    for model, setting in _definitions(name).items():
        for field, options in (setting['config'].get('selectlists') or {}).items():
            values = [str(o.get('value') if isinstance(o, dict) else o).lower() for o in options or []]
            repeated = sorted({v for v in values if values.count(v) > 1})
            if repeated:
                twice[f'{model}.{field}'] = repeated
    assert twice == {}
