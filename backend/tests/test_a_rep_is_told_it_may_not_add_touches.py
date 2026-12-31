"""What a rep's screen is told about touches (browser pass m29, defect 38). The touches tab offered "+ add" to a rep
and the server refused it: 403 "Your role may not create touch records." The screen offers + add by the permissions
answer (frontend panelAddFollowsTheRole.test.tsx); this holds that the answer says what the door does."""
import pytest

from apps.orgs.models import OrgBase
from tests.command_roles import login, rep_of, shipped_access  # noqa: F401  (a fixture)

pytestmark = pytest.mark.django_db


def _answer(client):
    got = client.get('/wcapi/_permissions/')
    assert got.status_code == 200, got.content
    body = got.json()
    return (body.get('data') or body)['models']['touch']


def test_the_answer_says_a_rep_neither_views_nor_makes_touches_and_the_door_agrees(shipped_access):  # noqa: F811
    buyer = OrgBase.objects.create(security_level=1, company='Harbor', org_type='customer', is_active=True)
    _rep, client = rep_of(buyer)
    touch = _answer(client)
    assert touch['view'] is False and touch['create'] is False
    refused = client.post('/wcapi/touch/', {}, format='json')
    assert refused.status_code == 403 and refused.json()['error']['code'] == 'create_not_permitted', refused.content


def test_the_answer_says_accounting_makes_touches_and_the_door_agrees(shipped_access):  # noqa: F811
    _person, client = login('accounting')
    touch = _answer(client)
    assert touch['view'] is True and touch['create'] is True
    assert client.post('/wcapi/touch/', {}, format='json').status_code in (200, 201)
