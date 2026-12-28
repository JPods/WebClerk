"""The Customer Statement prints what the customer owes (Bill's lead, 2026-12-20).

Its invoice table printed no rows, and the server's own statement failed on any customer with a payment.
The browser's form draws the lines of the aged receivables report (customer_statement), so the two agree.
One past-due notice an age group prints, and none when nothing is past due (Bill, 2026-12-20, Q412).
"""
import datetime
import importlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from apps.core.services.door import Actor

from apps.accounts.models import Ledger
from apps.accounts.services.aged_receivables import aged_receivables_report, customer_statement
from tests.shipped_reports import form, report
from apps.core.models import Setting
from apps.transactions.models import Cash
from tests.helpers.auth import make_authenticated_client
from tests.test_settlement_from_journal import _customer, _invoice, _pay

STATEMENT_COMMENTS = report('MVP-STATEMENT')['config']['statement']['comments']

from tests.helpers.cash import flow

pytestmark = pytest.mark.django_db
BACKEND = Path(__file__).resolve().parents[1]
BUNDLES = ('init-bundle.json', 'demo-bundle.json', 'settings-bundle.json')


def _change():
    return importlib.import_module('apps.core.migrations.0095_statement_lines_and_notices')


def _release():
    return importlib.import_module('apps.core.migrations.0096_past_due_notices_print')


def _direction():
    return importlib.import_module('apps.core.migrations.0098_statement_says_which_way_a_payment_went')


def _late(invoice, days):
    due = datetime.datetime.combine(datetime.date.today() - datetime.timedelta(days=days),
                                    datetime.time(12), tzinfo=datetime.timezone.utc)
    Ledger.objects.filter(model_name='invoice', parent_id=invoice.pk).update(dt_due=due)
    return due.date().isoformat()


@pytest.fixture(autouse=True)
def receivables_settings():
    company = Setting.objects.get(purpose='wc:company_profile')
    shipped = next(s['config']['receivables'] for s in json.loads((BACKEND / 'settings-bundle.json').read_text())['settings']
                   if s['purpose'] == 'wc:company_profile')
    Setting.objects.filter(pk=company.pk).update(config={**company.config, 'receivables': shipped})
    return company


@pytest.fixture
def owing():
    """A customer with an invoice 75 days late, one part paid and not late, and money not applied."""
    buyer = _customer('Statement Buyer')
    late, part, paid = _invoice(buyer, 40.00), _invoice(buyer, 100.00), _invoice(buyer, 10.00)
    _pay(part, buyer, '25.00')
    _pay(paid, buyer, '10.00')
    loose = Cash.objects.create(amount=Decimal('5.00'), customer_id=buyer.pk)
    return buyer, late, part, paid, loose, _late(late, 75), _late(part, -10)


def test_the_statement_names_each_open_invoice_and_unapplied_payment(owing):
    buyer, late, part, paid, loose, due, _ = owing
    statement = customer_statement(buyer.pk)['statement']
    lines = {line['number']: line for line in statement['lines']}
    assert set(lines) == {late.ida, part.ida, loose.ida}, 'a paid invoice owes nothing'
    assert (lines[late.ida]['type'], lines[late.ida]['original'], lines[late.ida]['balance']) == ('Invoice', 40.0, 40.0)
    assert (lines[part.ida]['original'], lines[part.ida]['balance']) == (100.0, 75.0)
    assert (lines[loose.ida]['type'], lines[loose.ida]['balance']) == ('Payment received', -5.0)
    assert lines[late.ida]['date'] == late.dt_created and lines[late.ida]['due'] == due
    assert statement['days_past_due'] == 75


