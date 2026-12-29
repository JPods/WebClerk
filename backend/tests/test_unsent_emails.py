"""Document emails that did not go (Bill, 2026-12-20, Q442 and Q443): the mail server failed, or the cash is not
money received from a customer. The person is told and can send each once. One the company turned off is not
kept, and nobody is told (Q836)."""
import json
import re
import secrets
import uuid
from decimal import Decimal

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.core.models import Contact, Setting
from apps.transactions.models import Cash, Invoice, Quote, QuoteLine
from apps.transactions.services import notify_email, unsent_emails
from common import outbound_mail

REAL = 'real@customer.test'
ADJUSTED = 'We have recorded an adjustment on your account. No money was paid or received. Amount: $50.00.'
pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def own_cache(settings):
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                                   'LOCATION': 'test-unsent-emails'}}
    from django.core.cache import cache
    cache.clear()


@pytest.fixture(autouse=True)
def commit_at_once(monkeypatch):
    from django.db import transaction
    monkeypatch.setattr(transaction, 'on_commit', lambda work, *a, **k: work())


@pytest.fixture
def buyer(db):
    return Contact.objects.create(email=REAL, name_first='Real', name_last='Buyer')


@pytest.fixture
def ann(db):
    person = Contact.objects.create(email='ann@staff.test', role='admin', is_staff=True, name_first='Ann')
    person.set_password(secrets.token_urlsafe(16))
    person.save()
    return person


def _automatic(on):
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': {'automatic': dict.fromkeys(('invoice', 'order', 'quote', 'cash'), on)}}
    company.save()


@pytest.fixture
def turned_off(db):
    _automatic(False)


@pytest.fixture
def mail_server(monkeypatch):
    """Out of reach until ``mail_server.up = True``."""
    class Server:
        up = False
    real = outbound_mail.send

    def send(**kw):
        if not Server.up:
            raise ConnectionRefusedError('no server')
        return real(**kw)
    monkeypatch.setattr(outbound_mail, 'send', send)
    return Server


def _client(person):
    client = APIClient()
    client.force_authenticate(user=Contact.objects.get(pk=person.pk))
    return client


def _quote(customer, buyer):
    quote = Quote.objects.create(customer=customer, contact_id=buyer.pk, purpose='Two benches', terms='N30')
    QuoteLine.objects.create(quote=quote, item={'id_num': 1}, quantity={'active': 1})
    return quote


def _release(person, quote):
    answer = _client(person).put(f'/wcapi/quote/{quote.pk}/', {'status': 'released'}, format='json')
    assert answer.status_code == 200, answer.content
    return answer


def _told(answer):
    return json.loads(answer.headers.get('X-WC-Email-Not-Sent', '{}'))


def _do(person, verb, body=None, of=None):
    return _client(person).post(f'/wcapi/contact/{(of or person).pk}/{verb}/', body or {}, format='json')


def _list(person):
    answer = _do(person, 'unsent_emails')
    assert answer.status_code == 200, answer.content
    return answer.json()['data']['result']


def _sent_lines(record):
    record.refresh_from_db()
    return [c['mgs'] for c in (record.comments or {}).get('public', []) if c.get('source') == 'email']


# ── the company's switch ─────────────────────────────────────────────

def test_it_starts_on_and_the_company_turns_it_off(ann, buyer, customer):
    assert [notify_email.automatic_email_on(m) for m in ('quote', 'order', 'cash')] == [True] * 3
    assert _client(ann).get('/wcapi/me/').json()['data']['automatic_email'] == {'invoice': False, 'order': True, 'quote': True, 'cash': True}
    assert _told(_release(ann, _quote(customer, buyer))) == {} and mail.outbox[0].to == [REAL]
    _automatic(False)
    assert _client(ann).get('/wcapi/me/').json()['data']['automatic_email'] == {'invoice': False, 'order': False, 'quote': False, 'cash': False}


