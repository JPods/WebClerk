"""Setting a document's commission is one command, through the save door (L2p-004): accounting's and an admin's, and
any employee's where the company says so (Bill, Q566)."""
import pytest

from apps.core.models import Setting
from apps.core.services.door import Refused
from apps.core.services.verbs import run_command
from apps.core.services.door import Actor
from apps.orgs.models import OrgBase
from apps.transactions.models import Order, OrderLine, Purchase
from tests.command_roles import login, run, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def order(shipped_access):  # noqa: F811
    rep = OrgBase.objects.create(security_level=1, company='Ten Percent Rep', org_type='rep', is_active=True,
                                 financial={'rep': {'commissions': {'rate_pct': 10, 'basis': 'revenue'}}})
    buyer = OrgBase.objects.create(security_level=1, company='Ann', org_type='customer', is_active=True,
                                   refs={'links': {'reps': [{'id': rep.pk}]}})
    doc = Order.objects.create(security_level=1, customer_id=buyer.pk, terms='N30', finance={'sales_tax_rate': 0})
    OrderLine.objects.create(order=doc, quantity={'active': 1}, price={'unit': 100})
    return doc


def _allow(yes):
    profile = Setting.objects.get(purpose='wc:company_profile')
    profile.config = {**profile.config, 'commission': {**(profile.config.get('commission') or {}),
                                                       'any_staff_may_populate': yes}}
    profile.save()


def test_accounting_sets_it_and_sales_only_where_the_company_allows(order):
    sales = login('sales')[1]
    refused = run(sales, 'order', order.pk, 'populate_commission')
    assert refused.status_code == 403 and b'any_staff_may_populate' in refused.content
    order.refresh_from_db()
    assert not (order.commission or {}).get('total')

    _allow(True)
    assert run(sales, 'order', order.pk, 'populate_commission').status_code == 200
    order.refresh_from_db()
    assert order.commission['total'] == 10.0 and order.lines.get().commission['total'] == 10.0
    _allow(False)
    assert run(login('accounting')[1], 'order', order.pk, 'populate_commission').status_code == 200
    assert run(login('rep')[1], 'order', order.pk, 'populate_commission').status_code in (403, 404)


def test_a_locked_document_refuses_it(order):
    books = Actor(user=login('accounting')[0])
    run_command(books, 'lock', 'order', order.pk, {'reason': 'signed'})
    with pytest.raises(Refused) as refused:
        run_command(books, 'populate_commission', 'order', order.pk, {})
    assert refused.value.code == 'document_locked'


def test_a_purchase_has_none():
    with pytest.raises(Refused):
        run_command(Actor.system(), 'populate_commission', 'purchase', Purchase.objects.create().pk, {})
