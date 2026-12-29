"""Cash waiting for its GL entry: one its status keeps out of the GL waits for nothing, by the one list every poster
reads (journal_blocks, Bill, Q823); a planned one posts, so it waits (Q826)."""
import pytest

from apps.accounts.services.cash_conversion import _stage_cash_to_gl
from apps.core.services.verbs import run_command
from apps.transactions.services import journal_blocks
from tests.test_what_keeps_a_document_out_of_the_gl import _document, admin  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


def test_only_cash_that_can_post_is_stalled(admin):  # noqa: F811
    for block in journal_blocks.for_kind('cash'):
        _document('cash', block['status'])
    assert _stage_cash_to_gl(None, None)['count_in_stage'] == 0
    for status in ('', None, 'released', 'complete', 'planned'):
        _document('cash', status)
    stage = _stage_cash_to_gl(None, None)
    assert (stage['count_in_stage'], stage['value_stalled'], stage['count_completed']) == (5, 125.0, 0)
    run_command(admin, 'journalize', 'cash', _document('cash', 'released').pk, {})
    stage = _stage_cash_to_gl(None, None)
    assert (stage['count_in_stage'], stage['count_completed']) == (5, 1)
