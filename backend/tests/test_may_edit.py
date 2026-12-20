"""A record is read with the answer to "may this person edit it": the form's Edit button (2026-12-20)."""
import pytest

from tests.test_seed_keeps_access import _definition, _shipped

pytestmark = pytest.mark.django_db


def _read(django_user_model, role, record, model, **person):
    from rest_framework.test import APIClient
    user = django_user_model.objects.create_user(email=f'{role}@example.fake', password=None, role=role, **person)
    client = APIClient()
    client.force_authenticate(user=user)
    body = client.get(f'/wcapi/{model}/{record.pk}/').json()['data']
    assert body['record'] is not None
    return body['may_edit']


def test_the_read_says_whether_this_person_may_edit(django_user_model):
    from apps.core.models import Action
    _definition('action', _shipped('action'))
    record = Action.objects.create(action={'en': 'Count the shelf'}, security_level=1)
    assert _read(django_user_model, 'sales', record, 'action', security_level=1) is True
    config = _shipped('action')
    config['access']['roles']['warehouse'].update(edit=[], create=False)
    config['access']['roles']['support']['edit_scope'] = {'contact_id': '$user.contact_id'}
    _definition('action', config)
    assert _read(django_user_model, 'warehouse', record, 'action', security_level=1) is False
    assert _read(django_user_model, 'support', record, 'action', security_level=1) is False, 'not a row of theirs'
