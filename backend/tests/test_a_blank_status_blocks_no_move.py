"""No missing or ordinary status blocks a work flow (Bill, Q823, Q831: "Only special values ... should exclude them"): a
document with none, or with a word of the company's own, moves as a new one does. One that ended does not."""
import pytest

from apps.transactions.services.validate_status import may_move, validate_transition
from tests.test_what_keeps_a_document_out_of_the_gl import _document

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


@pytest.mark.parametrize('status', ['', None, '  ', 'new', 'open', 'approved', 'a word of our own'])
@pytest.mark.parametrize('kind', ['invoice', 'cash', 'workorder'])
def test_a_missing_or_ordinary_status_refuses_no_move(kind, status):
    result = validate_transition(_document(kind, status), kind, 'released')
    assert result.can_proceed and not result.errors
    assert may_move('order', status, 'released')


@pytest.mark.parametrize('status', ['void', 'canceled', 'paid', 'closed', 'delete'])
def test_an_invoice_that_ended_is_not_released(status):
    result = validate_transition(_document('invoice', status), 'invoice', 'released')
    assert not result.can_proceed and status in result.errors[0]


@pytest.mark.parametrize('status', ['rejected', 'closed', 'complete', 'canceled', 'void', 'delete', 'converted', 'split',
                                    'partial', 'in-progress'])
def test_an_order_that_ended_or_is_under_way_is_not_released(status):
    assert not may_move('order', status, 'released')
