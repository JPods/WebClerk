"""Every summary of documents says how many are planned and how many are no-journal, zero included, each with a link
to its list (Bill, Q823, 2026-12-28: "We need to report "planned" and "no-journal" counts in consoles summaries")."""
import pytest

from apps.core.services.door import Actor
from apps.transactions.models import Invoice
from tests.test_period_close import _profile
from tests.test_statement_prints import receivables_settings  # noqa: F401  (autouse)
from tests.test_what_keeps_a_document_out_of_the_gl import _document, admin  # noqa: F401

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