def test_the_statement_adds_up_and_is_the_aged_receivables_report(owing):
    buyer = owing[0]
    statement = customer_statement(buyer.pk)['statement']
    ages = ('future', 'current', 'period_1', 'period_2', 'period_3', 'credits')
    assert statement['balance_due'] == 110.0 == sum(line['balance'] for line in statement['lines'])
    assert sum(statement[age] for age in ages) == 110.0 and statement['period_3'] == 40.0
    assert statement['credits'] == -5.0, 'money not applied is a credit, never late'
    report = next(c for c in aged_receivables_report()['customers'] if c['id'] == buyer.pk)
    assert report['balance_due'] == statement['balance_due']
    assert report['aging'] == {age: statement[age] for age in ages}


def test_a_customer_who_owes_nothing_has_a_statement_of_nothing():
    statement = customer_statement(_customer('Square').pk)['statement']
    assert (statement['lines'], statement['balance_due'], statement['days_past_due']) == ([], 0.0, 0)


def test_an_open_payment_is_not_past_due(owing):
    buyer, late, *_ = owing
    _late(late, -5)
    Ledger.objects.filter(org_id=buyer.pk, model_name='cash').update(
        dt_due=datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc))
    assert customer_statement(buyer.pk)['statement']['days_past_due'] == 0


def test_a_customer_whose_payments_cover_everything_is_not_late(owing):
    buyer = owing[0]
    Cash.objects.create(amount=Decimal('500.00'), customer_id=buyer.pk)
    statement = customer_statement(buyer.pk)['statement']
    assert (statement['balance_due'], statement['days_past_due']) == (-390.0, 0)


def test_a_ledger_row_whose_document_is_gone_says_so(owing):
    buyer, late, *_ = owing
    Ledger.objects.filter(model_name='invoice', parent_id=late.pk).update(parent_id=late.pk + 99999)
    numbers = [line['number'] for line in customer_statement(buyer.pk)['statement']['lines']]
    assert '(no document)' in numbers and late.ida not in numbers


def test_the_browsers_statement_reply_is_the_one_the_server_gives(owing):
    reply = make_authenticated_client().get(f'/wcapi/reports/statement/{owing[0].pk}/')
    assert reply.status_code == 200, reply.content
    fixture = json.loads((BACKEND.parent / 'frontend/src/components/print/__fixtures__'
                          / 'customerStatement.json').read_text())
    got, fixture = reply.json(), {k: v for k, v in fixture.items() if k != '_about'}
    assert set(got) == set(fixture) and set(got['data']) == set(fixture['data'])
    ours, theirs = got['data']['statement'], fixture['data']['statement']
    assert set(ours) == set(theirs) and set(ours['lines'][0]) == set(theirs['lines'][0])


def test_a_company_without_receivables_settings_is_told_what_is_missing(receivables_settings):
    Setting.objects.filter(pk=receivables_settings.pk).update(config={})
    reply = make_authenticated_client().get(f"/wcapi/reports/statement/{_customer('New').pk}/")
    assert reply.status_code == 400 and 'config.receivables' in reply.json()['message'], reply.content


def _report(name, model, config):
    from apps.core.models import Report
    Report.objects.filter(name=name).delete()
    return Report.objects.create(name=name, target_model=model, output_type='print', category='statement',
                                 config=config)


def test_the_servers_vendor_statement_prints_with_a_payment():
    """It asked a Cash for its total; cash has an amount."""
    from apps.core.services.render_report import render_report
    from apps.orgs.models import OrgBase
    _report('Vendor Statement', 'vendor', {'template': 'vendor_statement'})
    seller = OrgBase.objects.create(company='Bill Vendor', org_type='vendor', is_active=True)
    Cash.objects.create(type='cash-out', amount=Decimal('25.00'), vendor_id=seller.pk)
    html = render_report('Vendor Statement', 'vendor', seller.pk, fmt='html', actor=Actor.system('test'))['html']
    assert 'Recent Payments' in html and '25.00' in html


