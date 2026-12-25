"""Reads beside the door answer only for rows the caller's role shows them.

The receivables reports (L2c-022), checkout pricing and a record's questions and answers (D2-03)
and a project's burndown (S2-008) took an id and read it whoever asked. Each now looks its record
up through visible_queryset, so a record outside the caller's rows answers like one that does
not exist.
"""
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Ledger
from apps.core.models import Action, Contact, Setting
from apps.core.services import access
from apps.docs.models import QuestionAnswer
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice
from apps.transactions.models.project import Project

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


# ── checkout pricing ──────────────────────────────────────────────────

def test_checkout_pricing_answers_only_for_an_invoice_the_caller_sees(world):
    own = Invoice.objects.create(customer_id=world['mine'].pk, rep_id=world['rep_org'].pk,
                                 security_level=1, totals={'amount': 10, 'tax': 1, 'shipping': 0})
    other = Invoice.objects.create(customer_id=world['theirs'].pk, security_level=1,
                                   totals={'amount': 70, 'tax': 7, 'shipping': 0})
    rep, admin = _client(world['rep']), _client(world['admin'])

    assert rep.get(f'/wcapi/cash/checkout-pricing/{other.pk}/').status_code == 404
    assert _data(rep.get(f'/wcapi/cash/checkout-pricing/{own.pk}/'))['totals']['amount'] == 10
    assert _data(admin.get(f'/wcapi/cash/checkout-pricing/{other.pk}/'))['totals']['amount'] == 70


# ── a record's questions and answers ──────────────────────────────────

def test_questions_answer_only_for_a_parent_and_rows_the_caller_sees(world):
    own = Invoice.objects.create(customer_id=world['mine'].pk, rep_id=world['rep_org'].pk, security_level=1)
    other = Invoice.objects.create(customer_id=world['theirs'].pk, security_level=1)
    for invoice in (own, other):
        QuestionAnswer.objects.create(parent_model='invoice', parent_id=invoice.pk, sequence=1,
                                      security_level=1)
    rep, admin = _client(world['rep']), _client(world['admin'])

    assert rep.get(f'/wcapi/_qa/invoice/{other.pk}/').status_code == 404
    # Their own invoice, but the rep role holds no block on the questions themselves.
    assert _data(rep.get(f'/wcapi/_qa/invoice/{own.pk}/')) == {'records': []}
    # An admin is not turned away. (The route's serializer names a field the model does not have,
    # so with a record to show it fails on its own account: reported, not this test's subject.)
    assert admin.get(f'/wcapi/_qa/invoice/{other.pk}/').status_code != 404
    assert admin.get('/wcapi/_qa/not_a_model/1/').status_code == 404


# ── a project's burndown ──────────────────────────────────────────────

def _burndown(response):
    data = _data(response)
    return data['data'] if 'data' in data else data


def test_burndown_answers_only_for_a_project_the_caller_sees(world):
    own = Project.objects.create(name='Ours', contact_id=world['rep'].pk, security_level=1)
    other = Project.objects.create(name='Theirs', security_level=1)
    for project in (own, other):
        Action.objects.create(project_id=project.pk, difficulty=2, percent_complete=50)
    rep, admin = _client(world['rep']), _client(world['admin'])
    customer = _client(Contact.objects.create(email='buyer@acme.example', role='customer',
                                              customer_id=world['mine'].pk))

    assert customer.get(f'/wcapi/_burndown/{own.pk}/').status_code == 404      # no block on project
    assert rep.get(f'/wcapi/_burndown/{other.pk}/').status_code == 404
    seen = rep.get(f'/wcapi/_burndown/{own.pk}/')
    assert seen.status_code == 200
    # The project is theirs to see; its Actions are not (the rep role holds no block on them here).
    assert _burndown(seen)['sprint'] == 'Ours' and _burndown(seen)['actions'] == []
    whole = _burndown(admin.get(f'/wcapi/_burndown/{other.pk}/'))
    assert whole['sprint'] == 'Theirs' and whole['total_points'] == 200 and whole['remaining_points'] == 100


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
