"""A /wcapi/_manage/ action asked for without a parameter it needs answers 400 and names the parameter.

Browser pass 2026-12-30, defect 3: a report run from an open record sent no ``ids`` and the answer was 500
"action 'email_documents' failed: 'ids'", the bare key of a KeyError.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact

pytestmark = pytest.mark.django_db


@pytest.fixture
def ann():
    client = APIClient()
    client.force_authenticate(user=Contact.objects.create(email='ann@staff.test', role='admin', is_staff=True, name_first='Ann'))
    return client


def _ask(client, action, params):
    return client.post('/wcapi/_manage/', {'action': action, 'params': params}, format='json')


@pytest.mark.parametrize('params, lacks', [({'model': 'invoice'}, 'ids'), ({'ids': [1]}, 'model'), ({}, 'model')])
def test_email_documents_without_a_parameter_is_a_400_that_names_it(ann, params, lacks):
    answer = _ask(ann, 'email_documents', params)
    assert answer.status_code == 400, answer.content
    body = answer.json()
    assert body['error'] == {'code': 'missing_param', 'details': {'action': 'email_documents', 'param': lacks}}
    assert body['message'] == f"'email_documents' needs the parameter '{lacks}', and the request did not send it."


def test_the_adjustment_list_without_items_says_to_select_them(ann):
    answer = _ask(ann, 'inventory_adjustment_list', {})
    assert answer.status_code == 400 and answer.json()['error']['code'] == 'items_required'


def test_parameters_that_are_not_an_object_are_a_400(ann):
    answer = _ask(ann, 'email_documents', ['invoice', 1])
    assert answer.status_code == 400 and answer.json()['error']['code'] == 'invalid_params'


def test_a_key_missing_inside_the_work_is_still_a_failure_of_the_server(ann, monkeypatch):
    """Only a parameter the request left out is the caller's: a KeyError from the work itself is not."""
    from apps.core.views import manage_view
    monkeypatch.setitem(manage_view._ACTION_DISPATCH, 'email_documents', lambda p: {}['inside'])
    assert _ask(ann, 'email_documents', {'model': 'invoice', 'ids': [1]}).status_code == 500
