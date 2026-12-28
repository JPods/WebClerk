"""S2-112, Q810c (Bill, 2026-12-28): a field change is approved by an admin or a superuser, and the model's
definition is saved through the door: a new version, checked, with the approver in the Log."""
import pytest
from django.utils.crypto import get_random_string
from rest_framework.test import APIClient

from apps.core.models import Action, Setting
from apps.core.models.log import Log
from apps.core.services.door import Actor
from apps.core.services.save import save_record

pytestmark = pytest.mark.django_db


def _person(django_user_model, **is_a):
    return django_user_model.objects.create_user(
        email=f'{get_random_string(8).lower()}@example.fake', password=get_random_string(20),
        **{'role': 'admin', 'is_staff': True, **is_a})


def _definition():
    return Setting.objects.get(purpose='wc:model', parent_model='order')


def _asked(person, **request):
    """The Action a request for a field change makes (field_change_requests.request_field_change)."""
    asked = {'model': 'order', 'field': 'status', 'change_type': 'select', 'values_source': 'static',
             'options': ['new', 'done'], 'requested_by': person.pk, **request}
    return save_record(Actor.system(source='field_change'), {
        'status': 'open', 'action': {'en': 'Field change'}, 'contact_id': person.pk,
        'metadata': {'field_change_request': asked, 'approved': False}}, model_key='action').obj.pk


def _approve(person, action_id, **more):
    client = APIClient()
    client.force_authenticate(person)
    return client.post('/wcapi/_manage/', {'action': 'approve_field_change',
                                           'params': {'action_id': action_id, **more}}, format='json')


@pytest.mark.parametrize('who', [{}, {'is_superuser': True, 'role': 'sales'}])
def test_an_admin_or_a_superuser_approves_through_the_door(django_user_model, who):
    asker, approver = _person(django_user_model, role='sales'), _person(django_user_model, **who)
    before, action_id = _definition(), _asked(asker)
    r = _approve(approver, action_id, contact_id=asker.pk)     # the login approves, whoever the caller names
    assert r.status_code == 200, r.content
    after = _definition()
    assert after.version > before.version             # so a form opened before it is refused
    made = after.config['behaviors']['status']
    assert made['type'] == 'select' and made['options'] == ['new', 'done']
    assert {k: v for k, v in after.config.items() if k != 'behaviors'} == \
        {k: v for k, v in before.config.items() if k != 'behaviors'}
    done = Action.objects.get(pk=action_id)
    assert done.status == 'complete' and done.metadata['approved_by'] == approver.pk
    entry = Log.objects.filter(purpose='audit', action='field_change_approved').latest('id')
    assert entry.user_id == approver.pk and entry.record_id == after.pk
    assert _approve(approver, action_id).status_code == 409


@pytest.mark.parametrize('role', ['sales', 'accounting', 'rep'])
def test_no_other_role_approves(django_user_model, role):
    person = _person(django_user_model, role=role)
    before, action_id = _definition(), _asked(person)
    assert _approve(person, action_id).status_code == 403
    assert _definition().version == before.version and not Action.objects.get(pk=action_id).metadata['approved']


@pytest.mark.parametrize('request_', [
    {'field': 'no_such_field'}, {'change_type': 'script'}, {'options': None}, {'values_source': 'sql'},
    {'change_type': 'lookup', 'query_model': 'contact', 'query_field': 'no_such_field'}])
def test_a_request_that_names_nothing_real_changes_nothing(django_user_model, request_):
    admin = _person(django_user_model)
    before, action_id = _definition(), _asked(admin, **request_)
    r = _approve(admin, action_id)
    assert r.status_code == 400 and 'Nothing was changed' in r.json()['message'], r.content
    assert _definition().version == before.version and not Action.objects.get(pk=action_id).metadata['approved']
