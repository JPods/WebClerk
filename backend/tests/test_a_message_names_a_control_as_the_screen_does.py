"""A refusal that tells a person which control to use spells it as the screen does (the lead, 2026-12-29): Workflow, Settle charge;
Workflow, Settle refund; Workflow, Refund card; Workflow, Complete; Enter Cash (test_cash_commands.py). And it names a control that person has: Refund card
is offered for a card payment only, so a check or cash that is journalized is given back by a reversing cash.
The unsettled and charged card cases are in test_a_document_that_ends_gives_back_what_it_did.py::test_money_a_word_cannot_undo_stays."""
import pytest

from apps.transactions.models import Cash
from tests.test_an_ended_invoice_counts_nowhere import _invoice, _order, _refuse, _status, buyer  # noqa: F401
from tests.test_what_keeps_a_document_out_of_the_gl import admin  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize('state, says, never', [
    ({'gateway': 'spreedly', 'gateway_transaction_id': 'x', 'method': 'card'}, 'refund it (Workflow, Refund card)', 'reversing cash'),
    ({'gateway': 'manual', 'method': 'check'}, 'record a reversing cash', 'Refund card'),
    ({'gateway': '', 'method': 'cash'}, 'record a reversing cash', 'Refund card'),
])
def test_a_journalized_payment_is_given_back_by_what_its_kind_offers(admin, buyer, state, says, never):  # noqa: F811
    cash = Cash.objects.create(customer=buyer, type='cash-in', amount=60, status='released')
    Cash.objects.filter(pk=cash.pk).update(dt_journaled=1790000000000, **state)
    cash.refresh_from_db()
    said = _refuse(lambda: _status(admin, cash, 'void'))
    assert says in said and never not in said and '(Refund)' not in said and 'Unapply' in said, said


def test_an_order_with_invoices_is_sent_to_workflow_complete(admin, buyer):  # noqa: F811
    order, line = _order(admin, buyer)
    _invoice(admin, order, line, 4)
    said = _refuse(lambda: _status(admin, order, 'canceled'), 'order_has_invoices')
    assert 'open the order and choose Workflow, Complete' in said and 'order~complete' not in said, said


def test_the_card_commands_write_a_menu_and_its_entry_one_way():
    """"Workflow, Settle charge", as every message here spells it; cash_commands.py wrote "Workflow > Settle charge" in eight
    places (the lead, 2026-12-29). test_cash_commands.py asserts one of them where it is said."""
    import inspect

    from apps.transactions.services.cash import cash_commands
    source = inspect.getsource(cash_commands)
    assert 'Workflow > ' not in source
    for control in ('Workflow, Settle charge', 'Workflow, Settle refund', 'Workflow, Keys'):
        assert control in ' '.join(source.split()).replace("' f'", '').replace("' '", ''), control
