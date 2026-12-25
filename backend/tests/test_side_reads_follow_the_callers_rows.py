"""Reads beside the door answer only for rows the caller's role shows them.

The receivables reports (L2c-022), checkout pricing and a record's questions and answers (D2-03)
and a project's burndown (S2-008) took an id and read it whoever asked. Each now looks its record
up through visible_queryset, so a record outside the caller's rows answers like one that does
not exist.
"""
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Ledger
from apps.core.models import Contact, Setting
from apps.core.services import access
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice

pytestmark = pytest.mark.django_db

OWN_REP = {'rep_id__in': '$user.org_ids.rep'}


def _grant(model_key, role, block):
    setting = Setting.objects.get(purpose='wc:model', parent_model=model_key)
    config = dict(setting.config)
    config['access'] = {**config['access'], 'roles': {**config['access']['roles'], role: block}}
    setting.config = config
    setting.save()


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _data(response):
    """What a route answered with, inside the response envelope or bare."""
    body = response.json()
    return body['data'] if isinstance(body.get('data'), dict) else body


@pytest.fixture
def world():
    """A rep who is shown their own customers, invoices and projects, and an admin."""
    read_own = {'view': ['id', 'ida', 'status'], 'edit': [], 'scope': OWN_REP,
                'create': False, 'delete': False}
    for model_key in ('customer', 'invoice'):
        _grant(model_key, 'rep', read_own)
    _grant('project', 'rep', {**read_own, 'scope': {'contact_id': '$user.contact_id'}})
    access.clear_cache()
    rep_org = OrgBase.objects.create(company='Rep Co', org_type='rep')
    rep = Contact.objects.create(email='rep@repco.example', role='rep', rep_id=rep_org.pk)
    admin = Contact.objects.create(email='admin@seller.example', role='admin')
    mine = OrgBase.objects.create(company='Acme', org_type='customer', rep_id=rep_org.pk, security_level=1)
    theirs = OrgBase.objects.create(company='Globex', org_type='customer', security_level=1)
    yield {'rep': rep, 'admin': admin, 'rep_org': rep_org, 'mine': mine, 'theirs': theirs}
    access.clear_cache()


# ── receivables ───────────────────────────────────────────────────────

@pytest.fixture
def receivables(world):
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**company.config, 'receivables': {
        **company.config.get('receivables', {}), 'finance_charge_pct': 1.5,
        'finance_charge_grace_days': 10, 'finance_charge_minimum': 1, 'finance_charge_term': 'N30'}}
    company.save()
    from decimal import Decimal
    from apps.accounts.services.terms_ledger import create_ledger_records
    for org, value in ((world['mine'], 100), (world['theirs'], 700)):
        invoice = Invoice.objects.create(customer_id=org.pk, security_level=1, totals={'total': value})
        assert create_ledger_records(invoice, Decimal(value), None)      # rows as the writer stores them
    return world


def _customers(response):
    assert response.status_code == 200, response.content
    return {row['id'] for row in _data(response)['customers']}


def test_a_role_with_no_block_on_the_ledger_reads_no_ones_receivables(receivables):
    rep, world = _client(receivables['rep']), receivables
    assert _customers(rep.get('/wcapi/reports/aged_receivables/')) == set()
    assert rep.get(f'/wcapi/reports/aged_receivables/?customer_id={world["theirs"].pk}').status_code == 404
    assert rep.get(f'/wcapi/reports/statement/{world["theirs"].pk}/').status_code == 404
    assert rep.get(f'/wcapi/reports/statement/{world["mine"].pk}/').status_code == 404


def test_a_role_shown_some_customers_reads_only_their_receivables(receivables):
    world = receivables
    _grant('ledger', 'rep', {'view': ['id'], 'edit': [], 'scope': {}, 'create': False, 'delete': False})
    access.clear_cache()
    rep = _client(world['rep'])

    assert _customers(rep.get('/wcapi/reports/aged_receivables/')) == {world['mine'].pk}
    assert rep.get(f'/wcapi/reports/aged_receivables/?customer_id={world["theirs"].pk}').status_code == 404
    assert rep.get(f'/wcapi/reports/statement/{world["theirs"].pk}/').status_code == 404
    own = rep.get(f'/wcapi/reports/statement/{world["mine"].pk}/')
    assert own.status_code == 200 and _customers(own) == {world['mine'].pk}


