"""The Customer Statement prints what the customer owes (Bill's lead, 2026-12-20).

Its invoice table printed no rows, and the server's own statement failed on any customer with a payment.
The browser's form draws the lines of the aged receivables report (customer_statement), so the two agree.
The past-due notices are written, one per age group, and held until Bill answers Q412.
"""
import datetime
import importlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from apps.accounts.models import Ledger
from apps.accounts.services.aged_receivables import aged_receivables_report, customer_statement
from apps.core.management.commands.seed_print_layouts import REPORT_LAYOUTS, STATEMENT_COMMENTS
from apps.core.models import Setting
from apps.transactions.models import Cash
from tests.helpers.auth import make_authenticated_client
from tests.test_settlement_from_journal import _customer, _invoice, _pay

pytestmark = pytest.mark.django_db
BACKEND = Path(__file__).resolve().parents[1]
BUNDLES = ('init-bundle.json', 'demo-bundle.json', 'settings-bundle.json')


def _change():
    return importlib.import_module('apps.core.migrations.0095_statement_lines_and_notices')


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
    assert (lines[late.ida]['type'], lines[late.ida]['original'], lines[late.ida]['balance']) == ('Inv', 40.0, 40.0)
    assert (lines[part.ida]['original'], lines[part.ida]['balance']) == (100.0, 75.0)
    assert (lines[loose.ida]['type'], lines[loose.ida]['balance']) == ('Pay', -5.0)
    assert lines[late.ida]['date'] == late.dt_created and lines[late.ida]['due'] == due
    assert statement['days_past_due'] == 75


def test_the_statement_adds_up_and_is_the_aged_receivables_report(owing):
    buyer = owing[0]
    statement = customer_statement(buyer.pk)['statement']
    ages = ('future', 'current', 'period_1', 'period_2', 'period_3')
    assert statement['balance_due'] == 110.0 == sum(line['balance'] for line in statement['lines'])
    assert sum(statement[age] for age in ages) == 110.0 and statement['period_3'] == 40.0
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


@pytest.mark.parametrize('name', ['Customer Statement', 'Vendor Statement'])
def test_the_servers_statement_prints_with_a_payment(name, owing):
    """It asked a Cash for its total; cash has an amount."""
    from apps.core.models import Report
    from apps.core.services.render_report import render_report
    from apps.orgs.models import OrgBase
    model = name.split()[0].lower()
    party = owing[0]
    if model == 'vendor':
        party = OrgBase.objects.create(company='Bill Vendor', org_type='vendor', is_active=True)
        Cash.objects.create(amount=Decimal('25.00'), vendor_id=party.pk)
    Report.objects.filter(name=name).delete()
    Report.objects.create(name=name, target_model=model, output_type='print', category='statement',
                          config={'template': name.lower().replace(' ', '_')})
    html = render_report(name, model, party.pk, fmt='html')['html']
    assert 'Recent Payments' in html and '25.00' in html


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
    new = fix.restate(OLD_FORM)
    shipped = {s['type']: s for s in REPORT_LAYOUTS[409]['sections']}
    sections = {s['type']: s for s in new['form']['sections']}
    assert sections['data_table'] == shipped['data_table'] and sections['totals'] == shipped['totals']
    assert sections['address_blocks']['columns'][0]['fields'][1]['field'] == 'statement.balance_due'
    assert new['statement']['comments'][-1] == {'default': True, 'text': 'Our own thanks.'}
    assert new['statement']['comments'][:-1] == STATEMENT_COMMENTS[:-1]
    assert fix.restate(new) == new
    listed = {'form': {'sections': [{'type': 'data_table', 'columns': [{'field': 'totals.balance'}]}]}}
    assert fix.restate(listed) == listed, 'a list of customers is not a statement'


def test_one_notice_an_age_group_held_until_bill_answers():
    assert [(r['when'], r['held']) for r in STATEMENT_COMMENTS if not r.get('default')] == [
        (f'statement.days_past_due > {days}', True) for days in (90, 60, 30, 0)]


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
            assert _change().restate(config) == config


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
