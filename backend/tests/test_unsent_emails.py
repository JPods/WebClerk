"""Document emails that do not go by themselves (Bill, 2026-12-20, Q442 and Q443): the company turned
them off, or the cash is not money received from a customer. The person is told and can send each once."""
import json
import secrets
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
    company.config = {**(company.config or {}), 'email': {'automatic': on}}
    company.save()


@pytest.fixture
def turned_off(db):
    _automatic(False)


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


# ── the company's switch ─────────────────────────────────────────────

def test_it_starts_on_and_the_company_turns_it_off(ann, buyer, customer):
    assert notify_email.automatic_email_on() is notify_email.AUTOMATIC_EMAIL_STARTS is True
    assert _client(ann).get('/wcapi/me/').json()['data']['automatic_email'] is True
    assert _told(_release(ann, _quote(customer, buyer))) == {} and mail.outbox[0].to == [REAL]
    _automatic(False)
    assert _client(ann).get('/wcapi/me/').json()['data']['automatic_email'] is False


@pytest.mark.parametrize('block', [{'automatic': 'no'}, {'automatic': None}, 'off'])
def test_a_wrong_switch_is_refused(block):
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': block}
    with pytest.raises(ValidationError):
        company.save()


def test_the_profiles_older_email_keys_stay_and_do_not_decide():
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': {'provider': '', 'auto_send': {'invoice_created': False}}}
    company.save()
    assert notify_email.automatic_email_on() is True


def test_no_other_switch_is_left():
    from django.conf import settings
    assert [n for n in dir(settings) if n.startswith('EMAIL_') and n.endswith('_ENABLED')] == []


def test_turned_off_the_save_stands_and_the_person_is_told_and_can_send_once(turned_off, ann, buyer, customer):
    quote = _quote(customer, buyer)
    answer = _release(ann, quote)
    assert mail.outbox == [] and _told(answer) == {'kept_to_send': 'Your company has automatic email turned off.'}
    (kept,) = _list(ann)['emails']
    assert (kept['model'], kept['id'], kept['why'], kept['to']) == ('quote', quote.pk, 'company_off', [REAL])
    assert kept['ida'] == str(quote.ida) and kept['subject'].startswith('Quote Submitted')
    assert REAL not in json.dumps(Contact.objects.get(pk=ann.pk).metadata)      # addresses are not stored

    version = Contact.objects.get(pk=ann.pk).version
    sent = _do(ann, 'send_email', {'model': 'quote', 'record_id': quote.pk}).json()['data']['result']
    assert sent['sent'] is True and sent['emails'] == []
    assert [m.to for m in mail.outbox] == [[REAL]] and 'Two benches' in mail.outbox[0].body
    again = _do(ann, 'send_email', {'model': 'quote', 'record_id': quote.pk})
    assert again.status_code == 409 and len(mail.outbox) == 1
    assert Contact.objects.get(pk=ann.pk).version == version           # their own open form stays current


def test_it_never_stops_mail_a_person_asked_for(turned_off, ann):
    guest = Contact.objects.create(email='guest@customer.test', role='customer')
    assert _do(ann, 'invite', of=guest).json()['data']['result']['sent'] is True
    APIClient().post('/wcapi/reset/', {'email': ann.email}, format='json')
    assert [m.to for m in mail.outbox] == [['guest@customer.test'], [ann.email]]


def test_many_saves_make_one_list(turned_off, ann, buyer, customer, monkeypatch):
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


def test_a_document_is_listed_once(turned_off, ann, buyer, customer):
    quote = _quote(customer, buyer)
    for status in ('released', 'draft', 'released'):
        assert _client(ann).put(f'/wcapi/quote/{quote.pk}/', {'status': status}, format='json').status_code == 200
    assert len(_list(ann)['emails']) == 1


def test_the_list_is_ones_own(turned_off, ann, buyer, customer):
    bob = Contact.objects.create(email='bob@staff.test', role='sales')
    _release(ann, _quote(customer, buyer))
    assert _list(bob)['emails'] == []
    for verb in ('unsent_emails', 'send_email', 'dismiss_email'):
        assert _do(bob, verb, {'all': True}, of=ann).status_code == 403
    assert len(_list(ann)['emails']) == 1


