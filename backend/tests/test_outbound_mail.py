"""On demo data email goes to the tester's own address and to no one else (Bill, 2026-12-20)."""
import ast
import json
import pathlib
import re
import secrets
import smtplib

import pytest
from django.core import mail
from django.core.mail import EmailMessage
from rest_framework.test import APIClient

from apps.core.models import Contact, Setting
from apps.core.services import caused_by
from apps.core.services.door import Actor, acts
from common import outbound_mail
from common.mail_backend import ConnectionEmailBackend, NotThroughOutboundMail

BACKEND = pathlib.Path(__file__).resolve().parents[1]
HEADER = 'X-WC-Email-Not-Sent'
TESTER = 'tester@mine.test'
NO_DEMO_ADDRESS = outbound_mail.NO_DEMO_ADDRESS.format(kind='demo')
pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def own_cache(settings):
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                                   'LOCATION': 'test-outbound-mail'}}
    from django.core.cache import cache
    cache.clear()


def _person(email='ann@staff.test', demo='', role='admin', **kw):
    person = Contact.objects.create(email=email, role=role, name_first='Ann', is_staff=role == 'admin',
                                    prefs={'demo_email': demo} if demo else {}, **kw)
    person.set_password(secrets.token_urlsafe(16))
    person.save()
    return person


def _client(person):
    client = APIClient()
    client.force_authenticate(user=person)
    return client


@acts
def _send(actor, **kw):
    return outbound_mail.send(**{'subject': 'Hello', 'text': 'Body', 'to': ['real@customer.test'], **kw})


def _as(person, **kw):
    return _send(Actor(user=person), **kw)


def _everyone():
    return [a for m in mail.outbox for a in m.recipients()]


# ── who receives it ──────────────────────────────────────────────────

def test_on_demo_data_every_recipient_becomes_the_tester(demo_data):
    out = _as(_person(demo=TESTER), to=['a@customer.test', 'b@customer.test'], cc=['c@customer.test'],
              bcc=['d@customer.test'], html='<html><body class="x"><p>Hi</p></body></html>')
    assert out.sent and out.to == (TESTER,)
    (sent,) = mail.outbox
    assert (sent.to, sent.cc, sent.bcc, sent.recipients()) == ([TESTER], [], [], [TESTER])
    assert sent.subject == '[Demo] Hello'
    html = sent.alternatives[0][0]
    for body in (sent.body, html):
        assert all(f'{x}@customer.test' in body for x in 'abcd')
    assert html.index('<body class="x">') < html.index('Demo email.') < html.index('<p>Hi</p>')
    raw = sent.message()
    assert raw['To'] == TESTER and not raw['Cc'] and not raw['Bcc'] and not raw['Reply-To']


@pytest.mark.parametrize('kind', ['training', 'dev'])
def test_training_and_dev_data_follow_the_demo_rule(demo_data, settings, kind):
    settings.DATA_SET_KIND = kind
    demo_data.config = {**demo_data.config, 'data_set': {'kind': kind}}
    demo_data.save()
    assert outbound_mail.mode() == outbound_mail.DEMO
    assert outbound_mail.send(subject='x', text='x', to=['real@customer.test']).why == 'nobody_signed_in'
    held = _as(_person())
    assert held.why == 'no_demo_address' and held.message.startswith(f'This is {kind} data.')
    assert _as(_person('tom@staff.test', demo=TESTER), cc=['c@customer.test'], bcc=['d@customer.test']).sent
    assert _everyone() == [TESTER] and mail.outbox[0].subject == f'[{kind.title()}] Hello'
    assert 'c@customer.test' in mail.outbox[0].body and 'd@customer.test' in mail.outbox[0].body


def test_on_live_data_everyone_receives_it_as_written():
    out = _as(_person(demo=TESTER), cc=['c@customer.test'], bcc=['d@customer.test'], html='<p>Hi</p>')
    (sent,) = mail.outbox
    assert out.sent and (sent.to, sent.cc, sent.bcc) == (['real@customer.test'], ['c@customer.test'], ['d@customer.test'])
    assert (sent.subject, sent.body, sent.alternatives[0][0]) == ('Hello', 'Body', '<p>Hi</p>')
    assert outbound_mail.send(subject='Night job', text='x', to=['real@customer.test']).sent


