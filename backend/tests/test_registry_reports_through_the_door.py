"""A registry report reads what its caller may read, and no more (Q626; S2-103; the w10 review, 4).

execute_report, export_report and the direct actions (get_sales_by_customer_month and its kin)
ran their executors on whole tables: a role narrowed to some rows, or held from a field, read
every row and every total through a report. Each executor is now run as the caller and reads
through the one check (render_report._refuse_unviewed, the list read's) and the caller's rows
(visible_queryset). The values here are invented and harmless.
"""
import json

import pytest

from apps.core.models import Contact
from tests.test_line_level import _grant
from tests.utils import sign_in

pytestmark = pytest.mark.django_db

READS_ALL = {'view': ['@all'], 'edit': [], 'scope': {}}


@pytest.fixture
def sales():
    return Contact.objects.create(email='sales@registry.fake', role='sales', is_staff=True)


@pytest.fixture
def two_customers():
    from tests.conftest import CustomerFactory, InvoiceFactory
    mine, theirs = CustomerFactory(company='Mine Co'), CustomerFactory(company='Theirs Co')
    for customer, total in ((mine, 100), (theirs, 900)):
        invoice = InvoiceFactory(customer=customer)
        type(invoice).objects.filter(pk=invoice.pk).update(totals={'total': total}, security_level=1)
    type(mine).objects.filter(pk__in=[mine.pk, theirs.pk]).update(security_level=1)
    return mine, theirs


def _manage(client, action, params=None):
    return client.post('/wcapi/_manage/', data={'action': action, 'params': params or {}},
                       content_type='application/json')


def _three_ways(client, key):
    """The report by execute_report, by export_report and by its own action: (name, response, rows)."""
    out = []
    for name, action, params in (('execute', 'execute_report', {'report_key': key}),
                                 ('export', 'export_report', {'report_key': key}),
                                 ('direct', f'get_{key}', {})):
        response = _manage(client, action, params)
        rows = None
        if response.status_code == 200:
            data = response.json()['data']
            rows = (data['result'] if name == 'execute' else json.loads(data['content']) if name == 'export' else data)['rows']
        out.append((name, response, rows))
    return out


def test_a_role_narrowed_to_some_customers_gets_a_sales_report_of_those_alone(client, sales, two_customers):
    mine, _theirs = two_customers
    _grant('invoice', 'sales', {**READS_ALL, 'scope': {'customer_id': mine.pk}})
    _grant('customer', 'sales', READS_ALL)
    sign_in(client, sales)
    for name, response, rows in _three_ways(client, 'sales_by_customer_month'):
        assert response.status_code == 200, (name, response.content)
        assert [(r['dimension_name'], r['total']) for r in rows] == [('Mine Co', 100.0)], name


def test_a_role_that_may_not_view_totals_is_refused_the_sales_report_with_the_field_named(client, sales, two_customers):
    _grant('invoice', 'sales', {'view': ['ida', 'customer_id', 'dt_created'], 'edit': [], 'scope': {}})
    _grant('customer', 'sales', READS_ALL)
    sign_in(client, sales)
    for name, response, _rows in _three_ways(client, 'sales_by_customer_month'):
        assert response.status_code == 403, (name, response.content)
        error = response.json()['error']
        assert error['code'] == 'field_not_viewable' and error['fields'] == ['totals.total'], name
        assert 'Mine Co' not in response.content.decode() and '900' not in response.content.decode()


def test_the_period_summary_is_refused_to_a_role_with_no_view_of_one_of_its_models(client, sales, two_customers):
    _grant('invoice', 'sales', READS_ALL)                    # and no block on orders, quotes, purchases...
    sign_in(client, sales)
    for name, response, _rows in _three_ways(client, 'summary_by_period'):
        assert response.status_code == 403 and response.json()['error']['code'] == 'field_not_viewable', name


@pytest.fixture
def two_items_moved():
    from apps.products.models import InventoryMovement
    from tests.conftest import ItemFactory, WarehouseFactory
    warehouse = WarehouseFactory()
    seen, unseen = ItemFactory(name='Seen part'), ItemFactory(name='Unseen part')
    for item in (seen, unseen):
        type(item).objects.filter(pk=item.pk).update(cost={'standard': 7}, security_level=1)
        InventoryMovement.objects.create(item=item, warehouse=warehouse, movement_type='issue', quantity=3)
    return seen, unseen


@pytest.mark.parametrize('key', ['inventory_usage_by_month', 'inventory_yearly_summary'])
def test_an_inventory_report_values_only_the_items_its_caller_sees(client, sales, two_items_moved, key):
    seen, _unseen = two_items_moved
    _grant('item', 'sales', {**READS_ALL, 'scope': {'id': seen.pk}})
    _grant('inventory_layer', 'sales', READS_ALL)
    sign_in(client, sales)
    for name, response, rows in _three_ways(client, key):
        assert response.status_code == 200, (name, response.content)
        assert [(r['item_name'], r['count']) for r in rows] == [('Seen part', 1)], name


@pytest.mark.parametrize('key', ['inventory_usage_by_month', 'inventory_yearly_summary'])
def test_an_inventory_report_is_refused_to_a_role_that_may_not_view_cost(client, sales, two_items_moved, key):
    _grant('item', 'sales', {'view': ['name', 'sku', 'ida'], 'edit': [], 'scope': {}})
    _grant('inventory_layer', 'sales', READS_ALL)
    sign_in(client, sales)
    for name, response, _rows in _three_ways(client, key):
        assert response.status_code == 403, (name, response.content)
        assert response.json()['error']['fields'] == ['cost'], name


def test_a_journalize_report_is_refused_to_a_role_that_may_not_view_the_journal(client, sales, two_customers):
    _grant('invoice', 'sales', READS_ALL)                    # and no block on gl_journal
    sign_in(client, sales)
    response = _manage(client, 'execute_report', {'report_key': 'journalize_invoice'})
    assert response.status_code == 403, response.content
    assert set(response.json()['error']['fields']) == {'account', 'credit', 'debit'}


def test_a_journalize_report_lists_only_the_records_its_caller_sees(client, sales, two_customers, chart_of_accounts):
    mine, _theirs = two_customers
    _grant('invoice', 'sales', {**READS_ALL, 'scope': {'customer_id': mine.pk}})
    _grant('gl_journal', 'sales', READS_ALL)
    sign_in(client, sales)
    response = _manage(client, 'execute_report', {'report_key': 'journalize_invoice'})
    assert response.status_code == 200, response.content
    result = response.json()['data']['result']
    assert [row['party'] for row in result['rows']] == ['Mine Co'] and result['total'] == 1


def test_no_registry_report_runs_without_someone_running_it():
    from apps.core.services.report_registry import EXECUTORS, run_report
    for key in EXECUTORS:
        with pytest.raises(ValueError, match='run by someone'):
            run_report(key, {}, None)
