"""An order that has ended, by any word that ends one, has nothing shipping: its open packages are void (packages.void_with_order).
Review of merged12, S5, second half: it read close_transaction.CLOSED_STATUSES ('complete', 'canceled'), so an order ended as
rejected, declined or void kept its open packages at the bench. It reads the words every other rule does: validate_status NEGATING
and COMPLETING."""
import pytest

from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.transactions.models import Package
from tests.test_packages import _item, _open, _order

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize('status', ['canceled', 'complete', 'rejected', 'declined', 'void', ' Cancelled ', 'closed'])
def test_its_open_packages_are_void(status):
    order, [line] = _order((_item('BOLT'), 10))
    package = _open(order, line, 6)
    save_record(Actor.system(source='command'), {'id': order.pk, 'status': status}, model_key='order')
    package.refresh_from_db()
    assert package.status == 'void', package.status


@pytest.mark.parametrize('status', ['released', 'planned', 'partial'])
def test_an_order_still_open_keeps_them(status):
    order, [line] = _order((_item('BOLT'), 10))
    package = _open(order, line, 6)
    save_record(Actor.system(source='command'), {'id': order.pk, 'status': status}, model_key='order')
    package.refresh_from_db()
    assert package.status != 'void'