@pytest.mark.parametrize('block', ['off', {'automatic': True}, {'automatic': False}, {'automatic': None},
                                   {'automatic': {'invoice': 'yes'}}, {'automatic': {'cash': None}},
                                   {'automatic': {'quote': 1}}, {'automatic': {'purchase': True}}])
def test_a_wrong_switch_is_refused(block):
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': block}
    with pytest.raises(ValidationError):
        company.save()


@pytest.mark.parametrize('on', [True, False, None])
def test_the_old_switch_is_refused_and_the_new_one_named(on):
    """It was saved, and nothing read it."""
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': {'automatic_invoice': on}}
    with pytest.raises(ValidationError, match='Set config.email.automatic.invoice to true or false'):
        company.save()


def test_the_profiles_older_email_keys_stay_and_do_not_decide():
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': {'provider': '', 'from_name': ''}}
    company.save()
    assert notify_email.automatic_email_on('quote') is True and notify_email.automatic_email_on('invoice') is False


def test_no_other_switch_is_left():
    from django.conf import settings
    assert [n for n in dir(settings) if n.startswith('EMAIL_') and n.endswith('_ENABLED')] == []


def test_turned_off_nothing_is_sent_kept_or_said(turned_off, ann, buyer, customer, invoice):
    quote = _quote(customer, buyer)
    assert _told(_release(ann, quote)) == {} and Quote.objects.get(pk=quote.pk).status == 'released'
    for method in ('check', 'write-off'):       # money received, and cash that would have waited for the person
        assert _told(_add(ann, invoice, amount='5', method=method)) == {}
    assert mail.outbox == [] and _list(ann)['emails'] == []


@pytest.mark.parametrize('off', ['quote', 'cash'])
def test_only_the_kind_that_is_off_is_left_out(off, mail_server, ann, buyer, customer, invoice):
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': {'automatic': {off: False}}}
    company.save()
    _release(ann, _quote(customer, buyer))
    _add(ann, invoice, amount='40', method='check')
    assert [e['model'] for e in _list(ann)['emails']] == [{'quote': 'cash', 'cash': 'quote'}[off]]


def test_a_failed_email_waits_and_the_person_is_told_and_can_send_once(mail_server, ann, buyer, customer):
    quote = _quote(customer, buyer)
    answer = _release(ann, quote)
    assert mail.outbox == [] and 'could not be sent' in _told(answer)['kept_to_send']
    (kept,) = _list(ann)['emails']
    assert (kept['model'], kept['id'], kept['why'], kept['to']) == ('quote', quote.pk, 'mail_failed', [REAL])
    assert kept['ida'] == str(quote.ida) and kept['subject'].startswith('Your Quote')
    assert REAL not in json.dumps(Contact.objects.get(pk=ann.pk).metadata)      # addresses are not stored

    failed = _do(ann, 'send_email', {'model': 'quote', 'record_id': quote.pk}).json()['data']['result']
    assert failed['sent'] is False and 'could not be sent' in failed['message'] and len(failed['emails']) == 1
    assert _sent_lines(quote) == []
    mail_server.up = True
    version = Contact.objects.get(pk=ann.pk).version
    sent = _do(ann, 'send_email', {'model': 'quote', 'record_id': quote.pk}).json()['data']['result']
    assert sent['sent'] is True and sent['emails'] == []
    assert [m.to for m in mail.outbox] == [[REAL]] and 'Two benches' in mail.outbox[0].body
    assert _sent_lines(quote) == [f'Emailed: {mail.outbox[0].subject}, to Real Buyer {REAL}']
    again = _do(ann, 'send_email', {'model': 'quote', 'record_id': quote.pk})
    assert again.status_code == 409 and len(mail.outbox) == 1 and len(_sent_lines(quote)) == 1
    assert Contact.objects.get(pk=ann.pk).version == version           # their own open form stays current


