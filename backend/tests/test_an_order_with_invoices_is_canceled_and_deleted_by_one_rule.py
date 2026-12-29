"""One rule for "an order with invoices", asked by cancel and by delete (review of merged12, S5: cancel asked reversal.live_invoices,
delete asked order_invoices.invoices_of, so an order whose only invoice was void could be canceled and not deleted). Bill,
2026-12-29: "There can be gaps. We are not going to recover ida or id. So if users want to delete a canceled document they can."
An order whose invoices are all void, worth nothing, may be canceled and may be deleted; one with any invoice that still counts may
not, by either. The rule is reversal.live_invoices; each verb here meets the same cases."""
import pytest

from apps.core.services.delete import delete_record
from apps.core.services.door import Refused
from apps.core.services.verbs import run_command
from apps.transactions.models import Invoice, Order, Package
from tests.test_an_ended_invoice_counts_nowhere import _invoice, _order, _status, buyer  # noqa: F401
from tests.test_statement_prints import receivables_settings  # noqa: F401  (autouse)
from tests.test_what_keeps_a_document_out_of_the_gl import admin  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures('chart_of_accounts')]
VERBS = ('cancel', 'delete')


def _do(actor, verb, order):
    if verb == 'cancel':
        _status(actor, order, 'canceled')
    else:
        delete_record(actor, 'order', order.pk)


def _done(verb, order):
    return (Order.objects.get(pk=order.pk).status == 'canceled') if verb == 'cancel' else not Order.objects.filter(pk=order.pk).exists()


def _refused(actor, verb, order):
    with pytest.raises(Refused) as refused:
        _do(actor, verb, order)
    assert refused.value.status == 409 and refused.value.code == ('order_has_invoices' if verb == 'cancel' else 'delete_refused')
    assert not _done(verb, order)
    return refused.value.message


@pytest.mark.parametrize('verb', VERBS)
def test_an_order_with_no_invoice_goes(admin, buyer, verb):  # noqa: F811
    order, _line = _order(admin, buyer)
    _do(admin, verb, order)
    assert _done(verb, order)


@pytest.mark.parametrize('verb', VERBS)
def test_an_order_with_an_invoice_that_counts_stays(admin, buyer, verb):  # noqa: F811
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    said = _refused(admin, verb, order)
    assert ('1 invoice(s)' in said and 'Void each invoice first' in said and 'cannot be canceled' in said) if verb == 'cancel' else (
        f'an invoice ({invoice.ida})' in said and 'cannot be deleted. Void each one that is not journalized' in said)


@pytest.mark.parametrize('verb', VERBS)
def test_an_order_whose_invoices_are_all_void_goes(admin, buyer, verb):  # noqa: F811
    order, line = _order(admin, buyer)
    for quantity in (4, 3):
        _status(admin, _invoice(admin, order, line, quantity), 'void')
    _do(admin, verb, order)
    assert _done(verb, order) and Invoice.objects.count() == 2          # the void invoices stay, as the record of what was tried


@pytest.mark.parametrize('verb', VERBS)
def test_one_void_and_one_that_counts_stays_and_names_the_one_that_counts(admin, buyer, verb):  # noqa: F811
    order, line = _order(admin, buyer)
    void = _invoice(admin, order, line, 4)
    _status(admin, void, 'void')
    live = _invoice(admin, order, line, 3)
    said = _refused(admin, verb, order)
    assert ('1 invoice(s)' if verb == 'cancel' else f'an invoice ({live.ida})') in said and void.ida not in said


@pytest.mark.parametrize('verb', VERBS)
def test_a_journalized_invoice_keeps_it_and_is_told_how(admin, buyer, verb):  # noqa: F811
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    run_command(admin, 'journalize', 'invoice', invoice.pk, {})
    assert 'journalized' in _refused(admin, verb, order)


@pytest.mark.parametrize('found_by', ['line', 'package'])
@pytest.mark.parametrize('verb', VERBS)
def test_an_invoice_that_lost_its_parent_is_found_by_both(admin, buyer, verb, found_by):  # noqa: F811
    """The invoice names no order, and is still the order's: by the line it was made from, or by the package it shipped."""
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    if found_by == 'package':
        from apps.transactions.models import InvoiceLine
        InvoiceLine.objects.filter(invoice=invoice).update(parent_line_id=None)
        Package.objects.create(order_id=order.pk, invoice_id=invoice.pk, status='closed')
    Invoice.objects.filter(pk=invoice.pk).update(parent_model='', parent_id=0)
    assert ('1 invoice(s)' if verb == 'cancel' else f'an invoice ({invoice.ida})') in _refused(admin, verb, order)
    invoice.refresh_from_db()
    _status(admin, invoice, 'void')
    _do(admin, verb, order)
    assert _done(verb, order)