def test_an_admin_still_reads_every_customers_receivables(receivables):
    world, admin = receivables, _client(receivables['admin'])
    assert _customers(admin.get('/wcapi/reports/aged_receivables/')) == {world['mine'].pk, world['theirs'].pk}
    assert _customers(admin.get(f'/wcapi/reports/statement/{world["theirs"].pk}/')) == {world['theirs'].pk}


def test_an_accounting_login_reads_every_customers_receivables(receivables):
    world = receivables
    for model_key in ('customer', 'ledger'):          # as the shipped lists give an employee: every row
        _grant(model_key, 'accounting', {'view': ['id'], 'edit': [], 'scope': {}, 'create': False, 'delete': False})
    access.clear_cache()
    books = _client(Contact.objects.create(email='books@seller.example', role='accounting'))
    assert _customers(books.get('/wcapi/reports/aged_receivables/')) == {world['mine'].pk, world['theirs'].pk}
    assert _customers(books.get(f'/wcapi/reports/statement/{world["theirs"].pk}/')) == {world['theirs'].pk}


def test_a_ledger_row_is_stored_at_its_partys_level(world):
    from decimal import Decimal
    from apps.accounts.services.terms_ledger import create_ledger_records, record_cash
    held = OrgBase.objects.create(company='Initech', org_type='customer', security_level=3)
    for org in (world['mine'], held):
        invoice = Invoice.objects.create(customer_id=org.pk, security_level=1, totals={'total': 10})
        owed = create_ledger_records(invoice, Decimal(10), None)
        paid = record_cash(invoice, Decimal(4), None)
        assert {row.security_level for row in (*owed, paid)} == {org.security_level}


def test_stored_rows_are_given_their_partys_level_once():
    import importlib
    from django.apps import apps
    migration = importlib.import_module('apps.accounts.migrations.0027_ledger_rows_take_their_partys_level')
    held = OrgBase.objects.create(company='Initech', org_type='customer', security_level=3)
    payee = Contact.objects.create(email='filer@seller.example', role='sales', security_level=2)
    of_org = Ledger.objects.create(source='AR', org_id=held.pk, value_original=1, value_available=1)
    of_person = Ledger.objects.create(source='AP', contact_id=payee.pk, value_original=1, value_available=1)
    of_no_one = Ledger.objects.create(source='AR', value_original=1, value_available=1)
    set_by_hand = Ledger.objects.create(source='AR', org_id=held.pk, value_original=1, value_available=1,
                                        security_level=5)
    assert of_org.security_level == 0

    migration.forward(apps, None)

    levels = dict(Ledger.objects.values_list('pk', 'security_level'))
    assert [levels[r.pk] for r in (of_org, of_person, of_no_one, set_by_hand)] == [3, 2, 1, 5]


def test_as_shipped_an_agent_reads_no_ones_receivables_and_accounting_reads_them(receivables):
    """Ledger rows are stored at their party's level, which an agent reads; with the ledger block
    the bundles gave it, an agent read every customer's aging. The shipped lists give it none."""
    import json
    from pathlib import Path
    world = receivables
    shipped = {s['parent_model']: s['config']['access']
               for s in json.loads((Path(__file__).resolve().parents[1] / 'init-bundle.json').read_text())['settings']
               if s.get('purpose') == 'wc:model' and s.get('parent_model') in ('ledger', 'customer')}
    for model_key, acc in shipped.items():
        setting = Setting.objects.get(purpose='wc:model', parent_model=model_key)
        setting.config = {**setting.config, 'access': acc}
        setting.save()
    access.clear_cache()
    agent = _client(Contact.objects.create(email='agent@seller.example', role='agent'))
    assert _customers(agent.get('/wcapi/reports/aged_receivables/')) == set()
    assert agent.get(f'/wcapi/reports/statement/{world["mine"].pk}/').status_code == 404
    listed = agent.get('/wcapi/ledger/')
    assert listed.status_code in (403, 404) or not _data(listed).get('results')
    books = _client(Contact.objects.create(email='books@seller.example', role='accounting'))
    assert _customers(books.get('/wcapi/reports/aged_receivables/')) == {world['mine'].pk, world['theirs'].pk}