def test_it_never_stops_mail_a_person_asked_for(turned_off, ann):
    guest = Contact.objects.create(email='guest@customer.test', role='customer')
    from apps.sync.models import Connection
    Connection.objects.create(type='api', status='active', name='Outbound mail', config={'channel': 'smtp'})
    assert _do(ann, 'invite', of=guest).json()['data']['result']['sent'] is True
    APIClient().post('/wcapi/reset/', {'email': ann.email}, format='json')
    assert [m.to for m in mail.outbox] == [['guest@customer.test'], [ann.email]]


def test_many_saves_make_one_list(mail_server, ann, buyer, customer, monkeypatch):
    monkeypatch.setattr(unsent_emails, 'KEPT', 3)
    quotes = [_quote(customer, buyer) for _ in range(5)]
    for quote in quotes:
        _release(ann, quote)
    listed = _list(ann)
    assert [e['id'] for e in listed['emails']] == [q.pk for q in reversed(quotes[2:])] and listed['older'] == 2
    one = _do(ann, 'dismiss_email', {'model': 'quote', 'record_id': quotes[4].pk}).json()['data']['result']
    assert [e['id'] for e in one['emails']] == [quotes[3].pk, quotes[2].pk]
    cleared = _do(ann, 'dismiss_email', {'all': True}).json()['data']['result']
    assert (cleared['emails'], cleared['older']) == ([], 0) and mail.outbox == []


def test_a_document_is_listed_once(mail_server, ann, buyer, customer):
    quote = _quote(customer, buyer)
    for status in ('released', 'draft', 'released'):
        assert _client(ann).put(f'/wcapi/quote/{quote.pk}/', {'status': status}, format='json').status_code == 200
    assert len(_list(ann)['emails']) == 1


def test_the_list_is_ones_own(mail_server, ann, buyer, customer):
    bob = Contact.objects.create(email='bob@staff.test', role='sales')
    _release(ann, _quote(customer, buyer))
    assert _list(bob)['emails'] == []
    cleo = Contact.objects.create(email='cleo@staff.test', role='admin', is_staff=True)
    for verb in ('unsent_emails', 'send_email', 'dismiss_email'):
        assert _do(bob, verb, {'all': True}, of=ann).status_code == 404       # not a person they see (L9-005)
        assert _do(cleo, verb, {'all': True}, of=ann).status_code == 403      # one they see, and not themselves
    assert len(_list(ann)['emails']) == 1


def test_customers_agents_and_the_clock_are_not_told(mail_server, buyer, customer):
    from apps.core.services.door import Actor, acts
    run = acts(lambda actor, quote: notify_email.TransactionEmailService.notify(quote))
    for email, role in (('pat@customer.test', 'customer'), ('alice@1234.internal', 'agent')):
        person = Contact.objects.create(email=email, role=role)
        run(Actor(user=person), _quote(customer, buyer))
        assert not (Contact.objects.get(pk=person.pk).metadata or {}).get('unsent_emails')
    notify_email.TransactionEmailService.notify(_quote(customer, buyer))
    assert mail.outbox == []


def test_a_deleted_document_says_so(mail_server, ann, buyer, customer):
    quote = _quote(customer, buyer)
    _release(ann, quote)
    Quote.objects.filter(pk=quote.pk).delete()
    assert _list(ann)['emails'][0]['to'] == []
    sent = _do(ann, 'send_email', {'model': 'quote', 'record_id': quote.pk}).json()['data']['result']
    assert sent['sent'] is False and 'deleted' in sent['message'] and mail.outbox == []


def test_on_demo_data_send_follows_the_demo_rule(demo_data, mail_server, ann, buyer, customer):
    quote = _quote(customer, buyer)
    _release(ann, quote)
    mail_server.up = True
    press = lambda: _do(ann, 'send_email', {'model': 'quote', 'record_id': quote.pk})  # noqa: E731
    held = press()
    assert held.json()['data']['result']['sent'] is False and 'no_demo_address' in _told(held)
    assert len(_list(ann)['emails']) == 1 and mail.outbox == []
    assert _client(ann).patch('/wcapi/me/', {'demo_email': 'ann@mine.test'}, format='json').status_code == 200
    assert press().json()['data']['result']['sent'] is True
    assert [m.recipients() for m in mail.outbox] == [['ann@mine.test']]


