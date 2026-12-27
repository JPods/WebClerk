"""What a screen reads off a refusal is declared by the command that refuses with it.

Final review, finding 2: receipt~journalize refused 409 unallocated_charges with the charges under
``unallocated``, which its registration declared for the answer and not for the refusal. The
refusal projection (439f38dd) left it out, so accounting got a toast telling them to send
"post_unallocated": true and no dialog to tick. The suite was green because the one test ran the
command as the system actor, which the projection does not touch.

SCREENS_READ is the list: every key the frontend reads off a command's refusal that is not a
plain word (a plain word passes undeclared), with the commands that refuse with it. The scan
below fails when the frontend starts reading a key this list does not hold.
"""
import re
from pathlib import Path

import pytest

from apps.transactions.models import Receipt, ReceiptLine
from tests.command_roles import login, run, shipped_access  # noqa: F401

FRONTEND = Path(__file__).resolve().parents[2] / 'frontend' / 'src'

#: key the screen reads -> (where it reads it, the commands whose refusal carries it, plain word?).
#: A plain word (a number, a string, a list of them) passes the projection undeclared; rows and
#: figures of a record leave only as the command declares them (register_command refused=).
SCREENS_READ = {
    'unallocated': ('components/common/WorkflowSelect.tsx', [('receipt', 'journalize')], False),
    'open_lines': ('components/common/WorkflowSelect.tsx', [('order', 'complete')], False),
    'command': ('components/common/WorkflowSelect.tsx', [], True),  # has_login: the word 'reset', when a link can be sent
    'running': ('components/clock/clock.ts',
                [('action', v) for v in ('clock_in', 'clock_out', 'clock_change', 'clock_remove')], False),
    'id': ('components/clock/clock.ts', [], True),                  # clock_too_long: the entry's id
    'action_id': ('components/clock/clock.ts', [], True),
    'dt_in': ('components/clock/clock.ts', [], True),
    'contact_id': ('components/common/CommunicationCard.tsx', [], True),   # email_in_use, by the save road
}
#: What the open-lines dialog reads of the same refusal (OrderOpenLinesDialog.OpenLines).
OPEN_LINES_DIALOG = ('open_lines', 'open_line_count', 'value', 'currency', 'open_packages',
                     'made_from_left_open', 'completing_does')
#: Declared though no screen reads it: order~to_invoice names each short line (convert.py).
ALSO_DECLARED = {('order', 'to_invoice'): ('short',)}


def _declared(model_key, verb):
    from apps.core.services.verbs import COMMANDS
    part = COMMANDS[(model_key, verb)]['refused']
    return set(part.says) | set(part.tells) | set(part.shows) | set(part.holds)


def test_every_row_a_screen_reads_off_a_refusal_is_declared_by_its_command():
    for key, (_where, commands, plain) in SCREENS_READ.items():
        assert plain or commands, key
        for model_key, verb in commands:
            assert key in _declared(model_key, verb), f'{model_key}~{verb} does not declare {key!r} in refused='
    assert set(OPEN_LINES_DIALOG) <= _declared('order', 'complete')
    for (model_key, verb), keys in ALSO_DECLARED.items():
        assert set(keys) <= _declared(model_key, verb)


def test_the_list_holds_every_key_the_frontend_reads_off_a_refusal():
    """The frontend reads a refusal's details as ``details.<key>`` (refusedFrom's details, or the
    error's), and order~complete's whole error as ``error.open_lines``. A new read fails here
    until the key is in SCREENS_READ, with the command that declares it."""
    reads = {}
    for path in sorted(FRONTEND.rglob('*.ts*')):
        where = path.relative_to(FRONTEND).as_posix()
        if '.test.' in path.name or where.startswith('pages/tools/'):      # tests; the parades read no refusal
            continue
        text = path.read_text()
        if 'refusedFrom' not in text and 'data?.error' not in text:
            continue
        found = set(re.findall(r'details(?: as any\))?\??\.([a-z_]+)', text))
        if where == 'components/common/WorkflowSelect.tsx':
            found |= set(re.findall(r'\berror\.([a-z_]+)', text))
        for key in found - {'filter'}:                                      # wcapi.ts: Array.filter on a list of words
            reads.setdefault(key, set()).add(where)
    assert FRONTEND.is_dir() and reads, 'the frontend source was not found beside the backend'
    assert set(reads) == set(SCREENS_READ), reads
    for key, (where, _commands, _plain) in SCREENS_READ.items():
        assert where in reads[key]


