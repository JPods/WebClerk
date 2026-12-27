"""A new installation can name a price's currency, and no Document it holds is empty (Q688, 2026-12-26)."""
import json

import pytest
from django.core.management import call_command

from apps.accounts.models import Currency
from apps.docs.models import Document
from tests.shipped_reports import BACKEND

SHIPPED = {'BRL', 'CAD', 'CNY', 'EUR', 'GBP', 'JPY', 'MXN', 'THB', 'TWD', 'USD'}


@pytest.mark.usefixtures('demo_data')
@pytest.mark.django_db
def test_what_an_install_leaves():
    mine = Currency.objects.create(code='USD', name='Our dollar', symbol='US$')
    held = set(Document.objects.values_list('pk', flat=True))
    call_command('seed_freshstart')
    call_command('unpack_init_bundle')
    assert set(Currency.objects.values_list('code', flat=True)) == SHIPPED
    assert set(Currency.objects.values_list('security_level', 'is_active')) == {(1, True)}
    assert Currency.objects.get(code='JPY').precision == 0
    mine.refresh_from_db()
    assert (mine.name, mine.symbol) == ('Our dollar', 'US$')            # the company's own stands

    Currency.objects.filter(code='THB').update(is_active=False)
    call_command('unpack_init_bundle')
    assert Currency.objects.get(code='THB').is_active is False          # switched off here, and loaded again

    documents = Document.objects.exclude(pk__in=held)
    assert documents.count() > 10
    assert [d.ida for d in documents if not (d.body or '').strip()] == []
    before = set(Currency.objects.values_list('pk', 'uuid'))
    call_command('load_demo_data', input=str(BACKEND / 'demo-bundle.json'), data_only=True)
    assert set(Currency.objects.values_list('pk', 'uuid')) == before


def test_the_demo_brings_no_currency_of_its_own():
    demo = json.loads((BACKEND / 'demo-bundle.json').read_text())
    assert 'accounts.Currency' not in demo['data'] and 'accounts.Currency' not in demo['models']


def test_no_screen_names_a_document():
    page = (BACKEND.parent / 'frontend/src/pages/admin/AliceDashboard.tsx').read_text()
    assert 'README-' not in page and 'HELP-' not in page and '<HeldDocuments' in page
