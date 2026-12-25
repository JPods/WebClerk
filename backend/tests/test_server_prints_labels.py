"""Paper made by the server shows a select's label, as the form does (Bill, 2026-12-20, Q437)."""
import pytest
from django.apps import apps

from apps.core.services import render_report as rr, select_lists
from apps.core.services.door import Actor

pytestmark = pytest.mark.django_db


@pytest.fixture
def listed():
    for model in ('invoice', 'receipt'):
        if not apps.get_model('core', 'Setting').objects.filter(purpose='wc:model', parent_model=model).exists():
            apps.get_model('core', 'Setting').objects.create(purpose='wc:model', parent_model=model, name=model, config={})
        select_lists.replace_list(model, 'status', [{'value': 'open', 'label': 'Open for work'}, {'value': 'bare'}],
                                  actor=Actor.system('test'))
        select_lists.replace_list(model, 'terms', [{'value': 'N30', 'label': 'Net 30 days'}], actor=Actor.system('test'))


def _html(model, name='Labels', **where):
    apps.get_model('core', 'Report').objects.get_or_create(name=name, target_model=model, defaults={'is_active': True})
    return rr.render_report(name, model, fmt='html', actor=Actor.system('test'), **where)['html']


def test_one_lookup_says_the_values_and_the_labels(listed):
    assert select_lists.lists('invoice')['status'] == set(select_lists.labels('invoice')['status']) == {'open', 'bare'}
    said = lambda v: select_lists.label('invoice', 'status', v)
    assert [said(v) for v in ('open', 'bare', 'old-kind', None, '')] == ['Open for work', 'bare', 'old-kind', '', '']
    assert said('open, old-kind') == 'Open for work, old-kind'
    assert select_lists.label('invoice', 'name', 'Smith,Jones') == 'Smith,Jones'      # no list: as stored


def test_a_document_prints_the_label_and_the_record_keeps_the_value(listed):
    Invoice = apps.get_model('transactions', 'Invoice')
    made = Invoice.objects.create(terms='N30')
    Invoice.objects.filter(pk=made.pk).update(status='open')
    html = _html('invoice', name='Invoice', record_id=made.pk)
    assert 'Open for work' in html and 'Net 30 days' in html
    Invoice.objects.filter(pk=made.pk).update(status='old-kind')
    assert 'old-kind' in _html('invoice', name='Invoice', record_id=made.pk)
    made.refresh_from_db()
    assert (made.status, made.terms) == ('old-kind', 'N30')


def test_a_list_of_records_prints_labels(listed):
    columns = {'model': 'invoice', 'records': [{'ida': '1', 'name': 'open', 'status': 'open'}]}
    html = rr._template_generic(columns, rr._get_company_info(), 'List')
    assert '<td>Open for work</td>' in html and '<td>open</td>' in html               # name has no list


def test_a_vendors_statement_prints_its_terms(listed):
    html = rr._template_statement({'invoices': [{'ida': 'R1', 'terms': 'N30', 'balance': 5, 'total': 5}]},
                                  rr._get_company_info())
    assert '<td>Net 30 days</td>' in html