def test_without_a_demo_address_nothing_is_sent(demo_data):
    out = _as(_person())
    assert (out.sent, out.why, out.message) == (False, 'no_demo_address', NO_DEMO_ADDRESS)
    assert mail.outbox == []


def test_without_a_signed_in_person_nothing_is_sent(demo_data):
    _person(demo=TESTER)
    out = outbound_mail.send(subject='Night job', text='x', to=['real@customer.test'])
    assert (out.sent, out.why) == (False, 'nobody_signed_in') and mail.outbox == []


@pytest.mark.parametrize('server, database', [('demo', None), ('demo', 'live'), ('live', 'demo'),
                                              ('demo', 'training'), ('production', 'demo')])
def test_when_the_two_disagree_nothing_is_sent_and_it_says_why(settings, server, database):
    settings.DATA_SET_KIND = server
    if database:
        company = Setting.objects.get(purpose='wc:company_profile')
        company.config = {**(company.config or {}), 'data_set': {'kind': database}}
        company.save()
    out = _as(_person(demo=TESTER))
    assert (out.sent, out.why) == (False, 'data_set_unclear') and mail.outbox == []
    assert repr(server) in out.message and repr(database or 'nothing') in out.message


def test_an_agent_address_is_never_mailed(demo_data):
    ann = _person(demo=TESTER)
    assert _as(ann, to=['alice@1234.internal']).why == 'no_recipient' and mail.outbox == []
    assert _as(ann, to=['alice@1234.internal', 'real@customer.test']).sent
    assert '.internal' not in mail.outbox[0].body


# ── one way out ──────────────────────────────────────────────────────

def test_the_mail_server_takes_nothing_that_came_another_way(monkeypatch):
    monkeypatch.setattr(smtplib.SMTP, 'connect', lambda *a, **k: pytest.fail('reached the mail server'))
    stray = EmailMessage('Hello', 'x', 'from@x.test', ['real@customer.test'], connection=ConnectionEmailBackend())
    with pytest.raises(NotThroughOutboundMail):
        stray.send()
    quiet = ConnectionEmailBackend(fail_silently=True)
    assert quiet.send_messages([stray]) == 0


def test_settings_name_the_one_backend():
    text = (BACKEND / 'webclerk3_api' / 'settings.py').read_text()
    assert re.findall(r'^\s*EMAIL_BACKEND\s*=\s*(.+)$', text, re.M) == ["'common.mail_backend.ConnectionEmailBackend'"]


#: What sends mail by itself. Only outbound_mail.py and the backend behind it may name one.
SENDERS = {'smtplib', 'aiosmtplib', 'sendgrid', 'mailgun', 'postmarker', 'postmark', 'resend', 'yagmail',
           'mailjet_rest', 'anymail', 'mailchimp_transactional', 'sparkpost', 'redmail', 'email.mime', 'imaplib'}
DJANGO_SENDERS = {'send_mail', 'send_mass_mail', 'mail_admins', 'mail_managers', 'email_user',
                  'EmailMessage', 'EmailMultiAlternatives', 'get_connection', 'PasswordResetForm', 'AdminEmailHandler'}
ALLOWED = {'common/outbound_mail.py', 'common/mail_backend.py'}


