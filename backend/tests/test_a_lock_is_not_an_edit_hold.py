"""After Lock, the next person is told the document is locked, not that the locker is editing (browser pass m21, defect 8).

Sales opened an unposted invoice, chose Workflow, Lock, and closed the form. Closing answered 409 document_locked to
the release of the edit hold, so the hold stayed until it ran out, and accounting's save was told "Sam Sales is editing
this record" in place of the lock's own words. The steps are the report's, through the /wcapi/ door.
"""
import pytest

from apps.core.services import edit_hold
from apps.orgs.models import OrgBase
from apps.transactions.models import Invoice
from tests.command_roles import login, result, run, shipped_access  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def invoice(shipped_access):  # noqa: F811
    buyer = OrgBase.objects.create(company='ZZ Lock Buyer', org_type='customer', is_active=True, security_level=1)
    return Invoice.objects.create(customer_id=buyer.pk, status='planned', security_level=1)


def _save_priority(client, invoice):
    invoice.refresh_from_db()
    return client.put(f'/wcapi/invoice/{invoice.pk}/', {'id': invoice.pk, 'version': invoice.version, 'priority': 2},
                      format='json')


def test_the_lockers_hold_is_given_back_and_the_next_person_is_told_it_is_locked(invoice):
    sales, accounting = login('sales')[1], login('accounting')[1]
    assert result(run(sales, 'invoice', invoice.pk, 'hold'))['mine'] is True          # the form is open
    result(run(sales, 'invoice', invoice.pk, 'lock', {'reason': 'customer disputes the quantity'}))

    closed = run(sales, 'invoice', invoice.pk, 'release')                             # ✕ Cancel
    assert closed.status_code == 200, closed.content
    assert edit_hold.holder('invoice', invoice.pk) is None

    refused = _save_priority(accounting, invoice)
    assert refused.status_code == 409, refused.content
    assert refused.json()['error']['code'] == 'document_locked'
    said = refused.json()['message']
    assert 'is locked — by Sales Tester on ' in said and 'customer disputes the quantity' in said
    assert 'unlock it first: an admin or superuser can. They open it and choose Workflow, Unlock, and say why.' in said
    assert 'is editing' not in said


def test_a_locker_who_never_closes_the_form_holds_nobody_out_of_the_locks_words(invoice):
    """Lock ends the hold itself: the form may stay open, or the browser be closed without Cancel."""
    sales, accounting = login('sales')[1], login('accounting')[1]
    result(run(sales, 'invoice', invoice.pk, 'hold'))
    result(run(sales, 'invoice', invoice.pk, 'lock', {'reason': 'zz'}))
    assert edit_hold.holder('invoice', invoice.pk) is None
    assert _save_priority(accounting, invoice).json()['error']['code'] == 'document_locked'


def test_a_hold_on_a_document_nobody_locked_is_still_kept(invoice):
    sales, accounting = login('sales')[1], login('accounting')[1]
    result(run(sales, 'invoice', invoice.pk, 'hold'))
    refused = _save_priority(accounting, invoice)
    assert refused.status_code == 423 and refused.json()['error']['code'] == 'held'
    assert result(run(sales, 'invoice', invoice.pk, 'release')) == {'released': True}
    assert _save_priority(accounting, invoice).status_code == 200


def test_unlock_is_an_admins_and_the_document_is_then_changed(invoice):
    sales, accounting, admin = login('sales')[1], login('accounting')[1], login('admin')[1]
    result(run(sales, 'invoice', invoice.pk, 'lock', {'reason': 'zz'}))
    assert run(accounting, 'invoice', invoice.pk, 'unlock', {'reason': 'zz'}).status_code == 403
    result(run(admin, 'invoice', invoice.pk, 'unlock', {'reason': 'zz settled'}))
    assert _save_priority(accounting, invoice).status_code == 200