@pytest.mark.parametrize('config', [{'template': 'customer_statement'}, {'template': 'statement'}])
def test_the_server_draws_no_customer_statement_of_its_own(config, owing):
    """It aged by another date and left unapplied payments out: 5611 was asked for 139.92 and owed 58.92."""
    _report('Statement', 'customer', config)
    reply = make_authenticated_client().get(
        '/wcapi/report/run/', {'report': 'Statement', 'model': 'customer', 'id': owing[0].pk})
    assert reply.status_code == 404 and 'prints in the browser' in reply.json()['message'], reply.content


def test_the_servers_own_customer_statement_report_is_retired():
    from django.apps import apps
    from apps.core.models import Report
    old = _report('Customer Statement', 'customer', {'template': 'customer_statement'})
    drawn = _report('Our Statement', 'customer', {'template': 'customer_statement', **OLD_FORM})
    _change().forward(apps, None)
    assert Report.objects.get(pk=old.pk).is_active is False
    assert Report.objects.get(pk=drawn.pk).is_active is True


def test_each_install_has_one_customer_statement_and_the_browser_draws_it():
    found = {}
    for bundle in BUNDLES[:2]:
        data = json.loads((BACKEND / bundle).read_text())
        found[bundle] = data.get('reports') or data['data']['core.Report']
    for where, reports in found.items():
        mine = [r for r in reports if r['target_model'] == 'customer' and 'tatement' in r['name']]
        assert [r['name'] for r in mine] == ['Statement'], where
        assert mine[0]['config']['form'] == form('MVP-STATEMENT'), where
        late = next(r for r in reports if r['name'] == 'Past Due Notice')
        assert late['config']['form']['sections'], where


def test_the_bundles_ship_the_receivables_settings_a_statement_needs():
    from apps.accounts.services.finance_charges import REQUIRED_KEYS
    shipped = []
    for bundle in BUNDLES:
        config = next(s['config'] for s in json.loads((BACKEND / bundle).read_text())['settings']
                      if s.get('purpose') == 'wc:company_profile')
        assert 'ar_aging' not in config, 'the old name of receivables, read by nothing'
        assert all(config['receivables'].get(k) not in (None, '') for k in REQUIRED_KEYS)
        shipped.append(config['receivables'])
    assert shipped[0] == shipped[1] == shipped[2]


def _finance_rates(o):
    if isinstance(o, dict):
        yield from (v for k, v in o.items() if k == 'finance_charge_pct')
        for v in o.values():
            yield from _finance_rates(v)
    elif isinstance(o, list):
        for v in o:
            yield from _finance_rates(v)


@pytest.mark.parametrize('bundle', BUNDLES)
def test_a_new_company_charges_no_finance_charge_it_did_not_choose(bundle):
    rates = list(_finance_rates(json.loads((BACKEND / bundle).read_text())))
    assert rates and set(rates) == {0}


def test_the_shipped_settings_assess_no_finance_charge():
    from apps.accounts.services.finance_charges import assess_finance_charges
    from apps.core.services.door import Actor
    from apps.transactions.models import Invoice
    _late(_invoice(_customer('Long Overdue'), 5000.00), 400)
    before = Invoice.objects.count()
    result = assess_finance_charges(Actor.system())
    assert (result['charged'], result['rate_pct'], Invoice.objects.count()) == ([], 0.0, before)


def test_the_aging_report_counts_what_is_due_soon_as_current():
    names = [c['field'] for s in form('MVP-AGING-REPORT')['sections'] if s['type'] == 'data_table' for c in s['columns']]
    assert 'not_due' in names and 'aging.future' not in names
    old = {'form': {'sections': [{'type': 'data_table', 'columns': [
        {'field': 'financial.customer.aging.future', 'label': 'Current'}]}]}}
    assert _change().restate(old)['form']['sections'][0]['columns'][0]['field'] == 'financial.customer.balances.current'


# ── The forms and settings a database already holds ──────────────────────────────────

