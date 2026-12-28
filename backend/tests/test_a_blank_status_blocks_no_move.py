"""No missing status value blocks a work flow (Bill, Q823): a document with none moves as a new one does, and a
word of the company's own refuses nothing. Only a status that says the document ended does."""
import pytest

from tests.test_what_keeps_a_document_out_of_the_gl import _document

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]

def test_a_blank_or_unlisted_status_never_refuses_a_move():
    from apps.transactions.services.validate_status import may_move, validate_transition
    for status in ('', None, 'a word of our own'):
        doc = _document('invoice', status)
        assert may_move('invoice', status, 'released'), status
        assert not any('Unknown' in e for e in validate_transition(doc, 'released', 'invoice').errors), status
    for ended in ('void', 'canceled'):
        assert not may_move('invoice', ended, 'released')