def test_the_list_is_not_in_a_shipped_bundle():
    from apps.core.services.demo_bundle import strip_contact_history
    assert strip_contact_history({}, {'unsent_emails': [1], 'unsent_emails_older': 2}, {})[1] == {}


# ── cash: "Payment received" only for money received from a customer ─

def _complete(person, **kw):
    cash = Cash.objects.create(status='pending', **kw)
    answer = _client(person).put(f'/wcapi/cash/{cash.pk}/', {'status': 'complete'}, format='json')
    assert answer.status_code == 200, answer.content
    return cash, answer


def test_money_from_a_customer_goes_by_itself(ann, buyer, customer, chart_of_accounts):
    _, answer = _complete(ann, amount=Decimal('50'), method='check', customer=customer, contact_id=buyer.pk)
    assert _told(answer) == {} and mail.outbox[0].subject == 'Payment Received - Thank You'


@pytest.mark.parametrize('kind, says, never', [
    ('refund', ['Refund Sent to You', 'We have sent you a refund.', 'Amount we paid you: $50.00'], 'received'),
    ('vendor', ['Payment Sent to You', 'We have sent you a payment.', 'Amount we paid you: $50.00'], 'refund'),
    ('write-off', ['Adjustment to Your Account', ADJUSTED], 'write'),
    ('discount', ['Adjustment to Your Account', ADJUSTED], 'discount')])
def test_other_cash_waits_for_the_person_and_tells_the_truth(kind, says, never, ann, buyer, customer, vendor, chart_of_accounts):
    facts = {'refund': {'type': 'cash-out', 'amount': 50, 'customer': customer, 'method': 'check'},
             'vendor': {'type': 'cash-out', 'amount': 50, 'vendor': vendor, 'method': 'check'}}.get(
                 kind, {'amount': 50, 'customer': customer, 'method': kind})
    cash, answer = _complete(ann, contact_id=buyer.pk, **facts)
    assert mail.outbox == [] and 'kept_to_send' in _told(answer)
    (kept,) = _list(ann)['emails']
    assert kept['why'] == 'not_from_customer' and kept['to'] == [REAL]
    assert _sent_lines(cash) == []
    assert _do(ann, 'send_email', {'model': 'cash', 'record_id': cash.pk}).json()['data']['result']['sent'] is True
    (sent,) = mail.outbox
    assert _sent_lines(cash) == [f'Emailed: {sent.subject}, to Real Buyer {REAL}']
    for word in says:
        assert word in f'{sent.subject}\n{sent.body}', word
    body = f'{sent.subject}\n{sent.body}\n{sent.alternatives[0][0]}'.lower().replace('no money was paid or received', '')
    assert never not in body and 'none' not in sent.body.lower() and '$-' not in body


def test_money_back_from_a_vendor_waits(ann, buyer, vendor, chart_of_accounts):
    _complete(ann, type='cash-in', amount=50, vendor=vendor, contact_id=buyer.pk, method='check')
    assert mail.outbox == [] and 'vendor' in _list(ann)['emails'][0]['detail']


def test_empty_cash_says_nothing(buyer, customer):
    assert notify_email.TransactionEmailService.letter(Cash(customer=customer, contact_id=buyer.pk, amount=0)) is None


@pytest.mark.parametrize('on', [True, False])
def test_an_invoice_released_by_hand_is_governed_too(on, mail_server, ann, buyer, customer, chart_of_accounts):
    _automatic(on)
    invoice = Invoice.objects.create(customer=customer, contact_id=buyer.pk, status='open')
    invoice.status = Invoice.STATUS_RELEASED
    from apps.core.services.door import Actor, acts
    acts(lambda actor: invoice.save())(Actor(user=ann))
    assert mail.outbox == [] and [e['model'] for e in _list(ann)['emails']] == (['invoice'] if on else [])


