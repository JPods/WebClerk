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
from tests.utils import sign_in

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


def _prints(layout, model):
    """What a built-in layout prints of one record of this model, as a view list names it."""
    from apps.core.services import render_report as rr
    return rr._printed_paths(model, *rr._LAYOUT_PRINTS[layout])


def _confirmation_prints():
    from apps.core.services.render_report import _template_order_confirmation
    return _prints(_template_order_confirmation, 'order')


def _invoice_prints():
    from apps.core.services.render_report import _template_invoice
    return _prints(_template_invoice, 'invoice')


def _rep_sees_own_orders(customer):
    # with what the Order Confirmation prints: a role that views less is refused it (Q626)
    _grant('order', 'rep', {'view': ['id', 'status', 'customer_id'] + _confirmation_prints(), 'edit': [],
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
    assert Log.objects.filter(purpose='report-use', action='printed', user_id=user.pk).exists()


def test_a_rep_runs_no_list(reports, orgs):
    confirmation, _ = reports
    _rep_sees_own_orders(orgs[0])
    client, _ = _client('rep')
    response = _run(client, confirmation, 'order')
    assert response.status_code == 403 and 'employees' in response.json()['message']


def test_a_rep_runs_only_the_allowed_reports(reports, orgs):
    _confirmation, invoice_report = reports
    from apps.transactions.models import Invoice
    _grant('invoice', 'rep', {'view': ['id', 'customer_id'] + _invoice_prints(), 'edit': [],
                              'scope': {'customer_id__in': [orgs[0].pk]}})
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
    _grant('invoice', 'rep', {'view': ['id', 'customer_id'] + _invoice_prints(), 'edit': [],
                              'scope': {'customer_id__in': [orgs[0].pk]}})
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
    assert _run(client, confirmation, 'order').status_code == 200          # a form of its own: no column printed


# ── a list report is a list like any other (Q626; second look at w5, 2026-12-25) ─────────────

@pytest.fixture
def listing():
    from apps.core.models import Report
    return Report.objects.create(name='Customer list', target_model='customer', is_active=True, output_type='print')


def _list(client, report, filters=None):
    import json
    params = {'report': report.name, 'model': 'customer', **({'filters': json.dumps(filters)} if filters else {})}
    return client.get('/wcapi/report/run/', params)


def _columns():
    from apps.core.services.render_report import _list_columns
    from apps.orgs.models import Customer
    return _list_columns(Customer)


def test_a_list_report_holds_only_the_rows_the_role_shows(listing, orgs, monkeypatch):
    """The rows came from the whole table: an employee who lists none of them got them all."""
    from apps.core.services import render_report as rr
    printed = []
    monkeypatch.setattr(rr, '_template_generic', lambda data, company, name: printed.append(
        [r.pk for r in data.get('records', [])]) or '<html><body></body></html>')
    mine, other = orgs
    type(mine).objects.filter(pk__in=[mine.pk, other.pk]).update(security_level=1)
    client, _ = _client('sales')
    _grant('customer', 'sales', {'view': _columns(), 'edit': [], 'scope': {'id__in': [mine.pk]}})
    assert _list(client, listing).status_code == 200
    assert printed[-1] == [mine.pk]
    admin, _ = _client('admin')
    assert _list(admin, listing).status_code == 200
    assert set(printed[-1]) >= {mine.pk, other.pk}


def test_a_list_report_is_refused_to_a_role_that_may_not_view_a_column_it_prints(listing, orgs):
    client, _ = _client('sales')
    hidden = _columns()[-1]
    _grant('customer', 'sales', {'view': [c for c in _columns() if c != hidden], 'edit': [], 'scope': {}})
    reply = _list(client, listing)
    assert reply.status_code == 403
    error = reply.json()['error']
    assert error['code'] == 'field_not_viewable' and error['fields'] == [hidden]
    assert hidden in reply.json()['message']


def test_a_list_report_is_not_filtered_on_a_field_the_role_may_not_view(listing, orgs):
    """A filter on a hidden value answered with one row or none: the value, a piece at a time."""
    client, _ = _client('sales')
    _grant('customer', 'sales', {'view': _columns(), 'edit': [], 'scope': {}})
    reply = _list(client, listing, {'config__cleanup__was__startswith': '5'})
    # named as it was asked, as the list read names it: the two share one parser (int1 review, change 1)
    assert reply.status_code == 403 and reply.json()['error']['fields'] == ['config__cleanup__was__startswith']
    assert _list(client, listing, {'ida__startswith': 'zz'}).status_code == 200


# ── a report's filter is read by the list read's parser: no second reading (int1 review, change 1) ──

@pytest.fixture
def order_listing():
    from apps.core.models import Report
    return Report.objects.create(name='Order list', target_model='order', is_active=True, output_type='print')


def _order_list(client, report, filters):
    import json
    return client.get('/wcapi/report/run/', {'report': report.name, 'model': 'order', 'filters': json.dumps(filters)})


def _order_columns():
    from apps.core.services.render_report import _list_columns
    from apps.transactions.models import Order
    return _list_columns(Order)


@pytest.mark.parametrize('role', ['sales', 'admin', 'superuser'])
@pytest.mark.parametrize('link', ['contact', 'contact_id'])
def test_a_list_report_follows_no_link_to_another_records_fields(order_listing, orgs, role, link):
    """A link column the role views let a filter go on through it to the linked contact's fields,
    which the role's list on order says nothing about: rows printed or not told the value."""
    someone = Contact.objects.create(email='linked@example.fake', name_first='Linked')
    from apps.transactions.models import Order
    Order.objects.create(customer_id=orgs[0].pk, contact_id=someone.pk, security_level=1)
    if role == 'superuser':
        client, _ = _client('admin', is_superuser=True)
    else:
        client, _ = _client(role)
    if role == 'sales':
        _grant('order', 'sales', {'view': _order_columns() + ['contact'], 'edit': [], 'scope': {}})
    reply = _order_list(client, order_listing, {f'{link}__name_first__startswith': 'L'})
    assert reply.status_code == 400 and reply.json()['error']['code'] == 'invalid_filters', reply.content
    # the link itself is the order's own column: still a filter
    assert _order_list(client, order_listing, {link: someone.pk}).status_code == 200


@pytest.mark.parametrize('role', ['admin', 'superuser'])
def test_no_one_chooses_rows_by_a_secret_column(role):
    """The one list of secret columns (secret_columns.py) is refused as a filter for everyone."""
    from apps.core.models import Report
    from apps.core.services import secret_columns
    assert 'password' in secret_columns.withheld_columns(Contact)
    report = Report.objects.create(name='Contact list', target_model='contact', is_active=True,
                                   output_type='print', content='Our contacts')
    client, _ = _client('admin', is_superuser=(role == 'superuser'))
    import json
    reply = client.get('/wcapi/report/run/', {'report': report.name, 'model': 'contact',
                                              'filters': json.dumps({'password__isnull': False})})
    assert reply.status_code == 403 and reply.json()['error']['code'] == 'field_not_viewable'


def test_a_secret_column_of_any_model_is_never_a_row_choice():
    """is_never_served reads the one list: a Connection's stored keys are no filter, for our own code either."""
    from apps.core.services.record_serialize import is_never_served
    from apps.core.views.wcapi import WCAPIGetView
    from apps.sync.models import Connection
    assert is_never_served('connection', 'encryption') and is_never_served('connection', 'encryption.anything')
    assert not WCAPIGetView._may_choose_by('connection', Connection, 'encryption.anything', None)
    assert not is_never_served('connection', 'name')


def test_a_word_of_the_list_request_is_not_dropped_from_a_reports_filters(listing, orgs):
    """`id` and `search` are the list read's own words: as a report filter they were skipped, and
    the report printed every row."""
    client, _ = _client('admin')
    reply = _list(client, listing, {'id': orgs[0].pk})
    assert reply.status_code == 400 and reply.json()['error']['code'] == 'invalid_filters'


def test_a_misspelt_report_filter_is_coached_not_a_server_error(listing, orgs):
    client, _ = _client('admin')
    reply = _list(client, listing, {'compny__icontains': 'x'})
    assert reply.status_code == 400 and 'company' in reply.json()['message']


# ── one record's report is held to the role's view list too (Q626; int1 review, change 2) ───────

def test_the_layouts_declare_what_they_print():
    """The declaration is the check: the money and the party a layout prints are in it."""
    from apps.core.services import render_report as rr
    assert {'ida', 'dt_created', 'refs.links', 'addresses.bill_to.full_address', 'totals.total', 'totals.tax',
            'lines.item.description', 'lines.quantity.active', 'lines.price.unit',
            'lines.totals.amount'} <= set(_confirmation_prints())
    assert {'totals.balance', 'phones.bill_to.number', 'emails.bill_to.email'} <= set(_invoice_prints())
    purchase = _prints(rr._template_purchase_order, 'purchase')
    assert {'addresses.vendor.full_address', 'lines.cost.unit', 'lines.totals.cost'} <= set(purchase)
    assert set(rr._TEMPLATE_MAP.values()) - {rr._template_commission_report, rr._template_statement} \
        <= set(rr._LAYOUT_PRINTS)                                    # those two have loaders that check their own


def test_one_records_report_is_refused_to_a_role_that_may_not_view_what_it_prints(reports, orgs):
    """An employee whose order list hides the totals printed the order and read the total."""
    confirmation, _ = reports
    order = _order(orgs[0])
    client, _ = _client('sales')
    _grant('order', 'sales', {'view': ['id'] + [p for p in _confirmation_prints() if p != 'totals.total'],
                              'edit': [], 'scope': {}})
    reply = _run(client, confirmation, 'order', order.pk)
    assert reply.status_code == 403, reply.content
    assert reply.json()['error']['code'] == 'field_not_viewable' and reply.json()['error']['fields'] == ['totals.total']
    assert 'totals.total' in reply.json()['message']
    _grant('order', 'sales', {'view': ['id'] + _confirmation_prints(), 'edit': [], 'scope': {}})
    assert _run(client, confirmation, 'order', order.pk).status_code == 200


def test_a_purchase_order_is_not_printed_by_a_role_that_may_not_view_its_unit_cost(orgs):
    from apps.core.models import Report
    from apps.core.services import render_report as rr
    from apps.transactions.models import Purchase
    report = Report.objects.create(name='Purchase Order', target_model='purchase', is_active=True,
                                   output_type='print', config={'template': 'purchase_order'})
    purchase = Purchase.objects.create(security_level=1)
    prints = _prints(rr._template_purchase_order, 'purchase')
    client, _ = _client('warehouse')
    _grant('purchase', 'warehouse', {'view': ['id'] + [p for p in prints if p != 'lines.cost.unit'],
                                     'edit': [], 'scope': {}})
    reply = _run(client, report, 'purchase', purchase.pk)
    assert reply.status_code == 403 and reply.json()['error']['fields'] == ['lines.cost.unit']
    _grant('purchase', 'warehouse', {'view': ['id'] + prints, 'edit': [], 'scope': {}})
    assert _run(client, report, 'purchase', purchase.pk).status_code == 200


def test_a_report_with_its_own_text_prints_only_the_records_number_and_date(orgs):
    from apps.core.models import Report
    report = Report.objects.create(name='Order cover note', target_model='order', is_active=True,
                                   output_type='print', content='Thank you for your order.')
    order = _order(orgs[0])
    client, _ = _client('sales')
    _grant('order', 'sales', {'view': ['id', 'ida', 'dt_created'], 'edit': [], 'scope': {}})
    assert _run(client, report, 'order', order.pk).status_code == 200
    _grant('order', 'sales', {'view': ['id', 'ida'], 'edit': [], 'scope': {}})
    assert _run(client, report, 'order', order.pk).json()['error']['fields'] == ['dt_created']


def test_a_vendor_statement_holds_only_what_the_role_views_and_the_rows_it_shows():
    """It read the vendor's receipts and payments from the whole table, for any role."""
    from decimal import Decimal
    from apps.core.models import Report
    from apps.core.services import render_report as rr
    from apps.core.services.door import Actor
    from apps.orgs.models import OrgBase
    from apps.transactions.models import Cash, Receipt
    Report.objects.create(name='Vendor Statement', target_model='vendor', is_active=True, output_type='print',
                          config={'template': 'statement'})
    seller = OrgBase.objects.create(company='Bill Vendor', org_type='vendor', is_active=True, security_level=1)
    shown = Receipt.objects.create(vendor_id=seller.pk, totals={'total': 80.0, 'balance': 80.0}, security_level=1)
    held = Receipt.objects.create(vendor_id=seller.pk, totals={'total': 9.0, 'balance': 9.0}, security_level=1)
    Cash.objects.create(type='cash-out', amount=Decimal('25.00'), vendor_id=seller.pk, security_level=1)
    _client_, user = _client('accounting')
    actor = Actor(user=user, kind='user', source='test')
    prints = rr._STATEMENT_PRINTS
    _grant('vendor', 'accounting', {'view': ['id'] + rr._printed_paths('vendor', prints['vendor']), 'edit': [], 'scope': {}})
    _grant('receipt', 'accounting', {'view': ['id'] + rr._printed_paths('receipt', prints['receipt']), 'edit': [],
                                     'scope': {'id__in': [shown.pk]}})
    _grant('cash', 'accounting', {'view': [], 'edit': [], 'scope': {}})     # a new installation's reads it (Q822)
    with pytest.raises(rr.ReportRefused) as refused:
        rr.render_report('Vendor Statement', 'vendor', seller.pk, fmt='html', actor=actor)
    assert refused.value.model_name == 'cash'
    _grant('cash', 'accounting', {'view': ['id'] + rr._printed_paths('cash', prints['cash']), 'edit': [], 'scope': {}})
    data = rr._load_statement_data(seller.pk, actor)
    assert [r.pk for r in data['invoices']] == [shown.pk] and held.pk not in [r.pk for r in data['invoices']]
    assert len(data['cash_entries']) == 1


@pytest.mark.django_db
def test_a_printed_document_shows_each_lines_item_number(client, model_defaults):
    """The loader read item.number, which no line has: a line names its item by item.ida_item,
    so every server-printed document had an empty item number column (the w10 review, 6). Read
    from the page the server makes the PDF from."""
    from apps.core.models import Contact, Report
    from apps.core.services.door import Actor
    from apps.core.services.new import new_record
    from apps.core.services.save import save_record
    from tests.conftest import ItemFactory
    admin = Contact.objects.create(email='admin@print.fake', role='admin', is_staff=True)
    item = ItemFactory(ida='PART-7781', name='Bracket')
    type(item).objects.filter(pk=item.pk).update(security_level=1, price={'base': 10})
    actor = Actor(user=admin, kind='user', source='wcapi')
    order = new_record(actor, 'order', {}).obj
    save_record(actor, {'id': order.pk, 'version': order.version, 'lines': [
        {'id': -1, '_dirty': True, 'item': {'item_id': item.pk}, 'quantity': {'active': 2}}]}, model_key='order')
    assert order.lines.get().item['ida_item'] == 'PART-7781'
    Report.objects.create(name='Order Confirmation', target_model='order', is_active=True, output_type='print',
                          ida='R-OC-7781', config={'template': 'order_confirmation'})
    from apps.core.services import render_report as rr
    printed = rr.render_report('Order Confirmation', 'order', order.pk, fmt='html', actor=actor)['html']
    assert 'PART-7781' in printed
    sign_in(client, admin)                                # and the same document prints over HTTP
    assert client.get('/wcapi/report/run/', {'report': 'Order Confirmation', 'model': 'order',
                                             'id': order.pk}).status_code == 200