OLD_FORM = {'form': {'sections': [
    {'type': 'address_blocks', 'columns': [{'title': 'Statement Info', 'fields': [
        {'field': 'ida', 'label': 'Account #'},
        {'field': 'financial.customer.balances.due', 'label': 'Balance Due', 'format': 'currency'}]}]},
    {'type': 'data_table', 'grand_totals': True, 'columns': [{'field': 'ida'}, {'field': 'totals.balance'}]},
    {'type': 'totals', 'rows': [{'field': 'financial.customer.aging.future', 'label': 'Current'}]},
    {'type': 'conditional_text', 'source': 'statement.comments'}]},
    'statement': {'comments': [{'when': 'aging.past_61 > 0', 'text': 'FINAL'},
                               {'default': True, 'text': 'Our own thanks.'}]}}


def test_a_stored_statement_is_corrected_and_keeps_its_own_closing_line():
    fix = _change()
    held = fix.restate(OLD_FORM)
    new = _direction().says_which_way(_release().released(held))
    shipped = {s['type']: s for s in form('MVP-STATEMENT')['sections']}
    sections = {s['type']: s for s in new['form']['sections']}
    assert sections['data_table'] == shipped['data_table'] and sections['totals'] == shipped['totals']
    assert sections['address_blocks']['columns'][0]['fields'][1]['field'] == 'statement.balance_due'
    assert new['statement']['comments'][-1] == {'default': True, 'text': 'Our own thanks.'}
    assert new['statement']['comments'][:-1] == STATEMENT_COMMENTS[:-1]
    assert all(r['held'] for r in held['statement']['comments'][:-1]) and _release().released(new) == new
    assert fix.restate(new) == new
    listed = {'form': {'sections': [{'type': 'data_table', 'columns': [{'field': 'totals.balance'}]}]}}
    assert fix.restate(listed) == listed, 'a list of customers is not a statement'


NO_SHIPPING = 'No further orders will be shipped until we receive payment in full.'


def test_one_notice_an_age_group_and_only_the_last_stops_shipping():
    notices = [r for r in STATEMENT_COMMENTS if not r.get('default')]
    assert [r['when'] for r in notices] == [f'statement.days_past_due > {days}' for days in (90, 60, 30, 0)]
    assert [NO_SHIPPING in r['text'] for r in notices] == [True, False, False, False]
    assert not any('held' in r for r in STATEMENT_COMMENTS)


@pytest.mark.parametrize('days', [0, 1, 30, 31, 60, 61, 90, 91])
def test_the_statement_gives_the_oldest_invoices_days_late(days):
    """The notice rules read this figure; the browser's test picks the notice for each of these days."""
    buyer = _customer('Boundary Buyer')
    _late(_invoice(buyer, 40.00), days)
    _late(_invoice(buyer, 60.00), -10)
    assert customer_statement(buyer.pk)['statement']['days_past_due'] == days


def test_a_customer_holding_only_unapplied_cash_is_not_past_due():
    buyer = _customer('Paid Ahead')
    Cash.objects.create(amount=Decimal('20.00'), customer_id=buyer.pk)
    statement = customer_statement(buyer.pk)['statement']
    assert (statement['balance_due'], statement['days_past_due']) == (-20.0, 0)


def _paid_both_ways(received, paid_out):
    buyer = _customer('Both Ways')
    _late(_invoice(buyer, 100.00), 40)
    for amount in (received, f'-{paid_out}'):
        Cash.objects.create(**flow(amount), customer_id=buyer.pk)
    return customer_statement(buyer.pk)['statement']


@pytest.mark.parametrize('received,paid_out,unapplied,due', [
    ('30.00', '20.00', -10.0, 90.0), ('20.00', '30.00', 10.0, 110.0), ('30.00', '30.00', 0.0, 100.0)])
def test_money_paid_to_the_customer_counts_against_what_they_paid_us(received, paid_out, unapplied, due):
    statement = _paid_both_ways(received, paid_out)
    assert (statement['credits'], statement['balance_due'], statement['days_past_due']) == (unapplied, due, 40)
    assert {line['type']: line['balance'] for line in statement['lines']} == {
        'Invoice': 100.0, 'Payment received': -float(received), 'Paid to customer': float(paid_out)}