def _senders(source):
    """Names in this source that send mail."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            base = [getattr(node, 'module', None) or ''] if isinstance(node, ast.ImportFrom) else []
            names = base + [f'{base[0]}.{a.name}' if base else a.name for a in node.names]
            found |= {n for n in names if n.startswith('django.core.mail')
                      or any(n == s or n.startswith(s + '.') for s in SENDERS)
                      or n.rsplit('.', 1)[-1] in DJANGO_SENDERS}
        elif isinstance(node, ast.Attribute) and node.attr in DJANGO_SENDERS:
            found.add(node.attr)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            word = node.value.strip()
            if re.search(r'(^|/)(sendmail|msmtp|mailx|mutt)$', word) or word in SENDERS \
                    or re.search(r'api\.(sendgrid|mailgun|postmarkapp|resend)\.', word) or word.startswith('django.core.mail'):
                found.add(word)
    return found


def test_no_other_module_sends_mail():
    strays = {}
    for path in BACKEND.rglob('*.py'):
        name = path.relative_to(BACKEND).as_posix()
        if name in ALLOWED or name.startswith(('tests/', 'venv/', 'archive/')) or '/tests/' in name:
            continue
        if found := _senders(path.read_text()):
            strays[name] = sorted(found)
    assert strays == {}, 'send it with common.outbound_mail.send'


@pytest.mark.parametrize('source', [
    'from django.core.mail import send_mail', 'from django.core import mail', 'import django.core.mail as m',
    'import smtplib', 'from smtplib import SMTP', 'user.email_user("a", "b")', 'import sendgrid',
    '__import__("smtplib")', 'run(["/usr/sbin/sendmail", "-t"])',
    'from django.contrib.auth.forms import PasswordResetForm'])
def test_a_new_sender_would_be_found(source):
    assert _senders(source)


# ── the person on the screen ─────────────────────────────────────────

@pytest.fixture
def commit_at_once(monkeypatch):
    """After-commit work runs inside the request, as it does outside a test's transaction."""
    from django.db import transaction
    monkeypatch.setattr(transaction, 'on_commit', lambda work, *a, **k: work())


@pytest.fixture
def buyer(db):
    return Contact.objects.create(email='real@customer.test', name_first='Real', name_last='Buyer')


def _release(person, buyer, customer):
    """The person releases a quote on the screen, which mails its contact."""
    from apps.transactions.models import Quote, QuoteLine
    quote = Quote.objects.create(customer=customer, contact_id=buyer.pk, purpose='Two benches & a table', terms='N30')
    QuoteLine.objects.create(quote=quote, item={'id_num': 1}, quantity={'active': 1})
    return _client(person).put(f'/wcapi/quote/{quote.pk}/', {'status': 'released'}, format='json')


def _told(answer):
    return json.loads(answer.headers[HEADER]) if HEADER in answer.headers else {}


def test_a_save_succeeds_and_says_no_email_goes_out(demo_data, customer, buyer, commit_at_once):
    answer = _release(_person(), buyer, customer)
    assert answer.status_code == 200, answer.content
    assert mail.outbox == [] and _told(answer) == {'no_demo_address': NO_DEMO_ADDRESS}


def test_the_email_of_a_save_comes_to_the_one_who_saved(demo_data, customer, buyer, commit_at_once, settings):
    settings.EMAIL_BCC_ADMIN, settings.EMAIL_ADMIN_RECIPIENT = True, 'boss@company.test'
    settings.EMAIL_ADDITIONAL_RECIPIENTS = 'desk@company.test'
    _person('other@staff.test', demo='other@mine.test')
    answer = _release(_person(demo=TESTER), buyer, customer)
    assert answer.status_code == 200 and _told(answer) == {}
    assert _everyone() == [TESTER]
    body = mail.outbox[0].body
    assert all(a in body for a in ('real@customer.test', 'desk@company.test', 'boss@company.test'))
    assert 'Two benches & a table' in body and 'font-family' not in body


def test_a_person_is_not_carried_into_the_next_request(demo_data, customer, buyer, commit_at_once):
    _release(_person(demo=TESTER), buyer, customer)
    assert caused_by.person_id() is None
    assert outbound_mail.send(subject='x', text='x', to=['real@customer.test']).why == 'nobody_signed_in'


