"""What a rep's pages are told so that they do not ask for what the server refuses (browser pass m21, defect 17).

A rep's every page logged three refused requests: the agents' messages (403 role_required), the terms record by its
ida (400) and the newest open project (400). None is the rep's to read. The pages now ask the server's own answer
first: /wcapi/_permissions/ says which models a login views, and a lookup or a list of choices reads only those
(frontend useMayView; LookupWidget.mayView.test.tsx, portalAsksNothingRefused.test.tsx). This pins the two halves
together: what the server refuses a rep, its permissions answer says the rep does not view.
"""
import pytest

from apps.orgs.models import Customer
from tests.command_roles import rep_of, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def rep(shipped_access):  # noqa: F811
    return rep_of(Customer.objects.create(company='ZZ M24 Repped', security_level=1))[1]


def test_the_three_requests_are_refused_to_a_rep(rep):
    assert rep.get('/wcapi/term/', {'ida': 'N30', 'limit': 1}).status_code == 400
    assert rep.get('/wcapi/project/', {'status__in': 'open,in-progress', 'order_by': '-dt_modified', 'limit': 1}).status_code == 400
    inbox = rep.post('/wcapi/_manage/', {'action': 'check_agent_inbox', 'params': {'agent': 'alice', 'unread_only': True}},
                     format='json')
    assert inbox.status_code == 403 and inbox.json()['error']['code'] == 'role_required'


def test_the_permissions_answer_says_a_rep_views_neither_model(rep):
    answer = rep.get('/wcapi/_permissions/')
    assert answer.status_code == 200, answer.content
    models = answer.json()['data']['models'] if 'data' in answer.json() else answer.json()['models']
    assert models['term']['view'] is False and models['project']['view'] is False
    assert models['quote']['view'] is True and models['customer']['view'] is True      # and what it does view, it does
