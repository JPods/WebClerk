"""Which documents email by themselves is the company's, one switch per model: config.email.automatic.<model>
(Bill, Q835: "make the automatic email from invoices a setting.company.config option set to false")."""
import importlib
import json
import time

import pytest
from django.core import mail
from django.core.management import call_command

from apps.core.models import Contact, Setting
from apps.core.models.setting_pydantic import AutomaticEmail
from apps.core.services.door import Actor
from apps.core.services.save import save_record
from apps.core.services.verbs import run_command
from apps.orgs.models import Customer
from apps.transactions.models import Invoice, InvoiceLine
from tests.shipped_reports import BACKEND

pytestmark = pytest.mark.django_db

STATUSES = ('planned', '', 'open')


@pytest.fixture
def ann(chart_of_accounts):
    person = Contact.objects.create(email='ann@staff.test', role='admin', is_staff=True, name_first='Ann')
    return Actor(user=person, kind='user', source='command')


def _switch(on):
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': {'automatic': {'invoice': on}}}
    company.save()


def _invoice(status):
    n = Contact.objects.count()
    buyer = Contact.objects.create(email=f'buyer{n}@customer.test', name_first='Real', name_last='Buyer')
    invoice = Invoice.objects.create(customer=Customer.objects.create(company=f'Buyer {n}'), contact_id=buyer.pk,
                                     terms='N30', status=status, finance={'sales_tax_rate': 0})
    InvoiceLine.objects.create(invoice=invoice, quantity={'staged': 1, 'active': 1}, price={'unit': 10, 'amount': 10})
    return invoice


def _post_one(ann, invoices):
    for invoice in invoices:
        run_command(ann, 'journalize', 'invoice', invoice.pk, {})


def _journalize_run(ann, invoices):
    from apps.accounts.services.journalize_report import post_selected
    out = post_selected(ann, 'invoice', [i.pk for i in invoices])
    assert out['refused'] == []


def _release(ann, invoices):
    for invoice in invoices:
        save_record(ann, {'status': 'released'}, model_key='invoice', record_id=invoice.pk)


WAYS = {'post': _post_one, 'run': _journalize_run, 'release': _release}


@pytest.mark.parametrize('way', WAYS)
@pytest.mark.parametrize('chosen', [None, False])
def test_off_or_never_chosen_sends_nothing(way, chosen, ann, django_capture_on_commit_callbacks):
    if chosen is not None:
        _switch(chosen)
    invoices = [_invoice(status) for status in STATUSES]
    with django_capture_on_commit_callbacks(execute=True):
        WAYS[way](ann, invoices)
    assert mail.outbox == []
    assert {Invoice.objects.get(pk=i.pk).status for i in invoices} == {'released'}


@pytest.mark.parametrize('way', WAYS)
def test_on_sends_one_for_each_invoice(way, ann, django_capture_on_commit_callbacks):
    _switch(True)
    invoices = [_invoice(status) for status in STATUSES]
    with django_capture_on_commit_callbacks(execute=True):
        WAYS[way](ann, invoices)
    assert sorted(m.subject for m in mail.outbox) == sorted(f'Invoice Sent - {i.ida}' for i in invoices)
    assert len({m.to[0] for m in mail.outbox}) == 3


def _made(model):
    """A document of each kind, by the act that emails it."""
    from apps.transactions.models import Cash, Order, Quote
    buyer = Contact.objects.create(email=f'{model}@customer.test', name_first='Real', name_last='Buyer')
    party = {'customer': Customer.objects.create(company='Buyer'), 'contact_id': buyer.pk}
    if model == 'order':
        return Order.objects.create(**party)
    made = {'invoice': lambda: Invoice.objects.create(status='planned', **party),
            'quote': lambda: Quote.objects.create(status='planned', **party),
            'cash': lambda: Cash.objects.create(status='processing', amount=10, method='card', gateway='spreedly',
                                                gateway_transaction_id='t-1', **party)}[model]()
    made.status = 'complete' if model == 'cash' else 'released'
    made.save()
    return made


@pytest.mark.parametrize('on', AutomaticEmail.model_fields)
def test_each_switch_governs_only_its_own_email(on, ann, django_capture_on_commit_callbacks):
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': {'automatic': {m: m == on for m in AutomaticEmail.model_fields}}}
    company.save()
    for model in AutomaticEmail.model_fields:
        with django_capture_on_commit_callbacks(execute=True):
            _made(model)
    assert [m.to for m in mail.outbox] == [[f'{on}@customer.test']]


# ── an email that was sent is one line in the document's public comments ──

def _public(record):
    record.refresh_from_db()
    assert not [c for c in record.comments.get('process', []) if 'mail' in c['mgs'].lower()]     # one record, not two
    return record.comments.get('public', [])


def _automatic(on):
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': {'automatic': dict.fromkeys(AutomaticEmail.model_fields, on)}}
    company.save()


