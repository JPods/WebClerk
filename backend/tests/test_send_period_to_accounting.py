"""Send a closed period to accounting (Bill, 2026-12-20, Q438): the period is the stretch between two closes,
and an entry is sent once. _manage send_period makes the send; GET /wcapi/reports/gl-export/?send= is its file.

The books leave only with accounting, an admin or a superuser (access.ACCOUNTING_ROLES). A row belongs to
the period its dt_document is in (Bill, 2026-11-27), not to the day it posted, and the file dates it so.
"""
import json
from datetime import timedelta

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import GlJournal
from apps.accounts.services import cash_conversion, period_close
from apps.accounts.services.journalize import journalize_invoice
from apps.accounts.services.period_close import day_span, get_period_status, reopen_period
from apps.accounts.services.period_send import entries_of, reconcile_period, send_period
from apps.core.models import Contact
from apps.core.services.door import Actor, Refused
from apps.core.services.verbs import run_command
from apps.docs.models import Document
from tests.helpers.auth import make_authenticated_client
from tests.test_customer_refund import _invoice, customer, receivables  # noqa: F401
from tests.test_period_close import _ago, _close, _dated, _posted, _post, company  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]

URL = '/wcapi/reports/gl-export/'
JSON = 'GL Export — Generic JSON'


def _client(role):
    user = (Contact.objects.filter(email=f'{role}-gl@example.com').first()
            or Contact.objects.create(email=f'{role}-gl@example.com', role=role))
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _shown(close_id):
    return next(c for c in get_period_status()['closes'] if c['id'] == close_id)


def _ids(send):
    return set(entries_of(send['id']).values_list('pk', flat=True))


def _bundle(send, client=None):
    # The JSON-by-default middleware wraps the JSON export in the API envelope: the bundle is its data.
    return json.loads((client or _client('accounting')).get(URL, {'report': JSON, 'send': send['id']}).content)['data']


@pytest.mark.parametrize('role', ['accounting', 'admin', 'superuser'])
def test_accounting_admin_and_superuser_send_the_books(role, customer):
    _posted(_invoice(customer, 20.0), 20)
    closed, client = _close(15), _client(role)
    sent = _post(client, 'send_period', close_id=closed['document_id'])
    assert sent.status_code == 200, sent.content[:200]
    send = sent.json()['data']
    assert send['sent_by'] == f'{role}-gl@example.com' and send['entries'] > 0
    assert client.get(URL, {'report': JSON, 'send': send['id']}).status_code == 200


@pytest.mark.parametrize('role', ['sales', 'warehouse', 'support', 'rep', 'production', 'agent'])
def test_other_staff_are_refused(role):
    client = _client(role)
    assert client.get(URL, {'report': JSON, 'send': 1}).status_code == 403
    assert _post(client, 'send_period', close_id=1).status_code == 403
    assert _post(client, 'reconcile_period', close_id=1).status_code == 403


def test_a_period_is_the_stretch_between_two_closes_and_is_sent_once(customer):
    """Weeks, not months: each send holds its own period's entries, all of them, and no other's."""
    first, second = _posted(_invoice(customer, 20.0), 20), _posted(_invoice(customer, 35.0), 12)
    one, two = _close(15), _close(10)
    a, b = send_period(one['document_id']), send_period(two['document_id'])
    assert set(entries_of(a['id']).values_list('source_id', flat=True)) == {first.pk}
    assert set(entries_of(b['id']).values_list('source_id', flat=True)) == {second.pk}
    assert _ids(a) | _ids(b) == set(GlJournal.objects.values_list('pk', flat=True)) and not _ids(a) & _ids(b)
    assert (a['total_debits'], a['total_credits']) == (one['gl']['total_debits'], one['gl']['total_credits'])
    with pytest.raises(Refused, match='Every entry of this period was sent') as refused:
        send_period(one['document_id'])
    assert refused.value.code == 'already_sent' and Document.objects.filter(target_model='period_send').count() == 2


def test_the_same_send_downloads_again_the_same_and_each_download_is_kept(customer):
    _posted(_invoice(customer, 20.0), 20)
    closed = _close(15)
    send, client = send_period(closed['document_id'], sent_by='ann@example.com'), _client('accounting')
    before, after = _bundle(send, client), _bundle(send, client)
    assert before['entries'] == after['entries'] and before['totals']['balanced']
    assert before['period'] == f"start_{_ago(15).isoformat()}" and before['send'] == send['id']
    csv = client.get(URL, {'report': 'GL Export — Generic CSV', 'send': send['id']})
    assert csv['Content-Disposition'] == f'attachment; filename="start_{_ago(15).isoformat()}_gl_journal.csv"'
    shown = _shown(closed['document_id'])['sends'][0]
    assert [(d['by'], d['format']) for d in shown['downloads']] == [
        ('accounting-gl@example.com', 'generic_json')] * 2 + [('accounting-gl@example.com', 'generic_csv')]
    assert (shown['sent_by'], shown['entries']) == ('ann@example.com', before['totals']['entry_count'])


