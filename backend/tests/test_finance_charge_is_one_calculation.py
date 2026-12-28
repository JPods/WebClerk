"""Finance charges are made through the door by a named person, once a month, and the Statement prints
what would be charged (Q541; L2b-022, L2b-023)."""
import json
from datetime import date, datetime, timedelta, timezone
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from apps.accounts.models import GlJournal, Ledger
from apps.accounts.services.aged_receivables import aged_receivables_report
from apps.accounts.services.finance_charges import assess_finance_charges, finance_charges_due
from apps.core.models import Contact, Setting
from apps.core.services.door import Actor
from apps.orgs.models import Customer
from apps.transactions.models import Invoice, InvoiceLine

pytestmark = pytest.mark.django_db
TODAY = datetime.now(timezone.utc).date()


@pytest.fixture(autouse=True)
def books(chart_of_accounts):
    company = Setting.objects.get(purpose='wc:company_profile')
    Setting.objects.filter(pk=company.pk).update(config={**company.config, 'receivables': {
        'finance_charge_pct': 1.5, 'finance_charge_grace_days': 10, 'finance_charge_minimum': 1,
        'finance_charge_term': 'DOR'}})


@pytest.fixture
def person():
    return Contact.objects.create(email='books@seller.example', role='admin', name_first='Pat', name_last='Books')


def _late(customer, total, days):
    invoice = Invoice.objects.create(customer_id=customer.pk, terms='N30', status='released')
    InvoiceLine.objects.create(invoice=invoice, item={'description': 'Work'}, quantity={'active': 1}, price={'unit': total})
    Ledger.objects.filter(model_name='invoice', parent_id=invoice.pk).update(
        dt_due=datetime.now(timezone.utc) - timedelta(days=days))
    return invoice


def _finance(customer):
    row, = aged_receivables_report(TODAY, customer_ids=[customer.pk])['customers']
    return {line['number']: line['finance'] for line in row['lines']}


def test_the_statement_prints_what_is_then_charged_once(person):
    ann = Customer.objects.create(company='Ann')
    old, older, graced = _late(ann, 1000.0, 90), _late(ann, 50.0, 40), _late(ann, 300.0, 5)
    assert _finance(ann) == {old.ida: 15.0, older.ida: 0.75, graced.ida: 0}

    made, = assess_finance_charges(Actor(user=person, source='command'), TODAY)['charged']

    invoice = Invoice.objects.get(ida=made['invoice'])
    assert (made['charge'], made['invoices']) == (15.75, sorted([old.ida, older.ida]))
    assert (invoice.status, invoice.totals['total'], invoice.totals['tax'], invoice.terms) == ('released', 15.75, 0, 'DOR')
    assert (invoice.security_level, set(invoice.lines.values_list('security_level', flat=True))) == (1, {1})
    assert GlJournal.objects.filter(source_model='invoice', source_id=invoice.pk).exists()
    assert Ledger.objects.get(model_name='invoice', parent_id=invoice.pk).value_available == invoice.totals['total']
    assert 'Pat Books' in json.dumps(invoice.comments), 'the invoice names who made it'
    # A second run of the month charges nothing, and the Statement shows the charge as an invoice.
    again = assess_finance_charges(Actor(user=person, source='command'), TODAY)
    assert again['charged'] == [] and invoice.ida in again['skipped'][0]['reason']
    assert set(_finance(ann).values()) == {0}


def test_a_charge_is_not_charged_and_a_small_one_is_not_made(person):
    ann, bob = Customer.objects.create(company='Ann'), Customer.objects.create(company='Bob')
    charge, small = _late(ann, 500.0, 90), _late(bob, 20.0, 90)
    Invoice.objects.filter(pk=charge.pk).update(refs={'finance_charge': {'period': '2020-01'}})
    assert _finance(ann) == {charge.ida: 0} and _finance(bob) == {small.ida: 0}
    assert finance_charges_due(TODAY)['charged'] == []


def test_the_command_lists_and_makes_only_for_a_named_person(person):
    ann = Customer.objects.create(company='Ann')
    _late(ann, 1000.0, 90)
    before, out = Invoice.objects.count(), StringIO()
    call_command('assess_finance_charges', stdout=out)
    assert json.loads(out.getvalue())['charged'][0]['charge'] == 15.0
    with pytest.raises(CommandError):
        call_command('assess_finance_charges', '--apply', stdout=StringIO())
    assert Invoice.objects.count() == before
    call_command('assess_finance_charges', '--apply', '--by', person.email, stdout=StringIO())
    assert Invoice.objects.count() == before + 1
