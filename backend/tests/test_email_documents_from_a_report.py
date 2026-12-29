"""The Email reports (Bill, Q835: "Add a report to send emails from transaction models as a manual event"): each
selected document through its own command, whatever the company chose for automatic email."""
import importlib
import json
import logging

import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.core.models import Contact, Setting
from apps.orgs.models import Customer
from apps.transactions import models
from apps.transactions.models import Invoice
from apps.transactions.services.email_documents import MODELS, MOST
from tests.shipped_reports import report, shipped

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def runs_after_commit(django_capture_on_commit_callbacks, monkeypatch):
    """A test holds one transaction, so what waits for the commit is run as each command ends."""
    from apps.core.services import verbs
    real = verbs.run_command

    def run(*args):
        with django_capture_on_commit_callbacks(execute=True):
            return real(*args)
    monkeypatch.setattr(verbs, 'run_command', run)


@pytest.fixture
def ann(chart_of_accounts):
    return Contact.objects.create(email='ann@staff.test', role='admin', is_staff=True, name_first='Ann')


def _buyer(email='buyer'):
    return Contact.objects.create(email=f'{email}{Contact.objects.count()}@customer.test', name_first='Real', name_last='Buyer')


def _document(model='invoice', status='released', buyer=None, **kw):
    made = getattr(models, model.title()).objects.create(
        customer=Customer.objects.create(company='A Buyer'), contact_id=(buyer or _buyer()).pk, **kw)
    type(made).objects.filter(pk=made.pk).update(status=status)
    mail.outbox.clear()
    made.refresh_from_db()
    return made


def _send(person, *documents, model='invoice', ids=None):
    client = APIClient()
    client.force_authenticate(user=person)
    return client.post('/wcapi/_manage/', {'action': 'email_documents', 'params': {
        'model': model, 'ids': ids if ids is not None else [d.pk for d in documents]}}, format='json')


def _answer(response):
    assert response.status_code == 200, response.content
    return response.json()['data']


def _waiting(person):
    return [(e['model'], e['id'], e['why']) for e in (Contact.objects.get(pk=person.pk).metadata or {}).get('unsent_emails') or []]


def _notes(document):
    document.refresh_from_db()
    return [c for c in (document.comments or {}).get('public', []) if c.get('source') == 'email']


@pytest.mark.parametrize('model', MODELS)
def test_a_selection_is_sent_and_noted_on_each(model, ann):
    documents = [_document(model) for _ in range(2)]
    answer = _answer(_send(ann, *documents, model=model))
    assert [r['id'] for r in answer['sent']] == [d.pk for d in documents] and answer['refused'] == []
    assert sorted(m.to[0] for m in mail.outbox) == sorted(Contact.objects.get(pk=d.contact_id).email for d in documents)
    for document in documents:
        note, = _notes(document)
        assert note['user_id'] == ann.pk and note['time'] and note['data']['dt'] > 0
        subject, = [m.subject for m in mail.outbox if document.ida in m.subject]
        assert note['mgs'] == f'Emailed: {subject}, to Real Buyer {Contact.objects.get(pk=document.contact_id).email}'
        assert not document.comments.get('process')         # one record of it, not two
    assert '@' not in json.dumps(answer)


def test_a_posted_invoice_can_be_emailed(ann):
    invoice = _document()
    Invoice.objects.filter(pk=invoice.pk).update(dt_journaled=1)
    assert len(_answer(_send(ann, invoice))['sent']) == 1 and len(mail.outbox) == 1