def test_each_person_fills_in_their_own_address(demo_data):
    ann = _person()
    Contact.objects.filter(pk=ann.pk).update(prefs={'tags': ['kept']})
    client = _client(Contact.objects.get(pk=ann.pk))
    me = client.get('/wcapi/me/').json()['data']
    assert me['demo_email'] == {'mode': 'demo', 'address': '', 'why': 'no_demo_address',
                                'message': NO_DEMO_ADDRESS}
    for bad in ('no address', 'a@x.test, b@x.test', 'alice@1234.internal'):
        refused = client.patch('/wcapi/me/', {'demo_email': bad}, format='json')
        assert refused.status_code == 400 and refused.json()['error']['code'] == 'not_an_address'
    saved = client.patch('/wcapi/me/', {'demo_email': f' {TESTER} '}, format='json')
    assert saved.status_code == 200 and saved.json()['data']['demo_email']['address'] == TESTER
    ann.refresh_from_db()
    assert ann.prefs['demo_email'] == TESTER and ann.prefs['tags'] == ['kept']
    assert client.patch('/wcapi/me/', {'demo_email': ''}, format='json').json()['data']['demo_email']['address'] == ''
    assert client.patch('/wcapi/me/', {'role': 'admin'}, format='json').status_code == 400
    assert APIClient().patch('/wcapi/me/', {'demo_email': TESTER}, format='json').status_code in (401, 403)


def test_a_customers_own_login_fills_it_in_too(demo_data, customer):
    buyer = _person('pat@customer.test', role='customer', customer=customer)
    assert _client(buyer).patch('/wcapi/me/', {'demo_email': TESTER}, format='json').status_code == 200
    assert outbound_mail.demo_address(buyer.pk) == TESTER


@pytest.mark.parametrize('body', [{'prefs': {'demo_email': 'victim@customer.test'}},
                                  {'prefs.demo_email': 'victim@customer.test'}])
def test_nobody_fills_it_in_for_another(demo_data, body):
    boss, ann = _person('boss@staff.test', is_superuser=True), _person(demo=TESTER)
    refused = _client(boss).put(f'/wcapi/contact/{ann.pk}/', body, format='json')
    assert refused.status_code == 403 and 'prefs.demo_email' in str(refused.content)
    assert outbound_mail.demo_address(ann.pk) == TESTER
    with pytest.raises(Exception):
        _client(boss).post('/wcapi/contact/', {'email': 'new@staff.test', **body}, format='json').raise_for_status()
    assert not Contact.objects.filter(email='new@staff.test').exists()
    own = _client(boss).put(f'/wcapi/contact/{boss.pk}/', {'prefs': {'demo_email': 'boss@mine.test'}}, format='json')
    assert own.status_code == 200 and outbound_mail.demo_address(boss.pk) == 'boss@mine.test'


def test_the_address_is_not_in_a_shipped_demo_bundle():
    from apps.core.services.demo_bundle import strip_contact_history
    assert 'demo_email' not in strip_contact_history({}, {}, {'demo_email': TESTER})[2]


# ── every sender ─────────────────────────────────────────────────────

def test_a_forgotten_password_goes_to_the_accounts_own_demo_address(demo_data):
    with_one, without = _person('one@staff.test', demo=TESTER), _person('two@staff.test')
    client = APIClient()
    answers = [client.post('/wcapi/reset/', {'email': e}, format='json')
               for e in (with_one.email, without.email, 'nobody@nowhere.test')]
    assert _everyone() == [TESTER] and f'?c={with_one.pk}&' in mail.outbox[0].body
    # a stranger cannot tell the three apart
    assert len({(a.status_code, a.json()['message'], HEADER in a.headers) for a in answers}) == 1
    assert 'not live data' in answers[0].json()['message'] and HEADER not in answers[0].headers


def test_a_forgotten_password_when_the_two_disagree(settings):
    settings.DATA_SET_KIND = 'demo'
    ann = _person(demo=TESTER)
    answer = APIClient().post('/wcapi/reset/', {'email': ann.email}, format='json')
    assert mail.outbox == [] and 'not sending email' in answer.json()['message']


