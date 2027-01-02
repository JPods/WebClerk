"""GET /wcapi/_model_json/: a model's JSON fields as their Pydantic classes describe them, for the
JSON page's model view and the databrowser's schema popup. Staff only; it reads no record."""
import pytest
from django.db.models import JSONField
from rest_framework.test import APIClient

from apps.core.constants.model_registry import MODEL_REGISTRY
from apps.core.models import Contact
from apps.core.services import field_leaves as fl

pytestmark = pytest.mark.django_db
URL = '/wcapi/_model_json/'


def _client(role, **extra):
    client = APIClient()
    client.force_authenticate(Contact.objects.create(email=f'{role}@json.test', role=role, **extra))
    return client


def _data(client, **params):
    response = client.get(URL, params)
    assert response.status_code == 200, response.content
    return response.json()['data']


def test_staff_read_the_defaults_and_the_schema_of_each_json_field():
    found = _data(_client('admin'), model='invoice')
    totals = fl.schema_for('invoice', 'totals')
    assert found['example']['totals'] == totals().model_dump(mode='json', by_alias=True)
    assert found['schema']['totals'] == totals.model_json_schema()
    assert found['model'] == 'invoice'
    assert 'status' in {c['name'] for c in found['columns']}
    assert not {c['name'] for c in found['columns']} & set(found['schema'])


@pytest.mark.parametrize('role', ['customer', 'vendor'])
def test_a_portal_login_is_refused(role):
    response = _client(role).get(URL, {'model': 'invoice'})
    assert response.status_code == 403
    assert 'example' not in response.content.decode()


def test_a_signed_out_visitor_is_refused():
    for params in ({}, {'model': 'invoice'}):
        assert APIClient().get(URL, params).status_code in (401, 403)


@pytest.mark.parametrize('name', ['no_such_model', ''])
def test_an_unknown_model_is_named_in_the_refusal(name):
    response = _client('admin').get(URL, {'model': name})
    assert response.status_code == 404
    assert f'"{name}"' in response.json()['message']


def test_a_model_the_role_may_not_view_is_answered_as_unknown():
    def listed(client):
        return set(client.get('/wcapi/_model_list/').json()['data']['model_names'])
    rep = _client('rep')
    hidden = sorted(listed(_client('admin')) - listed(rep))
    assert hidden, 'the test needs a model a rep may not view'
    response = rep.get(URL, {'model': hidden[0]})
    assert response.status_code == 404
    assert response.json()['error']['code'] == 'unknown_model'


def test_json_fields_the_role_may_not_view_are_counted_and_not_named():
    client = _client('rep')
    found = _data(client, model='setting')
    whole = fl.model_json('setting')
    assert found['withheld'] == len(whole['schema']) - len(found['schema']) > 0
    assert set(found['example']) == set(found['schema'])
    assert set(found['help']) <= set(found['schema']) | set(found['undefined'])
    assert not (set(whole['schema']) - set(found['schema'])) & set(found['help'])
    assert _data(_client('admin'), model='setting')['withheld'] == 0


def test_a_json_field_with_no_definition_is_named_and_not_described():
    found = _data(_client('admin'), model='invoice')
    assert fl.schema_for('invoice', 'events') is None
    assert 'events' in found['undefined']
    assert 'events' not in found['example'] and 'events' not in found['schema']


def test_a_list_field_is_an_array_of_its_class():
    client = _client('admin')
    for model, field in (('action', 'assigned_to'), ('customer', 'contacts'), ('package', 'events')):
        found = _data(client, model=model)
        assert found['example'][field] == [], (model, field)
        assert found['schema'][field]['type'] == 'array', (model, field)


def test_a_field_is_named_as_it_is_stored():
    """setting.paths.schema, not the class's own schema_."""
    paths = _data(_client('admin'), model='setting')['example']['paths']
    assert 'schema' in paths and 'schema_' not in paths


def test_every_model_in_the_registry_answers_and_no_json_field_is_left_out():
    client = _client('admin', is_superuser=True)
    for name, meta in MODEL_REGISTRY.items():
        found = _data(client, model=name)
        stored = {f.name for f in meta.import_model()._meta.concrete_fields if isinstance(f, JSONField)}
        assert set(found['schema']) | set(found['undefined']) == stored, name
        assert set(found['schema']) == set(found['example']), name


@pytest.mark.parametrize('model', ['order', 'setting', 'contact'])
def test_the_record_search_finds_a_record_by_its_id_and_by_its_ida(model):
    """The JSON page's record chooser asks by id__in for a typed number and by keyword for its words."""
    Model = MODEL_REGISTRY[model].import_model()
    client = _client('admin', is_staff=True)
    record = Model(ida='ZQ-4471-x')
    record._setting_create_authorized = True            # a setting is made only on purpose
    record.save()
    for params in ({'id__in': record.pk, 'limit': 1}, {'keyword': '4471'}, {'keyword': 'ZQ-4471-x'}):
        response = client.get(f'/wcapi/{model}/', params)
        assert response.status_code == 200, response.content
        assert [r['id'] for r in response.json()['data']['results']] == [record.pk], params