def test_each_that_does_not_go_says_why_and_stops_no_other(ann):
    held = _document(status='on-hold')
    canceled = _document(status='canceled')
    planned = _document(status='planned')
    nobody = _document()
    Invoice.objects.filter(pk=nobody.pk).update(contact_id=None)
    silent = _document()
    Contact.objects.filter(pk=silent.contact_id).update(email='')
    good, blank = _document(), _document(status='')
    answer = _answer(_send(ann, held, canceled, planned, nobody, silent, good, blank))
    assert [r['id'] for r in answer['sent']] == [good.pk, blank.pk] and len(mail.outbox) == 2
    assert {r['id']: r['code'] for r in answer['refused']} == {
        held.pk: 'email_held_status', canceled.pk: 'email_held_status', planned.pk: 'email_held_status',
        nobody.pk: 'email_no_contact', silent.pk: 'email_no_address'}
    for row in answer['refused']:
        assert row['ida'] in row['message']
    assert _notes(silent) == [] and answer['message'] == '2 emailed, 5 not'


def test_a_planned_order_goes_as_it_does_when_it_is_made(ann):
    assert len(_answer(_send(ann, _document('order', 'planned'), model='order'))['sent']) == 1


def test_additional_recipients_do_not_stand_in_for_the_customer(ann, settings):
    settings.EMAIL_ADDITIONAL_RECIPIENTS = 'office@company.test'
    silent = _document()
    Contact.objects.filter(pk=silent.contact_id).update(email='')
    assert _answer(_send(ann, silent))['refused'][0]['code'] == 'email_no_address' and mail.outbox == []


@pytest.mark.parametrize('role', ['rep', 'customer', 'agent'])
def test_a_role_without_access_is_refused(role, ann):
    invoice = _document()
    person = Contact.objects.create(email=f'{role}@person.test', role=role, is_staff=True)
    answer = _send(person, invoice)
    assert answer.status_code == 403 or (role == 'rep' and _answer(answer)['sent'] == [])       # a rep emails quotes and orders (Q848)
    client = APIClient()
    client.force_authenticate(user=person)
    assert client.post(f'/wcapi/invoice/{invoice.pk}/email_document/', {}, format='json').status_code in (403, 404)
    assert mail.outbox == [] and _notes(invoice) == []


def test_an_employee_who_may_not_edit_invoices_is_refused_for_each(ann):
    from tests.test_manage_writes_through_the_door import _grant
    _grant('invoice', 'warehouse', {'view': ['id', 'ida', 'status'], 'edit': [], 'scope': {}})
    invoice = _document(security_level=1)
    person = Contact.objects.create(email='wh@staff.test', role='warehouse', is_staff=True)
    assert _answer(_send(person, invoice))['refused'][0]['code'] == 'edit_not_permitted' and mail.outbox == []


def test_no_mail_connection_is_said(ann, settings):
    settings.EMAIL_BACKEND = 'common.mail_backend.ConnectionEmailBackend'
    invoice = _document()
    row, = _answer(_send(ann, invoice))['refused']
    assert row['code'] == 'not_sent' and 'Connection' in row['message'] and _notes(invoice) == []
    assert _waiting(ann) == [('invoice', invoice.pk, 'mail_failed')]


@pytest.mark.parametrize('model', MODELS)
def test_a_failed_send_waits_on_the_senders_list_and_shows_no_address(model, ann, monkeypatch, caplog):
    from common import outbound_mail

    def refuse(**kw):
        raise ConnectionRefusedError(f'no such person {kw["to"][0]}')
    monkeypatch.setattr(outbound_mail, 'send', refuse)
    document = _document(model)
    with caplog.at_level(logging.INFO):
        row, = _answer(_send(ann, document, model=model))['refused']
    assert 'ConnectionRefusedError' in row['message'] and '@' not in row['message']
    assert '@customer.test' not in caplog.text and _notes(document) == []
    assert _waiting(ann) == [(model, document.pk, 'mail_failed')]
    assert '@' not in json.dumps(Contact.objects.get(pk=ann.pk).metadata['unsent_emails'])