def test_an_invitation_on_demo_data(demo_data):
    guest = Contact.objects.create(email='guest@customer.test', role='customer')
    from apps.sync.models import Connection
    Connection.objects.create(type='api', status='active', name='Outbound mail', config={'channel': 'smtp'})
    invite = lambda who: _client(who).post(f'/wcapi/contact/{guest.pk}/invite/', {}, format='json')  # noqa: E731
    held = invite(_person())
    assert held.status_code == 200 and held.json()['data']['result']['why'] == 'no_demo_address'
    assert mail.outbox == [] and 'no_demo_address' in _told(held)
    assert invite(_person('tom@staff.test', demo=TESTER)).json()['data']['result']['sent'] is True
    assert _everyone() == [TESTER]


def test_a_visitors_form_link_is_not_sent_from_demo_data(demo_data):
    answer = APIClient().post('/wcapi/_inquiry/start/', {'site': 'market-hub', 'email': 'visitor@x.test', 'topic': 'T'},
                              format='json')
    assert answer.status_code == 503 and 'not sending email' in answer.json()['error']['details']['email'] and mail.outbox == []


def test_the_mail_login_test_says_why_it_sent_nothing(demo_data):
    from django.core.management import CommandError
    from apps.sync.management.commands.set_connection_login import Command
    with pytest.raises(CommandError, match='login is saved, but nothing was sent.*demo data'):
        Command()._send_test('real@customer.test')
    assert mail.outbox == []


def test_a_letter_on_demo_data(demo_data, customer, buyer):
    from apps.docs.models import Document
    from apps.transactions.models import Order
    from apps.communications.services.mail_merge import send_email
    letter = Document.objects.create(name='News', target_model='letter', config={'subject': 'News', 'body': 'Hello'})
    orders = [Order.objects.create(customer=customer, contact_id=buyer.pk) for _ in range(2)]
    mail.outbox.clear()
    run = acts(lambda actor: [send_email(actor, letter.pk, 'order', o.pk) for o in orders])
    held = run(Actor(user=_person()))
    assert [(h['sent'], h['error']) for h in held] == [(False, NO_DEMO_ADDRESS)] * 2
    assert mail.outbox == []
    assert [h['sent'] for h in run(Actor(user=_person('tom@staff.test', demo=TESTER)))] == [True, True]
    assert _everyone() == [TESTER, TESTER]
    orders[0].refresh_from_db()
    assert [c['to'] for c in orders[0].metadata['communications']] == [TESTER]


# ── documents: each template with a real record ──────────────────────

def _document(model, buyer, customer, **kw):
    from apps.transactions import models
    return getattr(models, model).objects.create(customer=customer, contact_id=buyer.pk, purpose='Two benches', **kw)


@pytest.mark.parametrize('model, says', [
    ('Quote', ['Your Quote', '$1250.50']),
    ('Order', ['Order Created', '$1250.50']),
    ('Invoice', ['Invoice Sent', 'Total Amount: $1250.50', 'Balance Due: $250.00']),
    ('Cash', ['Payment Received', 'Amount: $1000.50', 'check 4471', 'balance due on this invoice is now $250.00'])])
def test_each_document_email_carries_its_record(model, says, customer, buyer, chart_of_accounts):
    from datetime import datetime, timezone
    from apps.transactions.services.notify_email import TransactionEmailService as service
    totals = {'total': 1250.5, 'balance': 250.0}
    if model == 'Cash':
        from apps.transactions.models import Cash
        invoice = _document('Invoice', buyer, customer)
        invoice.totals = totals
        record = Cash(invoice=invoice, contact_id=buyer.pk, amount=1000.5, method='check 4471', purpose='Two benches')
        number, dated = invoice.ida, record.dt_cash
    else:
        record = _document(model, buyer, customer)
        record.totals = totals
        number, dated = record.ida, datetime.fromtimestamp(record.dt_created / 1000, tz=timezone.utc)
    mail.outbox.clear()
    assert service.send(service.letter(record)).sent
    (sent,) = mail.outbox
    assert sent.to == ['real@customer.test'] and not sent.subject.startswith('[Demo]')
    html = sent.alternatives[0][0]
    assert 'This is an automated message' in html          # the base template is found
    for word in [*says, 'Dear Real Buyer', str(number), f'{dated:%B} {dated.day}, {dated.year}']:
        assert word in sent.body, word
    assert 'None' not in sent.body and '()' not in sent.body


