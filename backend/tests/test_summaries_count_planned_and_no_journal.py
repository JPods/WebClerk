"""Every summary of documents says how many are planned and how many are no-journal, zero included, each with a link
to its list (Bill, Q823, 2026-12-28: "We need to report "planned" and "no-journal" counts in consoles summaries")."""
import json

import pytest

from apps.core.models import Setting
from apps.core.services.door import Actor
from apps.transactions.models import Cash, Invoice
from apps.transactions.services import journal_blocks
from tests.test_period_close import _profile
from tests.test_statement_prints import receivables_settings  # noqa: F401  (autouse)
from tests.test_what_keeps_a_document_out_of_the_gl import BACKEND, _document, admin  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts')]

@pytest.fixture
def login(admin):
    from rest_framework.test import APIClient
    api = APIClient()
    api.force_authenticate(admin.user)
    return api


def _manage(api, action, **params):
    r = api.post('/wcapi/_manage/', {'action': action, 'params': params}, format='json', HTTP_HOST='localhost')
    assert r.status_code == 200, r.content
    return r.json()['data']


def _said(counts):
    return {(c['model'], c['status']): c['count'] for c in counts}


def test_a_kind_with_none_says_zero_and_each_link_lists_what_was_counted(admin, login):
    from apps.core.services.dashboard.held_counts import held_counts
    for status in ('planned', 'Planned', 'no-journal', '', 'released'):
        _document('invoice', status)
    counts = held_counts(admin, ['invoice', 'order', 'customer'])
    assert _said(counts) == {('invoice', 'planned'): 2, ('invoice', 'no-journal'): 1, ('order', 'planned'): 0, ('order', 'no-journal'): 0}
    buyer = Invoice.objects.get(status='Planned').customer_id
    narrowed = held_counts(admin, ['invoice'], {'is_active': True, 'customer_id': buyer})
    assert _said(narrowed) == {('invoice', 'planned'): 1, ('invoice', 'no-journal'): 0}
    for count in [*counts, *narrowed]:
        model, _, query = count['link'].lstrip('/').partition('?')
        body = login.get(f'/wcapi/{model}/?{query}&limit=50', HTTP_HOST='localhost').json()
        listed = body.get('results') if 'results' in body else body['data']['results']
        assert len(listed) == count['count'], count


@pytest.mark.parametrize('kind', journal_blocks.KINDS)
def test_a_summary_and_the_journalize_report_count_the_same(admin, login, kind):
    """One in the GL already, or not active, waits for nothing."""
    from apps.accounts.services.journalize_report import unposted
    from apps.core.services.dashboard.held_counts import held_counts
    for status in ('planned', 'no-journal'):
        _document(kind, status)
        for gone in ({'dt_journaled': 1_790_000_000_000}, {'is_active': False}):
            doc = _document(kind, status)
            type(doc).objects.filter(pk=doc.pk).update(**gone)
    counts, report = held_counts(admin, [kind]), unposted(kind)
    assert _said(counts) == {(kind, 'planned'): 1, (kind, 'no-journal'): 1}
    assert report['planned']['count'] == 1 and [h['count'] for h in report['held']] == [1]
    for count in counts:
        body = login.get(f"/wcapi{count['link'].replace('?', '/?')}", HTTP_HOST='localhost').json()
        assert len(body.get('results') if 'results' in body else body['data']['results']) == 1, count


def _listed(api, link):
    r = api.get(f"/wcapi{link.replace('?', '/?')}", HTTP_HOST='localhost')
    assert r.status_code == 200, r.content
    body = r.json()
    return {row['id'] for row in (body.get('results') if 'results' in body else body['data']['results'])}


@pytest.fixture
def shipped_cash(django_user_model):
    """A login of a role, and the api it signs in to, under the Cash definition as it ships."""
    from rest_framework.test import APIClient
    from apps.core.services import definition
    [shipped] = [s for s in json.loads((BACKEND / 'init-bundle.json').read_text())['settings']
                 if s.get('purpose') == 'wc:model' and s.get('parent_model') == 'cash']
    Setting.objects.filter(purpose='wc:model', parent_model='cash').delete()
    row = Setting(name=shipped['name'], purpose='wc:model', parent_model='cash', scope='system', config=shipped['config'])
    row._setting_create_authorized = True
    row.save()
    definition.clear()

    def login(role):
        user = django_user_model.objects.create_user(email=f'{role}@example.com', password=None, name_first='Bo', name_last='Oks', username='')
        type(user).objects.filter(pk=user.pk).update(role=role, security_level=9)
        user.refresh_from_db()
        api = APIClient()
        api.force_authenticate(user)
        return Actor(user=user, kind='user', source='command'), api
    yield login
    definition.clear()