def test_on_demo_data_it_goes_to_the_sender_and_the_note_says_so(demo_data, ann):
    invoice = _document()
    assert 'demo' in _answer(_send(ann, invoice))['refused'][0]['message'].lower() and _notes(invoice) == []
    assert _waiting(ann) == []          # nothing was tried
    Contact.objects.filter(pk=ann.pk).update(prefs={'demo_email': 'ann@mine.test'})
    assert len(_answer(_send(ann, invoice))['sent']) == 1
    assert mail.outbox[0].recipients() == ['ann@mine.test'] and 'not the customer' in _notes(invoice)[0]['mgs']


def test_it_leaves_the_unsent_list(ann):
    invoice = _document()
    waiting = {'model': 'invoice', 'id': invoice.pk, 'ida': invoice.ida, 'why': 'mail_failed', 'detail': '', 'dt': 1}
    Contact.objects.filter(pk=ann.pk).update(metadata={'unsent_emails': [waiting, {**waiting, 'model': 'quote'}]})
    _send(ann, invoice)
    assert [e['model'] for e in Contact.objects.get(pk=ann.pk).metadata['unsent_emails']] == ['quote']


@pytest.mark.parametrize('model, ids', [('purchase', [1]), ('cash', [1]), ('invoice', []), ('invoice', list(range(1, MOST + 2)))])
def test_a_wrong_request_is_refused_whole(model, ids, ann):
    assert _send(ann, model=model, ids=ids).status_code == 400


@pytest.mark.parametrize('bundle', ['init-bundle.json', 'demo-bundle.json'])
@pytest.mark.parametrize('model', MODELS)
def test_the_shipped_report_runs_the_action_on_its_model(bundle, model, ann):
    from apps.core.models.report_pydantic import ReportConfig
    row = report(f'RPT-{model.upper()}-EMAIL', bundle)
    config = ReportConfig(**row['config'])
    assert (row['target_model'], row['output_type'], row['category']) == (model, 'email', 'letter')
    assert config.confirm and config.params_from_record == {'ids': 'id'}
    document = _document(model)
    client = APIClient()
    client.force_authenticate(user=ann)
    # as a document's own Reports menu sends it: the one id, not a list
    response = client.post('/wcapi/_manage/', {'action': config.action, 'params': {**config.params, 'ids': document.pk}}, format='json')
    assert _answer(response)['message'] == f'{model.title()} {document.ida} emailed'


# ── the four older letter reports are retired (Q837) ─────────────────

@pytest.mark.parametrize('bundle', ['init-bundle.json', 'demo-bundle.json'])
def test_no_shipped_report_names_an_email_template_that_does_not_exist(bundle):
    letters = [r for r in shipped(bundle) if r['output_type'] == 'email']
    assert {f'RPT-{m.upper()}-EMAIL' for m in MODELS} <= {r['ida'] for r in letters}
    assert [r['ida'] for r in letters if 'template' in r['config']] == []


def test_the_migration_removes_them_as_shipped_and_leaves_a_companys_own(capsys):
    from django.apps import apps
    from apps.core.models import Report
    retired = importlib.import_module('apps.core.migrations.0127_letter_reports_that_sent_nothing_go')
    def make(model, name, template, **kw):  # noqa: E306
        return Report.objects.create(name=name, target_model=model, output_type='email', category='letter', sort_order=10,
                                     description=retired.SHIPPED[template][2], config={'template': template, **kw})
    for template, (model, name, _description) in retired.SHIPPED.items():
        make(model, name, template)
    named = make('invoice', 'Our invoice letter', 'invoice_email')
    changed = make('quote', 'Quote Email', 'quote_email', confirm='Send?')
    before = set(Report.objects.exclude(config__template__in=retired.SHIPPED).values_list('pk', flat=True))
    retired.forward(apps, None)
    assert set(Report.objects.values_list('pk', flat=True)) == before | {named.pk, changed.pk}
    assert 'config' in capsys.readouterr().out


@pytest.mark.parametrize('own', [{'description': 'Our words'}, {'role_required': 'accounting'}, {'is_active': False}, {'sort_order': 3},
                                 {'category': 'ours'}, {'explanation': 'How we use it'}, {'content': 'Dear'}, {'output_type': 'print'},
                                 {'prefs': {'pinned': True}}])