@pytest.mark.parametrize('model', AutomaticEmail.model_fields)
def test_an_automatic_email_is_written_in_the_public_comments(model, ann, django_capture_on_commit_callbacks):
    _automatic(True)
    before = int(time.time() * 1000)
    with django_capture_on_commit_callbacks(execute=True):
        document = _made(model)
    line, = _public(document)
    assert line['mgs'] == f'Emailed: {mail.outbox[0].subject}, to Real Buyer' and '@' not in json.dumps(line)
    assert line['time'] and before <= line['data']['dt'] <= int(time.time() * 1000)


@pytest.mark.parametrize('model', AutomaticEmail.model_fields)
@pytest.mark.parametrize('why', ['off', 'failed', 'took none'])
def test_an_email_that_did_not_go_is_not_written(why, model, ann, monkeypatch, django_capture_on_commit_callbacks):
    from django.core.mail import EmailMultiAlternatives

    def send(_message, *_a, **_kw):
        if why == 'failed':
            raise ConnectionRefusedError('no server')
        return 0
    monkeypatch.setattr(EmailMultiAlternatives, 'send', send)
    _automatic(why != 'off')
    with django_capture_on_commit_callbacks(execute=True):
        document = _made(model)
    assert _public(document) == []


def test_a_contact_with_no_name_is_not_called_by_their_address():
    from apps.transactions.services.notify_email import to_whom
    nameless = Contact.objects.create(email='nameless@customer.test')
    assert to_whom(nameless) == to_whom(Contact(name_first='a@customer.test')) == "the customer's contact on file"
    assert to_whom(Contact(company='a@customer.test')) == "the customer's contact on file"
    assert to_whom(Contact(name_first='a@customer.test', company='Acme')) == 'Acme'
    assert to_whom(Contact(email='a@customer.test', company='Acme')) == 'Acme'


def test_a_line_that_cannot_be_written_does_not_call_the_email_unsent(ann, monkeypatch, django_capture_on_commit_callbacks):
    from apps.core.services import comment_stamp
    from apps.transactions.services import unsent_emails

    def broken(*_a, **_kw):
        raise RuntimeError('no')
    monkeypatch.setattr(comment_stamp, 'append_comment', broken)
    kept = []
    monkeypatch.setattr(unsent_emails, 'keep', lambda *a: kept.append(a))
    _automatic(True)
    with django_capture_on_commit_callbacks(execute=True):
        _made('quote')
    assert len(mail.outbox) == 1 and kept == []


def test_a_model_with_no_switch_has_no_automatic_email():
    from apps.transactions.services.notify_email import automatic_email_on
    with pytest.raises(ValueError, match='purchase has no automatic email'):
        automatic_email_on('purchase')


@pytest.mark.parametrize('name', ['init-bundle.json', 'demo-bundle.json', 'settings-bundle.json', '../settings-bundle.json'])
def test_every_package_ships_the_defaults_of_the_schema(name):
    profile, = (s for s in json.loads((BACKEND / name).read_text())['settings'] if s['purpose'] == 'wc:company_profile')
    assert profile['config']['email']['automatic'] == AutomaticEmail().model_dump()
    assert 'automatic_invoice' not in profile['config']['email']


def test_the_seeded_profile_has_the_defaults():
    Setting.objects.filter(purpose='wc:company_profile').delete()
    call_command('seed_company_settings')
    assert Setting.objects.get(purpose='wc:company_profile').config['email'] == {'automatic': AutomaticEmail().model_dump()}


# ── an installed database holds the one switch ───────────────────────

OFF = dict.fromkeys(('invoice', 'order', 'quote', 'cash'), False)
AS_TODAY = {'invoice': False, 'order': True, 'quote': True, 'cash': True}


def _migrate(config):
    from django.apps import apps
    company = Setting.objects.get(purpose='wc:company_profile')
    Setting.objects.filter(pk=company.pk).update(config=config)
    importlib.import_module('apps.core.migrations.0126_automatic_email_by_model').rewrite(apps, None)
    return Setting.objects.get(pk=company.pk).config


@pytest.mark.parametrize('email, becomes', [
    ({'provider': 'smtp', 'automatic': False}, {'provider': 'smtp', 'automatic': OFF}),
    ({'provider': 'smtp', 'automatic': True}, {'provider': 'smtp', 'automatic': AS_TODAY}),
    ({'provider': 'smtp'}, {'provider': 'smtp', 'automatic': AS_TODAY}),
    ({'automatic_invoice': True}, {'automatic': AS_TODAY}),
    ({'automatic': {'invoice': True}}, {'automatic': {'invoice': True}})])
def test_the_migration_gives_each_model_its_switch(email, becomes):
    after = _migrate({'tax': {'a': 1}, 'email': email})
    assert after == {'tax': {'a': 1}, 'email': becomes}
    Setting.objects.get(purpose='wc:company_profile').save()        # the door's check takes it


def test_the_migration_gives_a_profile_with_no_email_block_one():
    assert _migrate({'tax': {}}) == {'tax': {}, 'email': {'automatic': AS_TODAY}}


def test_the_migration_stops_on_a_value_it_does_not_know():
    with pytest.raises(ValueError, match='not true or false'):
        _migrate({'email': {'automatic': 'no'}})