@pytest.mark.parametrize('role', ['admin', 'accounting', 'sales', 'support', 'warehouse', 'production', 'agent'])
def test_the_link_lists_exactly_what_was_counted_for_every_role(shipped_cash, role):
    """The shipped cash roles do not view dt_journaled, so the list refuses a filter on it: a posted cash was in the
    list and not in the count."""
    from apps.core.services.dashboard.held_counts import held_counts
    kept = {status: {_document('cash', status).pk, _document('cash', f' {status.title()} ').pk} for status in ('planned', 'no-journal')}
    for status in kept:
        for gone in ({'dt_journaled': 1_790_000_000_000}, {'is_active': False}):
            Cash.objects.filter(pk=_document('cash', status).pk).update(**gone)
    Cash.objects.update(security_level=1)
    actor, api = shipped_cash(role)
    counts = held_counts(actor, ['cash'])
    assert _said(counts) == {('cash', 'planned'): 2, ('cash', 'no-journal'): 2}
    for count in counts:
        assert _listed(api, count['link']) == kept[count['status']]
    if role != 'admin':       # and no role may now filter on, or is sent, what it does not view
        refused = api.get('/wcapi/cash/?dt_journaled__exact=0', HTTP_HOST='localhost')
        assert refused.status_code == 400 and refused.json()['error']['code'] == 'field_not_viewable'
        body = api.get(f"/wcapi{counts[0]['link'].replace('?', '/?')}", HTTP_HOST='localhost').json()
        assert 'dt_journaled' not in json.dumps(body)


@pytest.mark.parametrize('asked,code', [('cash/?held_count=released', 'refused_filter'), ('cash/?held_count=', 'refused_filter'),
                                        ('cash/?exclude__held_count=planned', 'unknown_filter'), ('customer/?held_count=planned', 'unknown_filter')])
def test_a_count_there_is_not_is_refused(login, asked, code):
    refused = login.get(f'/wcapi/{asked}', HTTP_HOST='localhost')
    assert refused.status_code == 400 and refused.json()['error']['code'] == code, refused.content


def test_it_counts_only_what_the_role_sees(admin, django_user_model):
    from apps.core.services.dashboard.held_counts import held_counts
    _document('invoice', 'planned')
    stranger = django_user_model.objects.create_user(email='nobody@example.com', password=None, name_first='No', name_last='Body', username='')
    assert not any(c['count'] for c in held_counts(Actor(user=stranger, kind='user', source='command'), ['invoice']))


def test_the_summaries_show_them(login):
    _profile(regional={'timezone': 'America/Chicago'}, accounting={'period': {'length': 'month', 'week_ends': 'sunday'}})
    _document('invoice', 'planned')
    _document('cash', 'no-journal')
    for action, kinds in (('get_sales_dashboard', {'quote', 'order', 'invoice'}),
                          ('get_purchasing_dashboard', {'purchase', 'receipt', 'workorder'}),
                          ('get_accounting_dashboard', {'invoice', 'receipt', 'cash'}),
                          ('get_vendor_summary', {'purchase'}),
                          ('get_period_status', {'invoice', 'cash', 'receipt', 'workorder'})):
        params = {'end_date': '2026-01-31'} if action == 'get_period_status' else {}
        assert {c['model'] for c in _manage(login, action, **params)['held_counts']} == kinds, action
    assert _said(_manage(login, 'get_accounting_dashboard')['held_counts'])[('cash', 'no-journal')] == 1
    card = _manage(login, 'dd_card_metrics', model='invoice', metrics=[{'agg': 'count', 'label': 'Count'}])
    assert _said(card['held_counts']) == {('invoice', 'planned'): 1, ('invoice', 'no-journal'): 0}
    assert _manage(login, 'dd_card_metrics', model='customer', metrics=[])['held_counts'] == []