# ── Add Cash (Q447) ──────────────────────────────────────────────────

@pytest.fixture
def invoice(customer, buyer, chart_of_accounts):
    return _with_balance(Invoice.objects.create(customer=customer, contact_id=buyer.pk, status='open'), 100)


def _with_balance(invoice, total):
    """Its totals as a released invoice of this size has them."""
    Invoice.objects.filter(pk=invoice.pk).update(totals={**(invoice.totals or {}), 'total': total, 'balance': total})
    invoice.refresh_from_db()
    return invoice


def _add(person, invoice, **body):
    answer = _client(person).post(f'/wcapi/invoice/{invoice.pk}/add_cash/', body, format='json')
    assert answer.status_code == 200, answer.content
    return answer


def test_add_cash_thanks_the_customer_once(ann, invoice):
    answer = _add(ann, invoice, amount='40', method='check')
    assert [m.subject for m in mail.outbox] == ['Payment Received - Thank You'] and _told(answer) == {}
    assert 'Amount: $40.00' in mail.outbox[0].body


def test_add_cash_tells_the_person_about_a_write_off_and_a_refund(ann, invoice, customer, buyer):
    assert 'adjustment' in _told(_add(ann, invoice, amount='5', method='write-off'))['kept_to_send']
    memo = _with_balance(Invoice.objects.create(customer=customer, contact_id=buyer.pk, status='open'), -30)
    assert 'refund' in _told(_add(ann, memo, amount='-30', method='check'))['kept_to_send']
    assert mail.outbox == [] and len(_list(ann)['emails']) == 2
    cash_id = _list(ann)['emails'][0]['id']
    assert _do(ann, 'send_email', {'model': 'cash', 'record_id': cash_id}).json()['data']['result']['sent']
    assert f'Credit memo: {memo.ida}' in mail.outbox[0].body and 'Invoice' not in mail.outbox[0].body


def test_an_agent_a_seed_and_an_import_email_nobody_about_cash(ann, buyer, customer, invoice):
    from apps.core.services import caused_by
    from apps.core.services.door import Actor, acts
    alice = Contact.objects.create(email='alice@1234.internal', role='agent', is_superuser=True, is_staff=True)
    _add(alice, invoice, amount='40', method='check')
    _complete(alice, amount=20, method='check', customer=customer, contact_id=buyer.pk)
    seeded = Cash.objects.create(amount=20, method='check', customer=customer, contact_id=buyer.pk, status='pending')
    seeded.status = 'complete'
    seeded.save()

    def load(actor):
        with caused_by.an_import():
            cash = Cash.objects.create(amount=20, method='check', customer=customer, contact_id=buyer.pk, status='pending')
            cash.status = 'complete'
            cash.save()
            Quote.objects.create(customer=customer, contact_id=buyer.pk)
    acts(load)(Actor(user=ann))
    assert mail.outbox == [] and _list(ann)['emails'] == []


def test_records_loaded_from_a_bundle_email_nobody(buyer, customer):
    from apps.core.services.record_import import import_records
    row = {'uuid': str(uuid.uuid4()), 'customer_id': customer.pk, 'contact_id': buyer.pk, 'status': 'planned'}
    made = import_records('transactions.Order', [row], match_on=('uuid',))
    assert made['created'] == 1, made
    assert mail.outbox == []


def test_a_card_the_gateway_charged_is_news_with_nobody_signed_in(buyer, customer):
    cash = Cash.objects.create(amount=20, method='card', customer=customer, contact_id=buyer.pk, status='processing',
                               gateway='spreedly', gateway_transaction_id='t-1')
    cash.status = 'complete'
    cash.save()
    assert [m.subject for m in mail.outbox] == ['Payment Received - Thank You']


