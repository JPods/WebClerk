"""_model_detail names the columns the caller's role may view, not the model's (D1-05).

It answered any login, a self-registered customer included, with every column name and type of
any model. Names are what a list filter needs, so the answer is cut to the role's view list:
the same list the read channel projects records with.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services.door import Actor
from apps.core.services.role_filter import get_allowed_fields
from apps.core.utils.registry import resolve

pytestmark = pytest.mark.django_db


def _login(role):
    user = Contact.objects.create(email=f'{role}-detail@example.com', role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    return user, client


def _names(client, model):
    response = client.get('/wcapi/_model_detail/', {'model_name': model})
    assert response.status_code == 200, response.content
    return {f['name'] for f in response.json()['data']['model']['fields']}


def test_an_admin_is_told_every_column_a_record_can_show():
    """Every plain column; a JSON column only when a leaf in it is served (order.events is not)."""
    from django.db.models import JSONField
    _user, client = _login('admin')
    plain = {f.name for f in resolve('order')._meta.fields if not isinstance(f, JSONField)}
    names = _names(client, 'order')
    assert names >= plain and 'config' in names


def test_a_customer_is_told_only_the_columns_their_view_list_reaches():
    user, client = _login('customer')
    allowed = set(get_allowed_fields(Actor(user=user, kind='user'), 'order', mode='view'))
    assert allowed, 'the install defaults give a customer a view list on order'
    names = _names(client, 'order')
    every = {f.name for f in resolve('order')._meta.fields}
    assert names and names < every
    for name in names:
        assert name in allowed or any(a.startswith(name + '.') for a in allowed), name
    assert 'id' in names


@pytest.mark.parametrize('model', ['connection', 'gl_account'])
def test_a_role_with_no_view_list_on_a_model_is_told_no_names(model):
    _user, client = _login('customer')
    assert _names(client, model) == set()