def test_one_changed_in_any_field_stays_and_is_printed(own, capsys):
    """One with its own description, its own role and switched off was deleted."""
    from django.apps import apps
    from apps.core.models import Report
    retired = importlib.import_module('apps.core.migrations.0127_letter_reports_that_sent_nothing_go')
    as_shipped = dict(name='Invoice Email', target_model='invoice', output_type='email', category='letter', sort_order=10,
                      description='Email invoice to customer with PDF attachment', config={'template': 'invoice_email'})
    theirs, ours = Report.objects.create(**{**as_shipped, **own}), Report.objects.create(**as_shipped)
    retired.forward(apps, None)
    said = capsys.readouterr().out
    assert Report.objects.filter(pk=theirs.pk).exists() and not Report.objects.filter(pk=ours.pk).exists()
    assert f'Report {theirs.pk} (invoice_email): changed by the company ({"prefs.pinned" if "prefs" in own else next(iter(own))})' in said


@pytest.mark.parametrize('ida', ['RPT-INVOICE-EMAIL', 'RPT-ORDER-EMAIL', 'RPT-QUOTE-EMAIL'])
def test_an_installation_gets_the_email_reports_and_keeps_its_own(ida):
    from django.apps import apps
    from apps.core.models import Report
    run_it = lambda: importlib.import_module('apps.core.migrations.0128_email_reports_for_an_installation').forward(apps, None)  # noqa: E731
    Report.objects.all().delete()
    run_it()
    assert not Report.objects.exists(), 'a new installation is given them by its package'
    Report.objects.create(ida=ida, name='Our own', target_model='invoice', is_active=False)
    run_it(); run_it()
    assert Report.objects.count() == 3 and (Report.objects.get(ida=ida).name, Report.objects.get(ida=ida).is_active) == ('Our own', False)
    Report.objects.filter(ida=ida).delete()
    Report.objects.filter(ida__startswith='RPT-').first().save()
    run_it()
    row, ships = Report.objects.get(ida=ida), report(ida)
    same = [k for k in ships if k not in ('uuid', 'refs', 'metadata', 'prefs')]
    assert {k: getattr(row, k) for k in same} == {k: ships[k] for k in same} and str(row.uuid) == ships['uuid'] and row.is_active


# ── no address where the customer reads ──

def test_a_staff_member_with_no_name_is_their_role_to_the_customer(ann):
    """The stamp was their email address, and the customer read it."""
    nameless = Contact.objects.create(email='nameless@staff.test', role='admin', is_staff=True)
    invoice = _document(purpose='ask bob@elsewhere.test')
    _answer(_send(nameless, invoice))
    note, = _notes(invoice)
    assert note['user'] == 'admin' and note['user_id'] == nameless.pk
    assert '@staff.test' not in json.dumps(invoice.comments) and '@elsewhere.test' not in note['mgs'] and '(address)' in note['mgs']


@pytest.mark.parametrize('called, reads', [
    ({'name_first': 'Pat', 'name_last': 'Lee', 'company': 'Acme'}, 'Pat Lee pat@example.com'),
    ({'company': 'Acme'}, 'pat@example.com'), ({}, 'pat@example.com'), ({'name_first': 'pat@example.com'}, 'pat@example.com')])
def test_the_line_names_the_contact_and_the_address_it_was_sent_to(ann, settings, called, reads):
    """Q839: "name and email". The office's own copy is not the customer's address, and is not in the line."""
    settings.EMAIL_ADDITIONAL_RECIPIENTS = 'office@example.com'
    invoice = _document(buyer=Contact.objects.create(email='pat@example.com', **called))
    _answer(_send(ann, invoice))
    assert _notes(invoice)[0]['mgs'].endswith(f', to {reads}') and 'office@' not in json.dumps(invoice.comments)


