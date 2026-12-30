"""A void or a cancel is not answered like a warning (browser pass m21, defect 19).

The steps: accounting opens a released invoice whose total is 100.00, sets status to void and presses Save. The form
sends the total it showed while editing (100.00) with the save; the save ends the invoice, which by rule is then worth
nothing (ended.py), and the answer was "invoice saved. The total shown while editing was 100.00; the save computed
0.00. The saved figures stand." Nothing was wrong: the save did what was asked. The check that compares the two
figures (browser_totals.check_preview) is still made for every other save.
"""
import pytest

from apps.transactions.models import Invoice
from tests.command_roles import login, shipped_access  # noqa: F401
from tests.test_journalize_roles import released  # noqa: F401

pytestmark = pytest.mark.django_db
WARNING = 'shown while editing'


def _save(client, invoice, **changes):
    version = Invoice.objects.values_list('version', flat=True).get(pk=invoice.pk)
    answer = client.put(f'/wcapi/invoice/{invoice.pk}/', {'version': version, **changes}, format='json')
    assert answer.status_code == 200, answer.content
    return answer.json()


@pytest.mark.parametrize('status', ['void', 'canceled'])
def test_ending_an_invoice_says_saved_and_no_more(released, status):  # noqa: F811
    _buyer, invoice = released
    _person, client = login('accounting')

    answer = _save(client, invoice, status=status, _totals_preview={'amount': 100, 'tax': 0, 'total': 100})

    invoice.refresh_from_db()
    assert invoice.status == status and float(invoice.totals['total']) == 0.0      # ended, and worth nothing
    assert WARNING not in str(answer)


def test_a_figure_that_really_differs_is_still_said(released):  # noqa: F811
    _buyer, invoice = released
    _person, client = login('accounting')

    answer = _save(client, invoice, comments={'private': 'checked'}, _totals_preview={'amount': 100, 'tax': 0, 'total': 152.04})

    assert 'The total shown while editing was 152.04; the save computed 100.00. The saved figures stand.' in str(answer)