@pytest.mark.parametrize('report, written', [
    ('GL Export — Generic CSV', '%Y-%m-%d'), ('GL Export — QuickBooks IIF', '%m/%d/%Y'),
    ('GL Export — Xero CSV', '%Y-%m-%d'), ('GL Export — Sage CSV', '%m/%d/%Y')])
def test_a_file_dates_an_entry_by_its_document_in_the_companys_day(customer, report, written):
    """Posted today for an invoice of 20 days ago, late in the company's evening: already the next day in UTC."""
    invoice = _invoice(customer, 20.0)
    type(invoice).objects.filter(pk=invoice.pk).update(dt_created=day_span(_ago(20))[1] - 1000)
    journalize_invoice(invoice.pk)
    send = send_period(_close(15)['document_id'])
    text = _client('accounting').get(URL, {'report': report, 'send': send['id']}).content.decode()
    assert text.count(_ago(20).strftime(written)) == send['entries']
    assert _ago(0).strftime(written) not in text


def test_a_late_entry_goes_with_the_next_period(customer):
    _posted(_invoice(customer, 20.0), 20)
    late = _dated(_invoice(customer, 35.0))
    one = _close(15)
    send_period(one['document_id'])
    journalize_invoice(late.pk)
    assert _shown(one['document_id'])['unsent']['entries'] == 0
    send = send_period(_close(10)['document_id'])
    assert set(entries_of(send['id']).values_list('source_id', flat=True)) == {late.pk}


def test_a_period_closed_again_has_nothing_new_to_send_and_still_shows_its_send(customer):
    _posted(_invoice(customer, 20.0), 20)
    one = _close(15)
    send = send_period(one['document_id'])
    again = _close(15)
    shown = _shown(again['document_id'])
    assert [s['id'] for s in shown['sends']] == [send['id']] and shown['unsent']['entries'] == 0
    with pytest.raises(Refused) as refused:
        send_period(again['document_id'])
    assert refused.value.code == 'already_sent'
    with pytest.raises(Refused) as refused:
        send_period(one['document_id'])           # the record replaced
    assert refused.value.code == 'not_closed'


def test_reopened_after_it_was_sent_warns_and_then_sends_only_what_is_new(customer):
    first = _posted(_invoice(customer, 20.0), 20)
    closed = _close(15)
    send = send_period(closed['document_id'])
    assert 'was sent to accounting' in get_period_status()['reopen_warning']
    with pytest.raises(Refused, match='was sent to accounting') as refused:
        reopen_period('a bill came late', 'ann@example.com')
    assert refused.value.code == 'confirm_reopen' and _shown(closed['document_id'])['status'] == 'active'
    reopen_period('a bill came late', 'ann@example.com', proceed=True)
    kept = _shown(closed['document_id'])
    assert (kept['status'], kept['reopened']['reason'], kept['reopened']['by']) == ('reopened', 'a bill came late', 'ann@example.com')
    assert kept['reopened']['dt'] and [s['id'] for s in kept['sends']] == [send['id']]
    with pytest.raises(Refused) as refused:
        send_period(closed['document_id'])
    assert refused.value.code == 'not_closed'

    run_command(Actor.system(), 'unjournalize', 'invoice', first.pk, {'reason': 'wrong price'})       # a reversal, in the open period
    second = _posted(_invoice(customer, 35.0), 20)
    again = _close(15)
    more = send_period(again['document_id'])
    assert not _ids(send) & _ids(more)
    assert set(entries_of(more['id']).values_list('source_id', flat=True)) == {first.pk, second.pk}
    assert [s['id'] for s in _shown(again['document_id'])['sends']] == [send['id'], more['id']]


def test_a_period_never_sent_reopens_without_a_warning(customer):
    _posted(_invoice(customer, 20.0), 20)
    _close(15)
    assert get_period_status()['reopen_warning'] == '' and reopen_period('why not')['closed_through'] is None


def test_a_period_with_no_entries_and_an_open_one_are_not_sent(customer):
    with pytest.raises(Refused) as refused:
        send_period(_close(15)['document_id'])
    assert refused.value.code == 'nothing_to_send'
    assert _post(_client('accounting'), 'send_period', close_id=0).json()['error']['code'] == 'not_closed'
    answer = _client('accounting').get(URL, {'report': JSON, 'send': 0})
    assert answer.status_code == 404 and 'Send the period first' in str(answer.content)


def test_the_file_formats_are_asked_for_and_answered():
    answer = _client('accounting').get(URL)
    assert answer.status_code == 200 and JSON in answer.json()['data']['available']
    assert _client('sales').get(URL).status_code == 403