@pytest.mark.parametrize('called, reads', [({'name_first': 'Sam', 'is_staff': True}, 'Sam'), ({'is_staff': True}, 'sales'), ({}, 'sales')])
def test_an_employee_who_is_the_contact_is_named_without_an_address(ann, called, reads):
    invoice = _document(buyer=Contact.objects.create(email='sam@example.com', role='sales', **called))
    _answer(_send(ann, invoice))
    assert _notes(invoice)[0]['mgs'].endswith(f', to {reads}') and '@' not in json.dumps(invoice.comments)


def test_the_stamp_keeps_the_address_only_where_the_company_reads():
    from apps.core.services.comment_stamp import append_comment, stamp
    nameless = Contact.objects.create(email='nameless@staff.test', is_staff=True)
    assert stamp(nameless, 'process')['user'] == nameless.email and stamp(nameless, 'public')['user'] in (nameless.role, 'staff')
    named = Contact.objects.create(email='n@staff.test', name_first='n@staff.test', role='sales', is_staff=True)
    record = Invoice()
    append_comment(record, 'public', 'hello', user=named)
    assert record.comments['public'][0]['user'] == 'sales'


def test_an_actions_public_comment_names_no_address(ann):
    """action~comment writes through the same stamp."""
    from apps.core.models import Action
    from apps.core.services.door import Actor
    from apps.core.services.verbs import run_command
    nameless = Contact.objects.create(email='nameless@staff.test', role='admin', is_staff=True)
    action = Action.objects.create(action={'en': 'Call'})
    run_command(Actor(user=nameless, kind='user', source='wcapi'), 'comment', 'action', action.pk, {'text': 'done'})
    action.refresh_from_db()
    assert action.comments['public'][0]['user'] == 'admin'


# ── the line stays ──

