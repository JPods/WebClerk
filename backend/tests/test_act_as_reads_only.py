"""Act-as is for reading (security audit M7, Bill 2026-11-29).

An agent login may send X-WC-Act-As to see what another role sees. It applied to writes too, so
an agent wrote as admin, logged only as an INFO console line. Now a write that asks to act as
another role is refused with why; the agent writes as itself. Nothing sends act-as today.
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from tests.helpers.agents import mark

pytestmark = pytest.mark.django_db


def _agent():
    """A real access token: act-as is resolved by the JWT authentication class, which
    force_authenticate would skip."""
    from rest_framework_simplejwt.tokens import RefreshToken
    agent = Contact.objects.create(email='agent-act@example.com', role='agent', is_staff=True, config=mark('alice'))
    token = RefreshToken.for_user(agent).access_token
    token['role'] = 'agent'
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
    return client


def test_the_rule_itself():
    from rest_framework.exceptions import PermissionDenied
    from apps.core.services import access
    agent = Contact.objects.create(email='agent-rule@example.com', role='agent', config=mark('alice'))
    assert access.act_as_role(agent, {access.ACT_AS_HEADER: 'sales', 'REQUEST_METHOD': 'GET'}) == 'sales'
    for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        with pytest.raises(PermissionDenied, match='act-as is for reading'):
            access.act_as_role(agent, {access.ACT_AS_HEADER: 'sales', 'REQUEST_METHOD': method})


def test_an_agent_reads_as_another_role():
    response = _agent().get('/wcapi/contact/', {'limit': 1}, HTTP_X_WC_ACT_AS='sales')
    assert response.status_code == 200, response.content


@pytest.mark.parametrize('method', ['post', 'put', 'patch', 'delete'])
def test_an_agent_does_not_write_as_another_role(method):
    target = Contact.objects.create(email='someone@example.com', role='customer')
    client = _agent()
    path = '/wcapi/contact/' if method == 'post' else f'/wcapi/contact/{target.pk}/'
    response = getattr(client, method)(path, {'name_first': 'X', 'version': target.version}, format='json',
                                       HTTP_X_WC_ACT_AS='admin')
    assert response.status_code == 403, response.content
    assert 'act-as is for reading' in str(response.content)
    target.refresh_from_db()
    assert target.name_first != 'X'
