"""A rep's side menu keeps Kanban and Gantt (Bill, 2026-12-30, Q888 as revised: "keep Kanban and Gantt also"), and a
vendor's and a manufacturer's portal menu has them, so the reads those two pages make must answer each of them, not
refuse: a menu entry that opens a refused page is a dead entry. The project reads were refused to a rep and a
manufacturer (no access to project as shipped) until Bill, 2026-12-30: "Reps, vendors, manufacturers should only see
Projects and actions where they are listed in refs.links... These can display in Kanban and Gantt."
Which rows each then gets: test_collaborators_see_what_lists_them.py.

The reads are the pages' own (frontend/src/apps/utils/kanban/KanbanBoardPage.tsx, gantt/useGanttData.ts).
"""
import pytest

from tests.command_roles import login, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db

READS = {
    'kanban: the projects': ('/wcapi/project/', {'is_active': 'true', 'limit': 500}),
    'kanban: the cards': ('/wcapi/action/', {}),
    'kanban: the people to assign': ('/wcapi/contact/', {'is_staff': 'true', 'is_active': 'true', 'limit': 200}),
    'kanban: who the open projects name': ('/wcapi/project/', {'status__in': 'open,in-progress', 'fields': 'prefs', 'limit': 10}),
    'gantt: the projects': ('/wcapi/project/', {'is_active': 'true', 'limit': 500}),
    'gantt: a project\'s actions': ('/wcapi/action/', {'project_id': 1, 'is_active': 'true', 'limit': 500}),
}


#: A portal login assigns nobody, and its page does not ask (KanbanBoardPage, defect 34): asked, it was refused
#: (400 field_not_viewable), which the browser walk of 2026-12-31 would have shown on a vendor's board.
STAFF_ONLY = ('kanban: the people to assign',)

#: What else a vendor's or a manufacturer's Kanban and Gantt ask as they open, and a card's window when a card is
#: clicked (routes/PrivateRoute CollaboratorPage, gantt/GanttProjectSelector, components/common/DynamicDetail).
#: {id} is a project, or an Action, that lists the login.
ALSO_ASKED = {
    'the page: what the company publishes to the role': ('/wcapi/_bootstrap/', {}),
    'gantt: the login\'s own chart settings': ('/wcapi/me/', {}),
    'gantt: the chosen project': ('/wcapi/project/{id}/', {}),
    'a card: the Action': ('/wcapi/action/{id}/', {}),
    'a card: the names of the models': ('/wcapi/_model_list/', {}),
    'a card: the Action definition (answers none to a portal login; the window has a layout of its own)':
        ('/wcapi/setting/', {'parent_model': 'action', 'purpose': 'wc:model', 'limit': 1}),
    'a card: the open projects it may be moved to': ('/wcapi/project/', {'status__in': 'open,in-progress', 'limit': 5}),
}

#: What a staff login's card also asks, a portal login is refused, and so its card does not ask (the frontend tests
#: DynamicDetailPortalAsks and KanbanPortalAsks hold the pages to that).
NOT_ASKED_BY_A_PORTAL_LOGIN = {
    'a card: its form report': ('/wcapi/report/', {'target_model': 'action', 'output_type': 'screen', 'category': 'form',
                                                   'is_active': 'true', 'limit': 1}),
    'a card: the people to assign': READS['kanban: the people to assign'],
    'a card: the time clocked on the Action': ('/wcapi/time_entry/', {'action_id': 1, 'source': 'clock',
                                                                      'ordering': '-dt_begin', 'limit': 500}),
}


@pytest.mark.parametrize('role', ['rep', 'vendor', 'manufacturer'])
@pytest.mark.parametrize('read', READS)
def test_each_read_the_page_makes_answers_a_collaborator(shipped_access, read, role):  # noqa: F811
    client = login(role)[1]
    path, params = READS[read]
    answer = client.get(path, params)
    if role != 'rep' and read in STAFF_ONLY:
        assert answer.status_code in (200, 400, 403), answer.content[:300]
        return
    assert answer.status_code == 200, answer.content[:300]


@pytest.mark.parametrize('role', ['vendor', 'manufacturer'])
@pytest.mark.parametrize('read', ALSO_ASKED)
def test_nothing_a_portal_collaborators_pages_ask_is_refused(shipped_access, read, role):  # noqa: F811
    from apps.core.models import Action
    from apps.transactions.models.project import Project
    person, client = login(role)
    listed = {'refs': {'links': {'contact': [{'id': person.pk}]}}, 'security_level': 1}
    ids = {'project': Project.objects.create(name='Lists the login', **listed).pk,
           'action': Action.objects.create(action={'en': 'Lists the login'}, status='open', **listed).pk}
    path, params = ALSO_ASKED[read]
    answer = client.get(path.format(id=ids['project' if '/project/' in path else 'action']), params)
    assert answer.status_code == 200, (answer.status_code, answer.content[:300])


@pytest.mark.parametrize('role', ['vendor', 'manufacturer'])
@pytest.mark.parametrize('read', NOT_ASKED_BY_A_PORTAL_LOGIN)
def test_what_a_portal_login_is_refused_is_what_its_pages_leave_out(shipped_access, read, role):  # noqa: F811
    """Should one of these come to answer a portal login, its guard in the page may go."""
    path, params = NOT_ASKED_BY_A_PORTAL_LOGIN[read]
    answer = login(role)[1].get(path, params)
    assert answer.status_code == 400 and answer.json()['error']['code'] == 'field_not_viewable', answer.content[:300]
