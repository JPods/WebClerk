"""dt_completed: when a document reached a terminal status, stamped by the server (Q528, Bill 2026-12-23)."""
import pytest

from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.transactions.models import Order
from tests.test_time_billing import hours_order  # noqa: F401
from tests.test_time_entry import steve  # noqa: F401

pytestmark = pytest.mark.django_db


def _status(steve, order, status, **more):
    save_record(Actor(user=steve), {'model_name': 'order', 'id': order.pk, 'status': status, **more})
    order.refresh_from_db()
    return order.dt_completed


def test_completing_a_document_stamps_it_once_and_reopening_clears_it(steve, hours_order):
    assert hours_order.dt_completed == 0
    done = _status(steve, hours_order, 'complete')
    assert done > 0
    assert _status(steve, hours_order, 'complete', attention='Lee') == done     # a later save keeps the first stamp
    assert _status(steve, hours_order, 'released') == 0                         # reopened: not completed


def test_no_payload_sets_dt_completed(steve, hours_order):
    assert _status(steve, hours_order, 'released', dt_completed=1) == 0


def test_a_save_limited_to_status_carries_the_stamp(hours_order):
    hours_order.status = 'canceled'
    hours_order.save(update_fields=['status'])
    assert Order.objects.get(pk=hours_order.pk).dt_completed > 0