@pytest.mark.parametrize('unapplied,days', [
    (None, 95), ('39.99', 95), ('40.00', 65), ('70.00', 65), ('100.00', 35), ('130.00', 0), ('500.00', 0),
    ('-40.00', 95)])
def test_the_notice_follows_the_oldest_invoice_the_unapplied_payments_do_not_cover(unapplied, days):
    """Bill, 2026-12-20, Q412. Invoices of 40, 60 and 30, due 95, 65 and 35 days ago."""
    buyer = _customer('Covered')
    for amount, late in ((30.00, 35), (40.00, 95), (60.00, 65)):
        _late(_invoice(buyer, amount), late)
    if unapplied:
        Cash.objects.create(**flow(unapplied), customer_id=buyer.pk)
    statement = customer_statement(buyer.pk)['statement']
    assert statement['days_past_due'] == days
    assert (statement['period_1'], statement['period_2'], statement['period_3']) == (0.0, 30.0, 100.0)


def test_a_credit_memo_is_called_one_and_an_overpaid_invoice_is_not():
    buyer = _customer('Returned Goods')
    memo, overpaid = _invoice(buyer, -11.20), _invoice(buyer, 30.00)
    Ledger.objects.filter(model_name='invoice', parent_id=overpaid.pk).update(value_available=Decimal('-5'))
    lines = {line['number']: line for line in customer_statement(buyer.pk)['statement']['lines']}
    assert (lines[memo.ida]['type'], lines[memo.ida]['balance']) == ('Credit Memo', -11.2)
    assert lines[overpaid.ida]['type'] == 'Invoice'


@pytest.mark.parametrize('paid_out,days', [(None, 0), ('-500.00', 95)])
def test_a_credit_memo_covers_the_oldest_invoice_unless_it_was_paid_back(paid_out, days):
    """The architect's case: 500 late 95 days, a 500 credit memo, 400 not yet due. Nothing is late."""
    buyer = _customer('Returned It')
    _late(_invoice(buyer, 500.00), 95)
    _invoice(buyer, -500.00)
    _late(_invoice(buyer, 400.00), -10)
    if paid_out:
        Cash.objects.create(**flow(paid_out), customer_id=buyer.pk)
    statement = customer_statement(buyer.pk)['statement']
    assert (statement['balance_due'], statement['days_past_due']) == (900.0 if paid_out else 400.0, days)


def test_what_an_overpaid_invoice_leaves_covers_the_oldest():
    buyer = _customer('Overpaid')
    _late(_invoice(buyer, 50.00), 95)
    _late(_invoice(buyer, 40.00), 35)
    Ledger.objects.filter(model_name='invoice', parent_id=_invoice(buyer, 100.00).pk).update(
        value_available=Decimal('-60.00'))
    assert customer_statement(buyer.pk)['statement']['days_past_due'] == 35


def test_payments_that_cancel_are_listed_though_nothing_is_owed():
    buyer = _customer('Cancels')
    for amount in ('30.00', '-30.00'):
        Cash.objects.create(**flow(amount), customer_id=buyer.pk)
    statement = customer_statement(buyer.pk)['statement']
    assert (len(statement['lines']), statement['credits'], statement['balance_due']) == (2, 0.0, 0.0)


def test_money_paid_to_a_customer_is_owed_but_never_late():
    buyer = _customer('Refunded')
    Cash.objects.create(type='cash-out', amount=Decimal('30.00'), customer_id=buyer.pk)
    statement = customer_statement(buyer.pk)['statement']
    assert (statement['balance_due'], statement['days_past_due']) == (30.0, 0)


def test_a_statement_keeps_the_label_and_widths_a_company_gave_it():
    own = _change().restate(OLD_FORM)
    columns, rows = own['form']['sections'][1]['columns'], own['form']['sections'][2]['rows']
    columns[0]['width'], rows[5]['label'] = '30%', 'Your credit'
    assert _direction().says_which_way(own) == own


