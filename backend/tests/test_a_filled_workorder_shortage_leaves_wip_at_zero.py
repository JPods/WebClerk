"""A receipt that fills a workorder's shortage at another cost leaves nothing in WIP once the workorder is complete
(Bill: every action leaves the books balanced).

10 carts were built from 10 frames that were not on the shelf, short at 5.00: the carts are worth 50. The frames
arrive at 7.00, so they cost 70 and the carts carry 50 of it. The other 20 is the workorder's cost variance, the
account a completed workorder's leftover WIP already goes to. Before this, the 20 stayed in WIP for good and
gl.inventory_vs_layers read 70.00 against 50.00.
"""
import pytest

from tests.test_deficit_fill import _receive, _run
from tests.test_unjournalize_after_a_shortage_was_filled import INVENTORY, VARIANCE, WIP, _built_short, _gl, _inventory_agrees

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]


def _books():
    return _gl(WIP), _gl(INVENTORY), _gl(VARIANCE)


def test_the_workorder_posted_first_and_the_receipt_posts_the_difference_as_variance():
    frame, wo = _built_short()
    _run('journalize', 'workorder', wo.pk)
    assert _books() == (0.0, 0.0, 0.0)
    _run('journalize', 'receipt', _receive(frame, 10, 7.0).pk)
    assert _books() == (0.0, 50.0, 20.0) and _inventory_agrees() == 50.0      # the carts, at what they were built for


def test_the_receipt_posted_first_and_the_workorder_after():
    """The receipt posts the frames' whole cost, 70, for a workorder that is complete; the workorder then posts its
    carts at 50, and what its WIP holds, -50, goes the same way: 20 in all."""
    frame, wo = _built_short()
    _run('journalize', 'receipt', _receive(frame, 10, 7.0).pk)
    assert _books() == (0.0, 0.0, 70.0) and _inventory_agrees() == 0.0
    _run('journalize', 'workorder', wo.pk)
    assert _books() == (0.0, 50.0, 20.0) and _inventory_agrees() == 50.0


@pytest.mark.parametrize('workorder_posted', [True, False])
def test_filled_while_the_workorder_was_not_complete_it_is_cleared_when_it_completes(workorder_posted):
    """A workorder still under way keeps the cost in WIP, where work under way is; the variance it posts once it is
    complete counts what receipts put there for its shortages."""
    frame, wo = _built_short()
    if workorder_posted:
        _run('journalize', 'workorder', wo.pk)
    type(wo).objects.filter(pk=wo.pk).update(status='released')
    _run('journalize', 'receipt', _receive(frame, 10, 7.0).pk)
    assert _gl(WIP) == (20.0 if workorder_posted else 70.0) and _gl(VARIANCE) == 0.0
    type(wo).objects.filter(pk=wo.pk).update(status='complete')
    _run('journalize', 'workorder', wo.pk)
    assert _books() == (0.0, 50.0, 20.0) and _inventory_agrees() == 50.0


def test_a_receipt_unjournalized_and_journalized_again_posts_the_same():
    frame, wo = _built_short()
    _run('journalize', 'workorder', wo.pk)
    receipt = _receive(frame, 10, 7.0)
    _run('journalize', 'receipt', receipt.pk)
    _run('unjournalize', 'receipt', receipt.pk, {'reason': 'wrong period'})
    assert _books() == (0.0, 0.0, 0.0)
    _run('journalize', 'receipt', receipt.pk)
    assert _books() == (0.0, 50.0, 20.0) and _inventory_agrees() == 50.0


@pytest.mark.parametrize('status', ['complete', 'completed', 'closed', ' Closed '])
def test_every_word_for_finished_clears_wip(status):
    """Bill, Q874: "yes, both": a workorder finished as completed or closed posts its WIP variance as one at complete
    does, and a receipt that fills its shortage afterwards posts the difference there too."""
    frame, wo = _built_short()
    type(wo).objects.filter(pk=wo.pk).update(status='released')
    _run('journalize', 'workorder', wo.pk)
    first = _receive(frame, 4, 7.0)
    _run('journalize', 'receipt', first.pk)                # under way: 4 x (7.00 - 5.00) into WIP
    assert _books() == (8.0, 20.0, 0.0)
    type(wo).objects.filter(pk=wo.pk).update(status=status)
    _run('journalize', 'workorder', wo.pk)
    assert _books() == (0.0, 20.0, 8.0)
    _run('journalize', 'receipt', _receive(frame, 6, 7.0).pk)      # finished: the other 6 x 2.00 is variance at once
    assert _books() == (0.0, 50.0, 20.0) and _inventory_agrees() == 50.0
