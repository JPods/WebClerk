"""What a rep's pages are told so that they do not ask for what the server refuses (browser pass m21, defect 17).

A rep's every page logged three refused requests: the agents' messages (403 role_required), the terms record by its
ida (400) and the newest open project (400). None is the rep's to read. The pages now ask the server's own answer
first: /wcapi/_permissions/ says which models a login views, and a lookup or a list of choices reads only those
(frontend useMayView; LookupWidget.mayView.test.tsx, portalAsksNothingRefused.test.tsx). This pins the two halves
together: what the server refuses a rep, its permissions answer says the rep does not view.

Projects left that list on 2026-12-30 (Bill, Q893; core 0133): a rep reads the projects that list them, so the server
answers a rep's project reads and the permissions answer says the rep views projects. The pages follow the answer, so
they ask again: the action list's newest open project (useDataBrowser), the contact picker's open projects
(ContactSelectWidget), and Kanban and Gantt (tests/test_a_reps_kanban_and_gantt_open.py). Terms and the agents'
messages stay refused, and stay unasked.
"""
import pytest

from apps.orgs.models import Customer
from tests.command_roles import rep_of, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def rep(shipped_access):  # noqa: F811
    return rep_of(Customer.objects.create(company='ZZ M24 Repped', security_level=1))[1]


def test_the_terms_and_the_agents_messages_are_refused_to_a_rep(rep):
    assert rep.get('/wcapi/term/', {'ida': 'N30', 'limit': 1}).status_code == 400
    inbox = rep.post('/wcapi/_manage/', {'action': 'check_agent_inbox', 'params': {'agent': 'alice', 'unread_only': True}},
                     format='json')
    assert inbox.status_code == 403 and inbox.json()['error']['code'] == 'role_required'


@pytest.mark.parametrize('asked', [
    {'status__in': 'open,in-progress', 'order_by': '-dt_modified', 'limit': 1},     # useDataBrowser: who an action is assigned to
    {'status__in': 'open,in-progress', 'limit': 5},                                 # ContactSelectWidget: the open projects' people
])
def test_a_reps_project_reads_are_answered_with_the_projects_that_list_the_rep_and_no_other(rep, asked):
    from apps.transactions.models.project import Project
    Project.objects.create(name='ZZ M28 not the rep\'s', status='open', security_level=1)
    answer = rep.get('/wcapi/project/', asked)
    assert answer.status_code == 200, answer.content
    body = answer.json()
    listed = (body.get('data') or body).get('results', [])
    assert 'ZZ M28 not the rep\'s' not in [p.get('name') for p in listed]


def test_the_permissions_answer_says_a_rep_views_projects_and_not_terms(rep):
    answer = rep.get('/wcapi/_permissions/')
    assert answer.status_code == 200, answer.content
    models = answer.json()['data']['models'] if 'data' in answer.json() else answer.json()['models']
    assert models['term']['view'] is False
    project = models['project']
    assert project['view'] is True and not project['edit'] and not project['create'] and not project['delete']
    assert models['quote']['view'] is True and models['customer']['view'] is True      # and what it does view, it does
