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


STAFF_ONLY = ('kanban: the people to assign',)      # a portal login assigns nobody; its page does not ask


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