def test_the_line_survives_a_form_that_was_open(ann):
    """The form's comments replaced the stored ones: the line was gone, and nothing said so."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    actor = Actor(user=ann, kind='user', source='wcapi')
    first = {'user': 'Ann', 'mgs': 'before', 'time': 't0', 'user_id': ann.pk}
    invoice = _document(comments={'public': [first]})
    opened = invoice.version
    _answer(_send(ann, invoice))
    emailed, = _notes(invoice)
    out = save_record(actor, {'id': invoice.pk, 'version': opened, 'comments': {'public': [first, {'mgs': 'typed while open'}]}}, model_key='invoice')
    invoice.refresh_from_db()
    mine = invoice.comments['public'][1]
    assert (mine['mgs'], mine['user'], mine['user_id']) == ('typed while open', 'Ann', ann.pk)
    assert invoice.comments['public'] == [first, mine, emailed] and any('was emailed' in m for m in out.messages)
    # Read again and saved again, it keeps its place and is there once; nobody changes it or takes it out.
    bare = {k: emailed[k] for k in ('user', 'mgs', 'time', 'user_id')}
    for sent in ([first, emailed, mine], [first, bare, mine], [first, {**emailed, 'mgs': 'Emailed: something else'}, mine]):
        out = save_record(actor, {'id': invoice.pk, 'comments': {'public': sent}}, model_key='invoice')
        assert not any('was emailed' in m for m in out.messages)
        invoice.refresh_from_db()
        assert invoice.comments['public'] == [first, emailed, mine]
    save_record(actor, {'id': invoice.pk, 'comments': {'public': []}}, model_key='invoice')
    invoice.refresh_from_db()
    assert invoice.comments['public'] == [emailed]                  # a person's own comments are theirs to remove
    _answer(_send(ann, invoice))
    save_record(actor, {'id': invoice.pk, 'comments': {'public': [{'mgs': 'typed while open'}, emailed]}}, model_key='invoice')
    assert len(_notes(invoice)) == 2 and invoice.comments['public'][0]['mgs'] == 'typed while open'


# ── one answer to "may this be emailed" ──

@pytest.mark.parametrize('status', ['canceled', 'void', 'delete', 'on-hold', 'signoff-request', 'planned', 'locked', 'rejected',
                                    'closed', 'expired', 'archived', ' Canceled '])
def test_what_the_report_refuses_the_unsent_list_and_the_automatic_email_refuse_too(ann, status, monkeypatch):
    """The unsent list sent every one of these; the report sent a rejected, closed, expired or archived invoice."""
    from apps.core.services import caused_by
    from apps.core.services.door import Actor
    from apps.core.services.verbs import run_command
    from apps.transactions.services.email_documents import held
    from apps.transactions.services.notify_email import TransactionEmailService
    actor = Actor(user=ann, kind='user', source='command')
    invoice = _document(status='released' if status == 'locked' else status)
    if status == 'locked':
        run_command(actor, 'lock', 'invoice', invoice.pk, {'reason': 'x'})
        invoice.refresh_from_db()
    assert held(invoice) and _answer(_send(ann, invoice))['sent'] == []
    entry = {'model': 'invoice', 'id': invoice.pk, 'ida': invoice.ida, 'why': 'mail_failed', 'detail': '', 'dt': 1}
    Contact.objects.filter(pk=ann.pk).update(metadata={'unsent_emails': [entry]})
    client = APIClient()
    client.force_authenticate(user=ann)
    said = client.post(f'/wcapi/contact/{ann.pk}/send_email/', {'model': 'invoice', 'record_id': invoice.pk}, format='json')
    assert said.status_code == 409 and held(invoice) in said.json()['message']
    assert _waiting(ann) == [('invoice', invoice.pk, 'mail_failed')]            # still there, to send later or dismiss
    Contact.objects.filter(pk=ann.pk).update(metadata={})
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': {'automatic': {'invoice': True}}}
    company.save()
    monkeypatch.setattr(caused_by, 'person_id', lambda: ann.pk)
    assert TransactionEmailService.notify(invoice) is False
    waits = status in ('on-hold', 'signoff-request', 'planned', 'locked')
    assert _waiting(ann) == ([('invoice', invoice.pk, 'held_status')] if waits else [])
    assert mail.outbox == [] and _notes(invoice) == []


@pytest.mark.parametrize('door', ['automatic', 'unsent list', 'report'])
def test_a_failed_email_logs_the_contact_and_no_address(ann, door, monkeypatch, caplog, django_capture_on_commit_callbacks):
    import smtplib

    from django.core.mail import EmailMultiAlternatives

    from apps.core.services import caused_by
    from apps.transactions.services.notify_email import TransactionEmailService

    def refused(message, *_a, **_kw):
        raise smtplib.SMTPRecipientsRefused({message.to[0]: (550, message.to[0].encode())})
    monkeypatch.setattr(EmailMultiAlternatives, 'send', refused)
    monkeypatch.setattr(caused_by, 'person_id', lambda: ann.pk)
    invoice = _document()
    company = Setting.objects.get(purpose='wc:company_profile')
    company.config = {**(company.config or {}), 'email': {'automatic': {'invoice': True}}}
    company.save()
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        if door == 'automatic':
            assert TransactionEmailService.notify(invoice) is False
        elif door == 'report':
            assert _answer(_send(ann, invoice))['sent'] == []
        else:
            entry = {'model': 'invoice', 'id': invoice.pk, 'ida': invoice.ida, 'why': 'mail_failed', 'detail': '', 'dt': 1}
            Contact.objects.filter(pk=ann.pk).update(metadata={'unsent_emails': [entry]})
            client = APIClient()
            client.force_authenticate(user=ann)
            client.post(f'/wcapi/contact/{ann.pk}/send_email/', {'model': 'invoice', 'record_id': invoice.pk}, format='json')
    assert _waiting(ann) == [('invoice', invoice.pk, 'mail_failed')]
    assert '@customer.test' not in caplog.text
    assert f'invoice {invoice.pk} to contact {invoice.contact_id}: not sent, SMTPRecipientsRefused' in caplog.text
