"""Bill, Q857 (2026-12-29): "If an invoice is voided, it needs to return applied payments back to their records regardless of the role
of the person voiding the invoice." Unapply, the command, is accounting's (unapply_commands). The void asks no role of its own: whoever
may save the invoice may void it, and each applied payment comes off it by the same reversal the command writes (cash_door._unwind:
a reversing Pending each), back to what its own cash record has available. The payment stays. A journalized invoice is reversed, not
voided, whoever asks."""
import pytest
from apps.core.models import Pending
from apps.core.services.verbs import run_command
from apps.transactions.models import Cash, Invoice
from tests.command_roles import login, shipped_access  # noqa: F401
from tests.test_an_ended_invoice_counts_nowhere import _figures, _invoice, _order, buyer  # noqa: F401
from tests.test_statement_prints import receivables_settings  # noqa: F401  (autouse)
from tests.test_what_keeps_a_document_out_of_the_gl import admin  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('chart_of_accounts', 'shipped_access')]


def _as(role):
    return login(role)[1]


def _seen():
    """Made here by the ORM, they carry no level; the door gives one to what it makes."""
    from apps.orgs.models import Customer
    from apps.transactions.models import Order
    for model in (Invoice, Cash, Customer, Order):
        model.objects.update(security_level=1)


def _void(client, invoice):
    _seen()
    invoice.refresh_from_db()
    return client.put(f'/wcapi/invoice/{invoice.pk}/', {'version': invoice.version, 'status': 'void'}, format='json')


@pytest.mark.parametrize('role', ['sales', 'support', 'accounting'])
def test_a_void_returns_each_applied_payment_to_its_own_record_whatever_the_role(admin, buyer, role):  # noqa: F811
    """40 due; a check of 15 and cash of 10 applied: 15 due. Voided by one who may not Unapply: 0 due, each payment has its own
    amount available again, and both stay."""
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    run_command(admin, 'add_cash', 'invoice', invoice.pk, {'amount': 15, 'method': 'check'})
    run_command(admin, 'add_cash', 'invoice', invoice.pk, {'amount': 10, 'method': 'cash'})
    assert sorted(float(c.available) for c in Cash.objects.all()) == [0, 0] and _figures(buyer)[0] == 15
    client = _as(role)
    _seen()
    if role != 'accounting':                                    # the command is still accounting's
        refused = client.post(f'/wcapi/invoice/{invoice.pk}/unapply/', {'cash_id': Cash.objects.first().pk}, format='json')
        assert refused.status_code == 403, refused.content
    r = _void(client, invoice)
    assert r.status_code == 200, r.content
    invoice.refresh_from_db()
    assert invoice.status == 'void' and invoice.totals['balance'] == invoice.totals['received'] == 0
    assert sorted((float(c.amount), float(c.available), c.customer_id, c.status not in ('void', 'canceled'))
                  for c in Cash.objects.all()) == [(10, 10, buyer.pk, True), (15, 15, buyer.pk, True)]
    assert _figures(buyer)[0] == 0 and buyer.financial['customer']['deposits']['unapplied'] == 25
    # through Pendings: each application has its reversal
    reversals = Pending.objects.filter(changes__invoice_id=invoice.pk, changes__amount__lt=0)
    assert sorted(abs(float(p.changes['amount'])) for p in reversals) == [10, 15]


def test_a_journalized_invoice_is_still_reversed_not_voided(admin, buyer):  # noqa: F811
    order, line = _order(admin, buyer)
    invoice = _invoice(admin, order, line, 4)
    run_command(admin, 'add_cash', 'invoice', invoice.pk, {'amount': 15, 'method': 'check'})
    run_command(admin, 'journalize', 'invoice', invoice.pk, {})
    r = _void(_as('sales'), invoice)
    assert r.status_code == 409 and 'must_be_reversed' in str(r.content), r.content
    assert float(Cash.objects.get().available) == 0 and Invoice.objects.get(pk=invoice.pk).status != 'void'
