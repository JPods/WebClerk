"""A rep's side menu keeps Kanban and Gantt (Bill, 2026-12-30, Q888 as revised: "keep Kanban and Gantt also"), so the
reads those two pages make must answer a rep, not refuse it: a menu entry that opens a refused page is a dead entry.
The reads of actions and contacts answer. The reads of projects do not yet (REFUSED_TODAY).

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


#: As shipped a rep has no access to project at all (init-bundle.json: the project model's access names no rep), so
#: the project reads are refused: 400 field_not_viewable on is_active and on status__in. Kanban then says "Unable to
#: load project list." above the rep's own cards, and Gantt, which is drawn from projects, has nothing to draw. Whether
#: a rep reads projects, and which, is the owner's to say (reported with fix/m25). These fail the day it is granted.
REFUSED_TODAY = ('kanban: the projects', 'kanban: who the open projects name', 'gantt: the projects')


@pytest.mark.parametrize('read', [
    pytest.param(r, marks=pytest.mark.xfail(strict=True, reason='a rep has no access to project as shipped'))
    if r in REFUSED_TODAY else r for r in READS])
def test_each_read_the_page_makes_answers_a_rep(shipped_access, read):  # noqa: F811
    client = login('rep')[1]
    path, params = READS[read]
    answer = client.get(path, params)
    assert answer.status_code == 200, answer.content[:300]
