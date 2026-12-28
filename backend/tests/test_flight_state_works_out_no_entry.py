"""What an invoice posts has one source, the journal preview (L4a-031). The flight state worked out its own
entries, with the item's standard cost for goods and a 5% commission no document carries."""
import pytest

from apps.products.services.inventory.inventory_flight_sim import get_item_flight_state

pytestmark = pytest.mark.django_db


def test_the_flight_state_lists_the_lines_and_makes_no_entry_of_its_own(chart_of_accounts):
    from django.core.management import call_command
    from apps.products.models import Item
    from apps.transactions.models import Invoice, InvoiceLine, Purchase, PurchaseLine
    call_command('seed_shipping_service', verbosity=0)
    call_command('seed_tax_jurisdictions', verbosity=0)
    item = Item.objects.create(ida='SIM', name='Sim', cost={'standard': 50})
    invoice = Invoice.objects.create(security_level=1)
    InvoiceLine.objects.create(invoice=invoice, line_number=1, item_fk=item, item={'item_id': item.pk}, quantity={'active': 4},
                               price={'unit': 100})
    PurchaseLine.objects.create(purchase=Purchase.objects.create(security_level=1), line_number=1,
                                item_fk=item, item={'item_id': item.pk}, quantity={'active': 3}, cost={'unit': 40})
    state = get_item_flight_state(item.pk)
    assert [(l['type'], l['quantity']['active']) for l in state['lines']] == [('invoice_line', 4), ('purchase_line', 3)]
    assert state['lines'][0]['parent_id'] == invoice.pk
    assert not [l for l in state['lines'] if 'gl_impact' in l] and 'commission_rate' not in state


def test_the_flight_transactions_are_read():
    """L4a-031 took the Pending model out of this function with the entries, and every read of it failed."""
    from apps.products.models import Item
    from apps.products.services.inventory.inventory_flight_sim import get_flight_transactions
    item = Item.objects.create(ida='SIM2', name='Sim')
    assert 'error' not in get_flight_transactions(item.pk)