def test_a_payment_for_no_invoice_does_not_say_one_is_paid(customer, buyer):
    from apps.transactions.models import Cash
    from apps.transactions.services.notify_email import TransactionEmailService
    assert TransactionEmailService.send(TransactionEmailService.letter(Cash(contact_id=buyer.pk, amount=20))).sent
    assert 'invoice' not in mail.outbox[-1].body.lower()


def test_an_email_that_was_not_sent_is_not_sent_later(demo_data, customer, buyer, commit_at_once):
    """Nothing keeps it: filling in the address, or saving again, sends no old email."""
    from apps.core.models import Pending
    ann = _person()
    before = Pending.objects.filter(purpose__icontains='mail').count()
    made = _release(ann, buyer, customer)
    client = _client(Contact.objects.get(pk=ann.pk))
    assert client.patch('/wcapi/me/', {'demo_email': TESTER}, format='json').status_code == 200
    quote_id = made.json()['data']['id']
    assert client.put(f'/wcapi/quote/{quote_id}/', {'purpose': 'Again'}, format='json').status_code == 200
    assert mail.outbox == [] and Pending.objects.filter(purpose__icontains='mail').count() == before


# ── background tasks ─────────────────────────────────────────────────

def _worker_run(task, headers):
    """What caused_by does around a task that arrived with these headers. Called by name: sending
    celery's own signals here would also make it close this test's database connection."""
    task.push_request(headers=headers, is_eager=False, **headers)
    try:
        caused_by._take_up(task=task)
        try:
            return task.run()
        finally:
            caused_by._put_down(task=task)
    finally:
        task.pop_request()


def test_a_task_carries_the_person_who_started_it(demo_data):
    """Through a real queue and worker thread; what it mails goes to that person."""
    from celery import Celery
    from celery.contrib.testing.worker import start_worker
    app = Celery('outbound-mail-test', broker='memory://', backend='cache+memory://', set_as_current=False)

    @app.task(name='who')
    def who():
        return caused_by.person_id()

    @app.task(name='who_next')
    def who_next():                          # a task started by a task
        return who.delay().id

    ann = _person(demo=TESTER)
    start = acts(lambda actor, task: task.delay())
    with start_worker(app, perform_ping_check=False, pool='solo', shutdown_timeout=30):
        assert start(Actor(user=ann), who).get(timeout=20) == ann.pk
        assert app.AsyncResult(start(Actor(user=ann), who_next).get(timeout=20, disable_sync_subtasks=False)).get(timeout=20) == ann.pk
        assert who.delay().get(timeout=20) is None           # the clock's: nobody, and nobody left over


def test_what_a_task_mails(demo_data):
    from celery import shared_task

    @shared_task(name='test.mails')
    def mails():
        return outbound_mail.send(subject='Report', text='x', to=['real@customer.test'], cc=['c@customer.test'],
                                  bcc=['d@customer.test'])
    ann, bob = _person(demo=TESTER), _person('bob@staff.test')
    headers = {}
    acts(lambda actor: caused_by._send_along(headers=headers))(Actor(user=ann))
    assert _worker_run(mails, headers).sent and _everyone() == [TESTER]
    assert _worker_run(mails, {caused_by.TASK_HEADER: bob.pk}).why == 'no_demo_address'
    assert _worker_run(mails, {}).why == 'nobody_signed_in'
    assert len(mail.outbox) == 1 and caused_by.person_id() is None


def test_a_worker_takes_the_person_up():
    """A worker loads no middleware, so the app itself must connect the task signals as it starts."""
    tree = ast.parse((BACKEND / 'apps' / 'core' / 'apps.py').read_text())
    ready = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'ready')
    assert any(isinstance(n, ast.ImportFrom) and any(a.name == 'caused_by' for a in n.names) for n in ready.body)