def test_customers_agents_and_the_clock_are_not_told(turned_off, buyer, customer):
    from apps.core.services.door import Actor, acts
    run = acts(lambda actor, quote: notify_email.TransactionEmailService.notify(quote))
    for email, role in (('pat@customer.test', 'customer'), ('alice@1234.internal', 'agent')):
        person = Contact.objects.create(email=email, role=role)
        run(Actor(user=person), _quote(customer, buyer))
        assert not (Contact.objects.get(pk=person.pk).metadata or {}).get('unsent_emails')
    notify_email.TransactionEmailService.notify(_quote(customer, buyer))
    assert mail.outbox == []


def test_a_deleted_document_says_so(turned_off, ann, buyer, customer):
    quote = _quote(customer, buyer)
    _release(ann, quote)
    Quote.objects.filter(pk=quote.pk).delete()
    assert _list(ann)['emails'][0]['to'] == []
    sent = _do(ann, 'send_email', {'model': 'quote', 'record_id': quote.pk}).json()['data']['result']
    assert sent['sent'] is False and 'deleted' in sent['message'] and mail.outbox == []


def test_a_failed_email_is_kept_and_said(ann, buyer, customer, monkeypatch):
    def refuse(**_kw):
        raise ConnectionRefusedError('no server')
    monkeypatch.setattr(outbound_mail, 'send', refuse)
    quote = _quote(customer, buyer)
    assert 'could not be sent' in _told(_release(ann, quote))['kept_to_send']
    failed = _do(ann, 'send_email', {'model': 'quote', 'record_id': quote.pk}).json()['data']['result']
    assert failed['sent'] is False and 'could not be sent' in failed['message'] and len(failed['emails']) == 1


def test_on_demo_data_send_follows_the_demo_rule(demo_data, ann, buyer, customer):
    demo_data.config = {**demo_data.config, 'email': {'automatic': False}}
    demo_data.save()
    quote = _quote(customer, buyer)
    _release(ann, quote)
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
    ('write-off', ['Adjustment to Your Account', 'No money was paid or received', 'Kind: write off', 'Amount: $50.00'], 'thank you'),
    ('discount', ['Adjustment to Your Account', 'Kind: discount'], 'thank you')])
def test_other_cash_waits_for_the_person_and_tells_the_truth(kind, says, never, ann, buyer, customer, vendor, chart_of_accounts):
    facts = {'refund': {'amount': -50, 'customer': customer, 'method': 'check'},
             'vendor': {'amount': -50, 'vendor': vendor, 'method': 'check'}}.get(
                 kind, {'amount': 50, 'customer': customer, 'method': kind})
    cash, answer = _complete(ann, contact_id=buyer.pk, **facts)
    assert mail.outbox == [] and 'kept_to_send' in _told(answer)
    (kept,) = _list(ann)['emails']
    assert kept['why'] == 'not_from_customer' and kept['to'] == [REAL]
    assert _do(ann, 'send_email', {'model': 'cash', 'record_id': cash.pk}).json()['data']['result']['sent'] is True
    (sent,) = mail.outbox
    for word in says:
        assert word in f'{sent.subject}\n{sent.body}', word
    body = sent.body.lower().replace('no money was paid or received', '')
    assert never not in body and 'none' not in body and '$-' not in body


def test_money_back_from_a_vendor_waits(ann, buyer, vendor, chart_of_accounts):
    _complete(ann, amount=50, vendor=vendor, contact_id=buyer.pk, method='check')
    assert mail.outbox == [] and 'vendor' in _list(ann)['emails'][0]['detail']


def test_empty_cash_says_nothing(buyer, customer):
    assert notify_email.TransactionEmailService.letter(Cash(customer=customer, contact_id=buyer.pk, amount=0)) is None


def test_an_invoice_released_by_hand_is_governed_too(turned_off, ann, buyer, customer, chart_of_accounts):
    invoice = Invoice.objects.create(customer=customer, contact_id=buyer.pk, status='open')
    invoice.status = Invoice.STATUS_RELEASED
    from apps.core.services.door import Actor, acts
    acts(lambda actor: invoice.save())(Actor(user=ann))
    assert mail.outbox == [] and _list(ann)['emails'][0]['model'] == 'invoice'