def test_divisions_are_sent_apart(customer):
    _posted(_invoice(customer, 20.0), 20)
    _posted(_invoice(customer, 35.0), 20)
    east = GlJournal.objects.values_list('source_id', flat=True).order_by('source_id').first()
    GlJournal.objects.filter(source_id=east).update(division='east')
    closed = _close(15)
    a = send_period(closed['document_id'], division='east')
    b = send_period(closed['document_id'])
    assert set(entries_of(a['id']).values_list('division', flat=True)) == {'east'}
    assert not _ids(a) & _ids(b) and len(_ids(a) | _ids(b)) == GlJournal.objects.count()


def test_a_send_that_half_fails_sends_nothing(customer, monkeypatch):
    _posted(_invoice(customer, 20.0), 20)
    closed = _close(15)

    def broken(*a, **k):
        raise RuntimeError('the disk is full')
    from apps.accounts.services import period_send
    monkeypatch.setattr(period_send, '_said', lambda s: broken() if s.pk else None)
    with pytest.raises(RuntimeError):
        send_period(closed['document_id'])
    assert not GlJournal.objects.filter(metadata__has_key='sent').exists()
    assert not Document.objects.filter(target_model='period_send').exists()


# ── accounting agrees with the period ────────────────────────────────────────

def test_a_period_is_confirmed_on_its_close_and_again_after_the_next(customer):
    _posted(_invoice(customer, 20.0), 20)
    one = _close(15)
    reconcile_period(one['document_id'], reconciled_by='ann@example.com')
    assert _shown(one['document_id'])['reconciled']['by'] == 'ann@example.com'
    reconcile_period(one['document_id'], reconciled=False)
    assert _shown(one['document_id'])['reconciled'] is None
    reconcile_period(one['document_id'], reconciled_by='ann@example.com')
    assert 'confirm that again' in get_period_status()['reopen_warning']
    again = _close(15)
    assert _shown(again['document_id'])['reconciled'] is None
    with pytest.raises(Refused):
        reconcile_period(one['document_id'])


def test_a_month_agrees_when_every_close_in_it_does(customer):
    """The cash cycle report asks by month: closed to its last day, and each close in it confirmed."""
    end = _ago(0).replace(day=1) - timedelta(days=1)
    middle = end - timedelta(days=10)

    def stage():
        return cash_conversion._stage_gl_to_period_close(end.year, end.month)['reconciled']
    one = period_close.close_period(middle.isoformat(), proceed=True)
    reconcile_period(one['document_id'])
    assert stage() is False
    two = period_close.close_period(end.isoformat(), proceed=True)
    assert stage() is False
    reconcile_period(two['document_id'], reconciled_by='ann@example.com')
    said = cash_conversion._stage_gl_to_period_close(end.year, end.month)
    assert said['reconciled'] is True and said['reconciled_by'] == 'ann@example.com' and said['dt_reconciled']


def test_the_door_reopens_past_the_warning(customer):
    _posted(_invoice(customer, 20.0), 20)
    client = make_authenticated_client()
    send_period(_close(15)['document_id'])
    assert _post(client, 'reopen_period', reason='x').json()['error']['code'] == 'confirm_reopen'
    assert _post(client, 'reopen_period', reason='x', proceed=True).status_code == 200


# ── a list's From/To filters the model's declared period field (config.period_field) ──

def _detail(model_key):
    from apps.core.services import definition
    definition.clear()
    client = _client('superuser')
    response = client.get('/wcapi/_model_detail/', {'model_name': model_key}, HTTP_HOST='localhost')
    assert response.status_code == 200, response.content[:200]
    return response.json()['data']['model']['period_field']


def _definition(model_key, config):
    from apps.core.models import Setting
    from tests.conftest import make_setting
    existing = Setting.objects.filter(purpose='wc:model', parent_model=model_key).first()
    if existing is None:
        return make_setting(purpose='wc:model', parent_model=model_key, name=model_key, config=config)
    existing.config = {**(existing.config or {}), **config}
    existing._setting_create_authorized = True
    existing.save()
    return existing


def test_a_gl_row_is_filtered_by_its_period_and_other_models_by_when_made():
    _definition('gl_journal', {'period_field': 'dt_document'})
    assert _detail('gl_journal') == 'dt_document'
    assert _detail('invoice') == 'dt_created'           # no declaration: when the record was made


@pytest.mark.parametrize('bad', ['dt_nonesuch', 'account', 'debit', ''])
def test_a_period_field_the_model_does_not_have_as_a_date_falls_back(bad):
    _definition('gl_journal', {'period_field': bad})
    assert _detail('gl_journal') == 'dt_created'


def test_the_shipped_bundles_declare_the_gl_rows_period():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    for name in ('settings-bundle.json', 'init-bundle.json', 'demo-bundle.json'):
        bundle = json.loads((root / name).read_text())
        gl = next(s for s in bundle['settings'] if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'gl_journal')
        assert gl['config']['period_field'] == 'dt_document', name
