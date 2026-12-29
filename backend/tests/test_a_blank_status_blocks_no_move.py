"""No missing status value blocks a work flow (Bill, Q823): a document with none moves as a new one does. The ruling is
of a missing status only: one that is there and that the lifecycle does not list is refused, as before it."""
import pytest

from apps.transactions.services.validate_status import may_move, validate_transition
from tests.test_what_keeps_a_document_out_of_the_gl import _document

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.mark.parametrize('status', ['', None])
@pytest.mark.parametrize('kind', ['invoice', 'cash', 'workorder'])
def test_a_missing_status_refuses_no_move(kind, status):
    result = validate_transition(_document(kind, status), kind, 'released')
    assert result.can_proceed and not result.errors
    assert may_move('order', status, 'released')