# ── nothing false is said ────────────────────────────────────────────

def _body(record):
    service = notify_email.TransactionEmailService
    letter = service.letter(record)
    service.send(letter)
    return letter.subject, mail.outbox[-1].body


def test_a_credit_memo_asks_for_nothing(customer, buyer, chart_of_accounts):
    memo = _with_balance(Invoice.objects.create(customer=customer, contact_id=buyer.pk, purpose='Returned bench'), -75.5)
    subject, body = _body(memo)
    assert subject == f'Credit Memo - {memo.ida} Returned bench'
    for word in ('We have issued you a credit memo.', f'Credit memo: {memo.ida}', 'Credit to You: $75.50',
                 'You owe nothing on this credit memo.'):
        assert word in body
    assert 'payment' not in body.lower() and 'invoice' not in body.lower() and '-75' not in body


@pytest.mark.parametrize('total, balance', [(0, 0), (100, 0), (100, -20)])
def test_an_invoice_with_nothing_due_asks_for_no_payment(total, balance, customer, buyer, chart_of_accounts):
    invoice = Invoice.objects.create(customer=customer, contact_id=buyer.pk)
    invoice.totals = {'total': total, 'balance': balance}
    _, body = _body(invoice)
    assert 'Nothing is due on this invoice.' in body and 'make payment' not in body and 'Balance Due' not in body and '$-' not in body


@pytest.mark.parametrize('totals, says, never', [
    ({'total': 100, 'balance': 60}, 'The balance due on this invoice is now $60.00.', 'fully paid'),
    ({'total': 100, 'balance': 0}, 'This invoice is now fully paid.', 'balance due'),
    ({'total': 100, 'balance': 0, 'adjusted': 5}, 'We have received your payment.', 'fully paid'),
    ({'total': 100, 'balance': -10}, 'This invoice is now fully paid.', '$-'),
    ({}, 'We have received your payment.', 'fully paid')])
def test_a_payment_says_what_is_left(totals, says, never, customer, buyer, chart_of_accounts):
    invoice = Invoice.objects.create(customer=customer, contact_id=buyer.pk)
    invoice.totals = totals
    _, body = _body(Cash(amount=40, method='check', customer=customer, contact_id=buyer.pk, invoice=invoice))
    assert says in body and never not in body


@pytest.mark.parametrize('model', ['Quote', 'Order'])
def test_a_quote_and_an_order_show_a_credit_as_one_and_promise_nothing(model, customer, buyer):
    from apps.transactions import models
    record = getattr(models, model).objects.create(customer=customer, contact_id=buyer.pk)
    mail.outbox.clear()
    record.totals = {'total': -12}
    _, body = _body(record)
    assert 'Credit to You: $12.00' in body and 'Total Amount' not in body and '$-' not in body
    assert 'notified' not in body and 'keep you updated' not in body
    record.totals = {'total': 0}
    assert '$' not in _body(record)[1]


def test_the_migration_removes_one_key_and_nothing_else():
    import importlib
    from django.apps import apps
    company = Setting.objects.get(purpose='wc:company_profile')
    Setting.objects.filter(pk=company.pk).update(config={**(company.config or {}), 'email': {
        'provider': 'smtp', 'automatic': False, 'auto_send': {'cash_received': False}}})
    before = Setting.objects.filter(pk=company.pk).values().get()
    importlib.import_module('apps.core.migrations.0101_profile_drops_auto_send').drop(apps, None)
    after = Setting.objects.filter(pk=company.pk).values().get()
    del before['config']['email']['auto_send']
    assert after == before


def test_no_shipped_bundle_carries_auto_send():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    for path in [*root.glob('*bundle.json'), *(root / 'backend').glob('*bundle.json')]:
        profiles = re.findall(r'"purpose": "wc:company_profile"', path.read_text())
        assert profiles and '"shipping_notification"' not in path.read_text(), path.name
