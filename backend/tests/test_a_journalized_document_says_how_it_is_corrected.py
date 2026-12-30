"""A journalized document's own page says how it is corrected (browser pass m21, defect 6).

The steps: accounting opens a released invoice, chooses Workflow, Journalize, then changes status to void and presses
Save. The answer was "Record was modified by another user": the form still held the invoice as it was before
Journalize (the client half is WorkflowJournalizeReloads.test.tsx and useRecordForm.test.ts). Read again, the form is
closed, and it said nothing of the credit memo that corrects a journalized invoice. The record's GET now carries those
words, the same ones a refused void gives (reversal.how_reversed), and the form shows them.
"""
import pytest

from apps.transactions.models import Invoice
from apps.transactions.services import reversal
from tests.command_roles import login, result, run, shipped_access  # noqa: F401
from tests.test_journalize_roles import released  # noqa: F401

pytestmark = pytest.mark.django_db


def _get(client, kind, pk):
    answer = client.get(f'/wcapi/{kind}/{pk}/')
    assert answer.status_code == 200, answer.content
    return answer.json()['data']


def test_the_get_of_a_journalized_invoice_has_the_words_a_refused_void_gives(released):  # noqa: F811
    _buyer, invoice = released
    _person, client = login('accounting')
    assert _get(client, 'invoice', invoice.pk)['how_reversed'] is None          # not journalized: nothing to say

    result(run(client, 'invoice', invoice.pk, 'journalize'))
    after = _get(client, 'invoice', invoice.pk)

    said = after['how_reversed']
    assert said == reversal.how_reversed(Invoice.objects.get(pk=invoice.pk))     # one source
    assert 'is journalized' in said and 'credit memo' in said
    # The void the person then tries is refused with those same words, never as another person's change.
    refused = client.put(f'/wcapi/invoice/{invoice.pk}/', {'version': after['record']['version'], 'status': 'void'},
                         format='json')
    assert refused.status_code == 409, refused.content
    assert said in refused.json()['message'] and 'modified by another user' not in refused.json()['message']


def test_a_model_that_is_never_journalized_has_no_such_words(released):  # noqa: F811
    buyer, _invoice = released
    _person, client = login('accounting')
    assert _get(client, 'customer', buyer.pk)['how_reversed'] is None
