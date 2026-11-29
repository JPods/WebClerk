"""Who may run a report, and on which records (Bill, 2026-11-29; the lead's 2a).

The hole: GET /wcapi/report/run/ was IsAuthenticated only and never asked the door about the
record, so any login printed any record by id. Now, for every role:
- a single-record run names a record visible_queryset shows the login, or it is 404;
- a list run (no record) is the employees' (all-customer reports, ruling 1);
- a rep runs only the reports in company profile config.reports.rep_single_record (report idas;
  default the Order Confirmation), on one record the door shows them;
- portal roles print nothing here (their documents are in the portal's Files dialog).
"""
import pytest
from rest_framework.test import APIClient

from apps.core.models import Contact
from apps.core.services import access

pytestmark = pytest.mark.django_db


def _grant(model_key, role, block):
    from apps.core.models.setting import Setting
    setting = Setting.objects.filter(purpose='wc:model', parent_model=model_key).first()
    config = dict(setting.config or {})
    acc = dict(config.get('access') or {})
    acc['roles'] = {**(acc.get('roles') or {}), role: block}
    config['access'] = acc
    setting.config = config
    setting.save(update_fields=['config'])
    access.clear_cache()


def _client(role, **extra):
    user = Contact.objects.create(email=f'{role}-{Contact.objects.count()}@example.com', role=role, **extra)
    client = APIClient()
    client.force_authenticate(user=user)
    return client, user


@pytest.fixture
def reports():
    from apps.core.models import Report
    confirmation = Report.objects.create(name='Order Confirmation', target_model='order', is_active=True,
                                         output_type='print', config={'template': 'order_confirmation'})
    invoice = Report.objects.create(name='Invoice print', target_model='invoice', is_active=True,
                                    output_type='print', config={'template': 'invoice'})
    return confirmation, invoice


@pytest.fixture
def orgs():
    from apps.orgs.models import Customer
    return Customer.objects.create(company='Rep Customer'), Customer.objects.create(company='Other Customer')


def _order(customer):
    from apps.transactions.models import Order
    return Order.objects.create(customer_id=customer.pk, security_level=1)


def _run(client, report, model, record_id=None):
    params = {'report': report.name, 'model': model, **({'id': record_id} if record_id else {})}
    return client.get('/wcapi/report/run/', params)


def _rep_sees_own_orders(customer):
    _grant('order', 'rep', {'view': ['id', 'ida', 'status', 'customer_id'], 'edit': [],
                            'scope': {'customer_id__in': [customer.pk]}})


@pytest.mark.parametrize('role', ['customer', 'buyer', 'vendor'])
def test_a_portal_login_prints_nothing_here(reports, orgs, role):
    _confirmation, invoice_report = reports
    from apps.transactions.models import Invoice
    other = Invoice.objects.create(customer_id=orgs[1].pk, security_level=1)
    client, _ = _client(role, customer_id=orgs[0].pk)
    assert _run(client, invoice_report, 'invoice', other.pk).status_code in (403, 404)


def test_a_record_the_door_does_not_show_is_not_found(reports, orgs):
    confirmation, _ = reports
    _rep_sees_own_orders(orgs[0])
    client, _ = _client('rep')
    assert _run(client, confirmation, 'order', _order(orgs[1]).pk).status_code == 404


def test_a_rep_prints_one_order_confirmation_for_their_own_customer(reports, orgs):
    confirmation, _ = reports
    _rep_sees_own_orders(orgs[0])
    client, user = _client('rep')
    response = _run(client, confirmation, 'order', _order(orgs[0]).pk)
    assert response.status_code == 200, response.content
    from apps.core.models.log import Log
    assert Log.objects.filter(purpose='report_use', action='printed', user_id=user.pk).exists()


def test_a_rep_runs_no_list(reports, orgs):
    confirmation, _ = reports
    _rep_sees_own_orders(orgs[0])
    client, _ = _client('rep')
    response = _run(client, confirmation, 'order')
    assert response.status_code == 403 and 'employees' in response.json()['message']


def test_a_rep_runs_only_the_allowed_reports(reports, orgs):
    _confirmation, invoice_report = reports
    from apps.transactions.models import Invoice
    _grant('invoice', 'rep', {'view': ['id', 'customer_id'], 'edit': [], 'scope': {'customer_id__in': [orgs[0].pk]}})
    client, _ = _client('rep')
    response = _run(client, invoice_report, 'invoice', Invoice.objects.create(customer_id=orgs[0].pk,
                                                                              security_level=1).pk)
    assert response.status_code == 403
    assert 'rep_single_record' in response.json()['message']


def test_an_admin_widens_the_rep_allowance_in_the_company_profile(reports, orgs):
    from apps.core.models import Setting
    from apps.transactions.models import Invoice
    _confirmation, invoice_report = reports
    company, _ = Setting.objects.get_or_create(purpose='wc:company_profile', defaults={'name': 'Company', 'config': {}})
    company.config = {**(company.config or {}), 'reports': {'rep_single_record': [invoice_report.ida]}}
    company.is_active = True
    company.save()
    _grant('invoice', 'rep', {'view': ['id', 'customer_id'], 'edit': [], 'scope': {'customer_id__in': [orgs[0].pk]}})
    client, _ = _client('rep')
    inv = Invoice.objects.create(customer_id=orgs[0].pk, security_level=1)
    assert _run(client, invoice_report, 'invoice', inv.pk).status_code == 200


def test_an_empty_allowance_means_reps_print_nothing(reports, orgs):
    from apps.core.models import Setting
    confirmation, _ = reports
    company, _ = Setting.objects.get_or_create(purpose='wc:company_profile', defaults={'name': 'Company', 'config': {}})
    company.config = {**(company.config or {}), 'reports': {'rep_single_record': []}}
    company.is_active = True
    company.save()
    _rep_sees_own_orders(orgs[0])
    client, _ = _client('rep')
    assert _run(client, confirmation, 'order', _order(orgs[0]).pk).status_code == 403


def test_an_employee_runs_a_list(reports, orgs):
    confirmation, _ = reports
    _order(orgs[0])
    client, _ = _client('sales')
    _grant('order', 'sales', {'view': ['id', 'status'], 'edit': [], 'scope': {}})
    assert _run(client, confirmation, 'order').status_code == 200