def test_the_change_releases_the_notices_and_keeps_a_companys_own_words():
    from django.apps import apps
    from apps.core.models import Report
    shipped = _report('Statement', 'customer', _change().restate(OLD_FORM))
    own = _change().restate(OLD_FORM)
    own['statement']['comments'][0]['text'] = 'Pay us.'
    own = _report('Our Own Statement', 'customer', own)
    _release().forward(apps, None)
    comments = Report.objects.get(pk=shipped.pk).config['statement']['comments']
    assert comments == [*STATEMENT_COMMENTS[:-1], {'default': True, 'text': 'Our own thanks.'}]
    comments = Report.objects.get(pk=own.pk).config['statement']['comments']
    assert comments[0] == {'when': 'statement.days_past_due > 90', 'style': 'bold', 'text': 'Pay us.'}
    assert comments[1:4] == STATEMENT_COMMENTS[1:4]


def test_the_company_profile_loses_only_its_second_set_of_notices(receivables_settings):
    from django.apps import apps
    was = Setting.objects.get(pk=receivables_settings.pk).config
    Setting.objects.filter(pk=receivables_settings.pk).update(
        config={**was, 'receivables': {**was['receivables'], 'messages': {'heading_period_2': NO_SHIPPING}}})
    _release().forward(apps, None)
    assert Setting.objects.get(pk=receivables_settings.pk).config == was


def test_the_notices_are_worded_in_one_place():
    from apps.core.management.commands import seed_company_settings
    assert NO_SHIPPING not in Path(seed_company_settings.__file__).read_text()
    for bundle in BUNDLES:
        data = json.loads((BACKEND / bundle).read_text())
        profile = next(s['config'] for s in data['settings'] if s.get('purpose') == 'wc:company_profile')
        assert 'messages' not in profile['receivables'], bundle
        text = json.dumps([{**c, 'statement': None} for c in _configs(data)])
        assert NO_SHIPPING not in text, f'{bundle}: only a Statement says it'


def _configs(node):
    if isinstance(node, dict):
        if isinstance(node.get('config'), dict):
            yield node['config']
        for child in node.values():
            yield from _configs(child)
    elif isinstance(node, list):
        for child in node:
            yield from _configs(child)


@pytest.mark.parametrize('bundle', BUNDLES)
def test_the_bundles_ship_what_the_change_makes(bundle):
    text = (BACKEND / bundle).read_text()
    assert 'config.ship_to.' not in text
    assert '"when": "aging.' not in text
    for config in _configs(json.loads(text)):
        if (config.get('statement') or {}).get('comments'):
            assert config['statement']['comments'] == STATEMENT_COMMENTS
            assert _change().restate(config) == config == _release().released(config) == _direction().says_which_way(config)


def test_no_screen_names_a_ship_to_in_config():
    """Documents carry their ship-to in addresses; a requisition has none (its purchase does)."""
    assert 'config.ship_to.' not in (BACKEND / 'apps/core/layouts/layouts.json').read_text()


def test_a_stored_layout_loses_the_ship_to_it_cannot_fill():
    ship = {'title': 'ship_to', 'fields': [{'field': 'config.ship_to.company'}]}
    both = {'title': 'receiving', 'fields': [{'field': 'dt_received'}, {'field': 'config.ship_to.address1'}]}
    own = {'title': 'requisition', 'fields': [{'field': 'status'}]}
    config = {'layout': {'form': {'default': {'sections': [{'type': 'header', 'columns': [ship, both, own]}]}}}}
    got = _change().without_ship_to(config)
    assert got['layout']['form']['default']['sections'][0]['columns'] == [
        {'title': 'receiving', 'fields': [{'field': 'dt_received'}]}, own]
    assert _change().without_ship_to({'x': 1}) == {'x': 1}
