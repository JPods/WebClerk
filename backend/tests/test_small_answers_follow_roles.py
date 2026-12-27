"""The small values commands nested without saying whose they were (review F6, F7).

Each is now declared, so the door gives it to a caller as a read of its own model would: the
name of whoever holds a record, where a pick line's stock is, the units on a line.
"""
import pytest
from django.core.cache import cache

from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Order, OrderLine
from tests.command_roles import login, rep_of, result, run, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def buyer(shipped_access):
    cache.clear()
    yield OrgBase.objects.create(company='Hold Buyer', org_type='customer', is_active=True, security_level=1)
    cache.clear()


def test_a_rep_is_not_told_which_employee_holds_the_record(buyer):
    _rep, rep = rep_of(buyer)
    order = Order.objects.create(customer_id=buyer.pk, rep_id=buyer.rep_id, security_level=1)     # a rep changes no invoice (Q624)
    holder, support = login('support', security_level=1)     # a rep does not read our people at any level
    assert result(run(support, 'order', order.pk, 'hold'))['mine'] is True

    told = result(run(rep, 'order', order.pk, 'hold'))

    assert told['mine'] is False and told['holder'] is None and told['until']
    assert holder.email not in str(told) and 'Support' not in str(told)


def test_an_employee_is_told_who_holds_it_and_the_holder_is_told_it_is_theirs(buyer):
    invoice = Invoice.objects.create(customer_id=buyer.pk, security_level=1)
    holder, support = login('support', security_level=1)
    mine = result(run(support, 'invoice', invoice.pk, 'hold'))
    assert mine['mine'] is True and mine['holder']['contact_id'] == holder.pk

    told = result(run(login('sales')[1], 'invoice', invoice.pk, 'hold'))

    assert told['mine'] is False and told['holder'] == {'contact_id': holder.pk, 'name': 'Support Tester'}


def test_a_pick_line_says_where_the_stock_is_only_to_a_role_that_reads_stock(buyer, monkeypatch):
    from apps.core.services import role_filter
    from apps.transactions.services.fulfillment import fulfillment_ship
    order = Order.objects.create(customer_id=buyer.pk, security_level=1)
    OrderLine.objects.create(order=order, quantity={'active': 2, 'remaining': 2}, item={'ida_item': 'PICK-1'})
    monkeypatch.setattr(fulfillment_ship, '_get_item_warehouse_info',
                        lambda item_id: {'bin_location': 'B-7', 'warehouse': 'Main'})

    seen = result(run(login('warehouse')[1], 'order', order.pk, 'pick'))['lines']
    assert [(l['item_ida'], l['bin_location'], l['warehouse']) for l in seen] == [('PICK-1', 'B-7', 'Main')]

    # The same command for a role whose list of the item holds no stock figure.
    real = role_filter.get_allowed_fields

    def without_stock(actor, model_key, mode='view'):
        fields = real(actor, model_key, mode=mode)
        return [f for f in fields if not f.startswith('quantity')] if model_key == 'item' and fields else fields
    monkeypatch.setattr('apps.core.services.field_projection.get_allowed_fields', without_stock)
    unseen = result(run(login('warehouse')[1], 'order', order.pk, 'pick'))['lines']
    assert [l['item_ida'] for l in unseen] == ['PICK-1'] and 'bin_location' not in unseen[0] and 'warehouse' not in unseen[0]
