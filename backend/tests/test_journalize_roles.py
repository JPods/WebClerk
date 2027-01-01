"""Journalize and unjournalize on one record are accounting's and an admin's (Q553; review change 3).

A command was open to any role with one editable field on the record. A rep edits an invoice's
tags and status, so a rep, an agent and a sales login each posted an invoice to the general
ledger and reversed it, and the answer listed GL accounts with their debits and credits.
"""
import pytest

from apps.accounts.models import GlJournal, Term
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, InvoiceLine
from apps.transactions.services.journal_commands import UNJOURNALIZE_MODELS
from apps.transactions.services.pricing.totals_compute import recalculate_totals
from tests.command_roles import login, rep_of, result, run, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def released(shipped_access, chart_of_accounts):
    buyer = OrgBase.objects.create(company='Posting Buyer', org_type='customer', is_active=True,
                                   security_level=1)
    Term.objects.get_or_create(ida='N30', defaults={'name': 'N30', 'is_active': True})
    invoice = Invoice.objects.create(customer_id=buyer.pk, terms='N30', status='released',
                                     finance={'sales_tax_rate': 0}, security_level=1)
    InvoiceLine.objects.create(invoice=invoice, quantity={'active': 1},
                               price={'unit': 100.0, 'precision': 2}, cost={'unit': 0})
    recalculate_totals(invoice.pk, 'invoice')
    return buyer, invoice


def _client(role, buyer):
    return (rep_of(buyer) if role == 'rep' else login(role))[1]


@pytest.mark.parametrize('role', ['rep', 'agent', 'sales', 'support', 'production', 'warehouse'])
def test_journalize_is_refused_to_a_role_that_does_not_keep_the_books(released, role):
    buyer, invoice = released
    before = GlJournal.objects.count()

    refused = run(_client(role, buyer), 'invoice', invoice.pk, 'journalize')

    assert refused.status_code == 403, refused.content
    assert refused.json()['error']['code'] == 'command_not_permitted'
    assert 'accounting' in refused.json()['message']            # it says who to ask
    assert 'postings' not in refused.content.decode()
    assert GlJournal.objects.count() == before
    invoice.refresh_from_db()
    assert not invoice.dt_journaled


@pytest.mark.parametrize('role', ['rep', 'agent', 'sales'])
def test_unjournalize_is_refused_to_the_same_roles(released, role):
    buyer, invoice = released
    result(run(login('accounting')[1], 'invoice', invoice.pk, 'journalize'))
    posted = GlJournal.objects.count()

    refused = run(_client(role, buyer), 'invoice', invoice.pk, 'unjournalize', {'reason': 'a test of the gate'})

    assert refused.status_code == 403, refused.content
    assert refused.json()['error']['code'] == 'command_not_permitted'
    assert GlJournal.objects.count() == posted                  # nothing reversed
    invoice.refresh_from_db()
    assert invoice.dt_journaled


@pytest.mark.parametrize('role', ['accounting', 'admin'])
def test_those_who_keep_the_books_post_and_reverse(released, role):
    _buyer, invoice = released
    client = login(role)[1]

    posted = result(run(client, 'invoice', invoice.pk, 'journalize'))
    assert posted['created'] == 2 and {p['account'] for p in posted['postings']}
    assert sum(p['debit'] for p in posted['postings']) == sum(p['credit'] for p in posted['postings']) == 100.0

    undone = result(run(client, 'invoice', invoice.pk, 'unjournalize', {'reason': 'a test of the gate'}))
    assert undone['reversed'] == 2


def test_every_model_that_posts_holds_both_commands_to_the_accounting_roles():
    from apps.core.services import access
    from apps.core.services.verbs import COMMANDS
    pairs = [(m, v) for (m, v) in COMMANDS if v in ('journalize', 'unjournalize')]
    assert {m for m, v in pairs if v == 'unjournalize'} == set(UNJOURNALIZE_MODELS)
    assert {m for m, v in pairs if v == 'journalize'} == {'invoice', 'cash', 'receipt', 'workorder'}
    for pair in pairs:
        assert COMMANDS[pair]['roles'] == access.ACCOUNTING_ROLES, pair


def test_a_page_is_told_who_may_post_from_the_same_list(released):
    """L2c-040: the preview and the Journalize report say whether this person may post, by the command's own roles."""
    from apps.accounts.services.journalize_report import executor
    from apps.core.services.door import Actor, acts
    from apps.core.services.verbs import open_to
    from apps.transactions.services.journal_preview import journal_preview
    _, invoice = released
    preview = acts(lambda actor: journal_preview(type('Ctx', (), {'model_key': 'invoice', 'obj': invoice})()))
    for role, may in (('accounting', True), ('admin', True), ('sales', False), ('warehouse', False)):
        actor = Actor(user=login(role)[0], kind='user')
        assert open_to(actor, 'journalize', 'invoice') is may, role
        assert preview(actor)['may_post'] is may, role
    assert result(run(login('accounting')[1], 'invoice', invoice.pk, 'journal_preview'))['may_post'] is True
    assert executor('invoice')({}, Actor.system('test'))['may_post'] is True


def test_the_page_offers_the_models_a_role_journalizes(released):
    """All four to those who keep the books, none to anyone else, who still opens the page and reads it. One whose
    records the role does not read is not offered."""
    from apps.accounts.services.journalize_report import POSTING_MODELS, executor
    from apps.core.models import Setting
    from apps.core.services import access
    from apps.core.services.door import Actor
    offered = lambda role: executor('invoice')({}, Actor(user=login(role)[0], kind='user'))['journalizes']  # noqa: E731
    assert offered('accounting') == offered('admin') == list(POSTING_MODELS)
    for role in ('sales', 'support', 'production', 'warehouse'):
        assert offered(role) == [], role
    cash = Setting.objects.get(purpose='wc:model', parent_model='cash')
    cash.config['access']['roles']['accounting']['view'] = []
    Setting.objects.filter(pk=cash.pk).update(config=cash.config)
    access.clear_cache()
    assert offered('accounting') == ['invoice', 'receipt', 'workorder']
