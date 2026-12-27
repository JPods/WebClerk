"""An item's free specifications: config.specs (Q687). A spec's value is data, and nothing in it is an id."""
import uuid

import pytest

from apps.core.services.row_refusals import RowsRefused, refuse_rows, refuse_undeclared
from apps.core.services.save_envelope import validate_envelope
from apps.products.models import Item

SPECS = [{'name': 'voltage', 'value': 240, 'unit': 'V', 'document_ida': 'DS-100', 'note': 'at the motor'},
         {'name': 'mass', 'value': 1.5, 'unit': 'kg', 'url': 'https://example.com/sheet'},
         {'name': 'finish', 'value': '240'}, {'name': 'voltage', 'value': 480}]


def _row(specs):
    return {'products.Item': [{'uuid': str(uuid.uuid4()), 'ida': 'SPEC-1', 'config': {'specs': specs}}]}


def _wrong(specs):
    return '; '.join(v['message'] for v in validate_envelope(Item(config={'specs': specs}), 'item'))


@pytest.mark.django_db
@pytest.mark.parametrize('keeps_ids', [True, False])
def test_specs_come_in_a_file_with_their_numbers(keeps_ids):
    refuse_rows(_row(SPECS), ['products.Item'], keeps_ids=keeps_ids)
    refuse_undeclared(_row(SPECS))


@pytest.mark.django_db
@pytest.mark.parametrize('more', [{'document_id': 7}, {'id': 7}, {'customer_id': 7}, {'item': 7}, {'document_ida': 7},
                                  {'value': {'document_id': 7}}])
def test_a_records_number_under_specs_is_refused(more):
    spec = {'name': 'voltage', 'value': 240, **more}
    with pytest.raises(RowsRefused):
        refuse_rows(_row([spec]), ['products.Item'], keeps_ids=True)
    assert _wrong([spec])


@pytest.mark.parametrize('spec, says', [
    ({'name': 'v', 'value': 1, 'colour': 'red'}, 'a spec takes name, value, unit, document_ida, url, note; not colour'),
    ({'name': 'v', 'value': 1, 'url': 'javascript:x'}, 'starts with https://'),
    ({'name': 'v', 'value': True}, 'valid'), ({'name': 'v'}, 'required'), ({'name': '', 'value': 1}, 'at least 1'), ('text', '')])
def test_a_spec_that_is_none_is_refused_in_words(spec, says):
    assert says in _wrong([spec]) and _wrong([spec])


@pytest.mark.django_db
def test_a_person_saves_specs_and_is_told_what_a_spec_takes():
    from tests.test_login_address_guard import _as, _boss
    item, admin = Item.objects.create(ida='SPEC-2'), _as(_boss())
    saved = admin.put(f'/wcapi/item/{item.pk}/', {'config': {'specs': SPECS}}, format='json')
    assert saved.status_code == 200, saved.content
    stored = Item.objects.get(pk=item.pk).config['specs']
    assert [(s['name'], s['value']) for s in stored] == [(s['name'], s['value']) for s in SPECS]
    refused = admin.put(f'/wcapi/item/{item.pk}/', {'config': {'specs': [{'name': 'v', 'value': 1, 'colour': 'red'}]}}, format='json')
    assert refused.status_code == 400 and 'a spec takes name, value' in str(refused.content), refused.content
