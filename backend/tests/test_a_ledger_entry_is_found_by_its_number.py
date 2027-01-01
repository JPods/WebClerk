"""Search finds a record by its number when a hyphen stands before the digits (live test 2027-01-01).

Search records on /gl_journal answered "No records." for CJ-1045-c and SJ-1073-inv, which were there. PostgreSQL's text
parser reads that hyphen as a minus sign and keeps the word -1045; the search looks for 1045. Other records hid the gap,
because their search words (refs.keywords) hold the number whole; a journal row, written by the server, has none."""
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import GlAccount, GlJournal
from apps.core.models import Contact
from apps.products.models import Item
from tests.utils import wcapi_get

pytestmark = pytest.mark.django_db


def _found(model, word):
    client = APIClient()
    client.force_authenticate(user=Contact.objects.get_or_create(email='books@seller.example', role='admin')[0])
    response = wcapi_get(client, {'model_name': model, 'keyword': word})
    assert response.status_code == 200, response.json()
    return {row['id'] for row in response.json()['data']['results']}


@pytest.fixture
def rows():
    GlAccount.objects.get_or_create(ida='1000-cash', defaults={'name': 'Cash', 'is_active': True})
    return {ida: GlJournal.objects.create(ida=ida, account='1000-cash', debit=5).pk
            for ida in ('CJ-1045-c', 'SJ-1073-inv', 'SJ-1054-inv')}


@pytest.mark.parametrize('typed, number', [('CJ-1045-c', 'CJ-1045-c'), ('1045-c', 'CJ-1045-c'), ('SJ-1073-inv', 'SJ-1073-inv'),
                                           ('1054', 'SJ-1054-inv'), ('sj-107', 'SJ-1073-inv')])
def test_a_journal_row_is_found_by_its_number_or_the_start_of_it(rows, typed, number):
    assert _found('gl_journal', typed) == {rows[number]}


def test_a_number_that_is_not_there_finds_nothing(rows):
    assert _found('gl_journal', 'CJ-1046-c') == set()


def test_any_model_is_found_so_without_its_search_words():
    item = Item.objects.create(ida='AF-1536', name='Part')
    Item.objects.filter(pk=item.pk).update(refs={})
    assert _found('item', 'AF-1536') == {item.pk}
