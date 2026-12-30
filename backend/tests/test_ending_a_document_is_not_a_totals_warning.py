"""A void or a cancel is not answered like a warning (browser pass m21, defect 19).

The steps: accounting opens a released invoice whose total is 100.00, sets status to void and presses Save. The form
sends the total it showed while editing (100.00) with the save; the save ends the invoice, which by rule is then worth
nothing (ended.py), and the answer was "invoice saved. The total shown while editing was 100.00; the save computed
0.00. The saved figures stand." Nothing was wrong: the save did what was asked. The check that compares the two
figures (browser_totals.check_preview) is still made for every other save.

The m24 pass still read it on a purchase ("purchase saved. The total shown while editing was 47.70; the save computed
0.00.") and on an order (70.30): the same one rule now covers every kind of document that ends out of the GL.
"""
import pytest

from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice, Order, OrderLine, Purchase, PurchaseLine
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


def _commits(kind):
    """An order or a purchase for one of something at 47.70, saved once so its totals are the server's."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    if kind == 'order':
        party = OrgBase.objects.create(security_level=1, company='Buyer', org_type='customer', is_active=True)
        doc = Order.objects.create(security_level=1, customer_id=party.pk, terms='N30', status='released', finance={'sales_tax_rate': 0})
        OrderLine.objects.create(order=doc, quantity={'active': 1}, price={'unit': 47.70, 'precision': 2, 'is_fixed': True})
    else:
        party = OrgBase.objects.create(security_level=1, company='Seller', org_type='vendor', is_active=True)
        doc = Purchase.objects.create(security_level=1, vendor_id=party.pk, terms='N30', status='released')
        PurchaseLine.objects.create(purchase=doc, quantity={'active': 1}, cost={'unit': 47.70})
    save_record(Actor.system(), {'id': doc.pk}, model_key=kind)
    doc.refresh_from_db()
    return doc


@pytest.mark.parametrize('kind', ['order', 'purchase'])
def test_canceling_an_order_or_a_purchase_says_saved_and_no_more(shipped_access, chart_of_accounts, kind):  # noqa: F811
    doc = _commits(kind)
    shown = float(doc.totals['total'])
    assert shown == 47.70
    _person, client = login('accounting')
    version = type(doc).objects.values_list('version', flat=True).get(pk=doc.pk)
    answer = client.put(f'/wcapi/{kind}/{doc.pk}/', {'version': version, 'status': 'canceled',
                                                     '_totals_preview': {'amount': shown, 'tax': 0, 'total': shown}}, format='json')
    assert answer.status_code == 200, answer.content
    doc.refresh_from_db()
    assert doc.status == 'canceled'
    assert WARNING not in str(answer.json())


@pytest.mark.parametrize('kind', ['order', 'purchase'])
def test_a_figure_that_really_differs_on_an_open_one_is_still_said(shipped_access, chart_of_accounts, kind):  # noqa: F811
    doc = _commits(kind)
    _person, client = login('accounting')
    version = type(doc).objects.values_list('version', flat=True).get(pk=doc.pk)
    answer = client.put(f'/wcapi/{kind}/{doc.pk}/', {'version': version, 'comments': {'private': 'checked'},
                                                     '_totals_preview': {'amount': 47.70, 'tax': 0, 'total': 99}}, format='json')
    assert 'The total shown while editing was 99; the save computed 47.70. The saved figures stand.' in str(answer.json()).replace('99.00', '99')