@pytest.fixture
def receipt_with_a_charge_no_line_carries(chart_of_accounts):
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.products.models import Item, Warehouse
    item = Item.objects.create(name='Landed part', ida='RK-1', security_level=1)
    warehouse = Warehouse.objects.create(name='RK WH', code='RKWH')
    vendor = Receipt._meta.get_field('vendor').related_model.objects.create(company='RK Vendor', security_level=1)
    receipt = Receipt.objects.create(vendor_id=vendor.pk, terms='N30', security_level=1, allocations={
        'freight': 10, 'duty': 0, 'handling': 0, 'vat': 0,
        'method': {'freight': 'value', 'duty': 'value', 'handling': 'value', 'vat': 'value'}})
    line = ReceiptLine.objects.create(receipt=receipt, line_number=10, item_fk=item, item={'id': item.pk},
                                      quantity={'active': 0, 'staged': 7}, warehouse=warehouse,
                                      cost={'unit': 6.0, 'precision': 2})
    save_record(Actor.system(), {'id': receipt.pk, 'lines': [{'id': line.pk, 'quantity': {'active': 7}}]},
                model_key='receipt')
    receipt.refresh_from_db()
    assert receipt.totals['unallocated']['freight'] == 10.0
    return receipt


def test_accounting_is_shown_the_unallocated_charges_and_confirms_them(shipped_access, receipt_with_a_charge_no_line_carries):
    receipt = receipt_with_a_charge_no_line_carries
    _person, accounting = login('accounting')

    refused = run(accounting, 'receipt', receipt.pk, 'journalize')

    assert refused.status_code == 409, refused.content
    error = refused.json()['error']
    assert error['code'] == 'unallocated_charges'
    assert error['details']['unallocated'] == {'freight': 10.0}             # what the dialog lists

    posted = run(accounting, 'receipt', receipt.pk, 'journalize', {'post_unallocated': True})
    assert posted.status_code == 200, posted.content
    assert posted.json()['data']['result']['unallocated'] == {'freight': 10.0}


def test_an_order_with_nothing_in_stock_names_its_short_lines_to_whoever_reads_them(shipped_access, chart_of_accounts):
    """The refusal sent ``short`` undeclared: left out, and an error in the log each time."""
    from apps.orgs.models import OrgBase
    from apps.products.models import Item
    from apps.transactions.models import Order, OrderLine
    buyer = OrgBase.objects.create(company='Short Buyer', org_type='customer', is_active=True, security_level=1)
    item = Item.objects.create(name='Owed', sku='OWED', security_level=1,
                               quantity={'on_hand': -2, 'allocated': 0, 'available': -2})
    order = Order.objects.create(status='released', customer_id=buyer.pk, security_level=1, terms='N30',
                                 finance={'sales_tax_rate': 0})
    OrderLine.objects.create(order=order, item={'item_id': item.pk, 'id_num': item.pk, 'description': item.name},
                             item_fk=item, quantity={'active': 3}, price={'unit': 10, 'precision': 2}, cost={'unit': 0})
    _person, accounting = login('accounting')

    refused = run(accounting, 'order', order.pk, 'to_invoice')

    assert refused.status_code == 400, refused.content
    error = refused.json()['error']
    assert error['code'] == 'nothing_in_stock' and error['details'] == {'short': [{'item': 'OWED', 'asked': 3.0}]}
