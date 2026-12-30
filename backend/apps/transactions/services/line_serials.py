"""The serial numbers of a line: its quantity is their count.

Bill, 2026-12-05, of WC2: "opened a dialog for invoice_line.quantity.active for the users to choose
available serial numbers. the .available was limited to the count of selected serial records", and
"this is assigning serial numbers is also true for receipt.quantity.active".

For an item flagged serialized (item.flags.serialized):

    invoice_line~serials {serial_ids: [..]}     the units this line ships, chosen from the item's
                                                units in stock. A unit added is issued to the
                                                invoice's customer (serial~issue, with the item's
                                                warranty terms); a unit taken off goes back to stock.
    receipt_line~serials {serial_idas: [".."]}  the serial numbers this line received. A number
                                                added is a new unit in stock (receive_unit); a
                                                number taken off, still only received, is deleted.

Either way the list sent is the whole list, and the line's quantity.active becomes its length,
saved through the document as every line change is. The rule the other way is `check`: a save
that changes such a line's quantity to anything but the count of its serials is refused and told
this command. A new line arriving with a quantity (a converted order) is not refused; the save
carries a note that its units have no serial numbers yet.

A unit leaves a line one way, `give_up`: taken off its list by the command, or all of them when the
document ends and is not journalized (ended.py). What a document that ends does with its units is
the functions under "a line gives its units up", and nowhere else. A line that is deleted does the same (leave_with).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

#: line model -> (document key, the units a serial may be in to be chosen)
DOCUMENTS = {'invoice_line': 'invoice', 'receipt_line': 'receipt'}
IN_STOCK = ('available', 'received')


def _item(line):
    from apps.products.models.item import Item
    from apps.transactions.models.base_line_model import line_item_id
    item_id = line_item_id(line)
    return Item.objects.filter(pk=item_id).first() if item_id else None


def serials_of(line, model_key: str):
    """The units a line holds: issued by an invoice line, received by a receipt line."""
    from apps.products.models.serial import Serial
    if not line.pk:
        return Serial.objects.none()
    if model_key == 'invoice_line':
        return Serial.objects.filter(config__sales_line_ref=line.pk, status='issued',
                                     refs__links__invoice__contains=[{'id': line.invoice_id}])
    return Serial.objects.filter(refs__source__receipt_line_id=line.pk)


# ── a line gives its units up ──
# Bill, 2026-12-29: "Unjournalized transations can be canceled, returning acted on items back to their original inventory and
# other transaction states." For serial numbers he ruled it so (Q860, 2026-12-29: yes): a canceled receipt's units are gone, a voided
# invoice's are available again with the warranty cleared. The rule is these functions; change it here.
#   an invoice line's units go back to stock: available, nobody's, no warranty running (Serial.make_available)
#   a receipt line's units, still only received, are deleted: the receipt that made them did not happen
#   so is one an invoice line shipped and then gave up (its invoice ended, or it was taken off the line): that sale did
#       not happen either, the unit is in stock and nobody's, and it reads available, not received (never_left;
#       browser walk 2026-12-30, defect 24: such a receipt could not be canceled)
#   a receipt line's unit that has moved on (issued, returned, inspected and made available, scrapped) stays, and so
#       does the receipt (stuck)
#   set back, a serialized line holds the units it has, which is none until a person names them again (held_again)

#: What the unit's history says when an invoice line gives it up (Serial.make_available's note).
GIVEN_UP = 'the invoice line that shipped it gave it up'


def never_left(unit) -> bool:
    """A receipt's unit that is as the receipt left it: received, or available because every invoice line that shipped
    it gave it up again. Its own history says so (config.actions, the one history of a unit): nothing in it but its
    receipt, those sales and their undoing. A unit that came back another way (returned and inspected, a claim
    resolved to stock) was really sold, and stays with its receipt."""
    from apps.products.models.serial import Serial
    if unit.status == 'received':
        return True
    if unit.status != 'available':
        return False

    def undone(entry) -> bool:
        action = str(entry.get('action') or '')
        return (action.startswith(Serial.RECEIVED) or action == Serial.ISSUED
                or (action == Serial.MADE_AVAILABLE and entry.get('notes') == GIVEN_UP))
    return all(undone(entry) for entry in (unit.config or {}).get('actions') or [] if isinstance(entry, dict))


def stuck(line, model_key: str) -> list:
    """The units a line cannot give up: a receipt line's that have moved on (never_left)."""
    if model_key != 'receipt_line':
        return []
    return [unit for unit in serials_of(line, model_key).order_by('serial_ida') if not never_left(unit)]


def stuck_says(line, model_key: str) -> str:
    """Why the line cannot give its units up, naming each, or ''. The words of a document that ends (ended.py) and of a line
    that is deleted (hard_delete.py)."""
    moved_on = stuck(line, model_key)
    if not moved_on:
        return ''
    units, many = ', '.join(f'{unit.serial_ida} ({unit.status})' for unit in moved_on), len(moved_on) > 1
    return (f'serial number{"s" if many else ""} {units} moved on after this receipt received {"them" if many else "it"}, so '
            f'{"they" if many else "it"} cannot be taken off it. Keep this receipt, and correct the stock with an inventory '
            f'adjustment (a count workorder).')


def leave_with(line) -> None:
    """A line that is deleted gives its units up first, as its document does when it ends: refused, naming them, if one cannot go."""
    from apps.core.services.door import Refused
    model_key = {'invoiceline': 'invoice_line', 'receiptline': 'receipt_line'}.get(line._meta.model_name)
    if model_key is None or not line.pk:
        return
    why = stuck_says(line, model_key)
    if why:
        raise Refused(409, 'cannot_go_back', f'Line {line.line_number or line.pk} was not deleted, and nothing was changed: {why}',
                      {'line_id': line.pk})
    give_up(line, model_key)


def give_up(line, model_key: str, units: Optional[list] = None) -> None:
    """These units leave the line, or all it holds. The caller sets the line's quantity."""
    from apps.core.services.door import Refused
    from apps.products.models.serial import Serial
    units = list(serials_of(line, model_key)) if units is None else list(units)
    if model_key == 'invoice_line':
        for unit in units:
            unit.make_available(notes=GIVEN_UP)
        return
    for unit in units:
        if not never_left(unit):
            raise Refused(409, 'unit_moved_on', f'Serial {unit.serial_ida} is {unit.status}; it cannot be taken off the receipt.',
                          {'serial_id': unit.pk, 'status': unit.status})
    Serial.objects.filter(pk__in=[unit.pk for unit in units]).delete()


def held_again(line, model_key: str, quantity: float) -> float:
    """What a line holds when its document is set back from ended: the quantity it had, or for a serialized item the count of the
    serial numbers it has now."""
    item = _item(line)
    if item is None or not item.is_serialized:
        return quantity
    return float(serials_of(line, model_key).count())


def check(line, model_key: str, before_active: Optional[float]) -> Optional[str]:
    """Called by the line engine before a line is saved. Returns a note, or raises Refused."""
    from apps.core.services.door import Refused
    if model_key not in DOCUMENTS:
        return None
    active = float(((line.quantity or {}) if isinstance(line.quantity, dict) else {}).get('active') or 0)
    if active <= 0 or (before_active is not None and float(before_active) == active):
        return None
    item = _item(line)
    if item is None or not item.is_serialized:
        return None
    count = serials_of(line, model_key).count()
    if count == active:
        return None
    what = 'ships' if model_key == 'invoice_line' else 'received'
    if before_active is None:
        return (f'{item.ida}: {active:g} {what} with {count} serial number(s). '
                f'Name them on the line; its quantity is their count.')
    raise Refused(409, 'quantity_is_serial_count',
                  f'{item.ida} is serialized: the quantity is the count of its serial numbers '
                  f'({count} now). Choose them with {model_key}~serials and the quantity follows.',
                  {'command': 'serials', 'line_id': line.pk, 'serials': count, 'quantity': active})


def _set_quantity(ctx, line, model_key: str, count: int) -> None:
    from apps.core.services.save import save_record
    doc_key = DOCUMENTS[model_key]
    line.refresh_from_db()
    if float((line.quantity or {}).get('active') or 0) == count:
        return
    doc = getattr(line, doc_key)
    from django.core.exceptions import ValidationError
    from apps.core.services.door import Refused
    try:
        save_record(ctx.actor, {'lines': [{'id': line.pk, 'version': line.version, '_dirty': True,
                                           'quantity': {'active': count}}]},
                    model_key=doc_key, record_id=doc.pk, expected_version=doc.version)
    except ValidationError as exc:
        # The line cannot hold the quantity yet (a receipt line with no warehouse has no layer
        # to land in). Nothing is kept: the command's transaction rolls the units back too.
        raise Refused(409, 'line_not_ready', '; '.join(exc.messages), {'line_id': line.pk})


def _serialized_item(line, model_key: str):
    from apps.core.services.door import Refused
    item = _item(line)
    if item is None or not item.is_serialized:
        raise Refused(409, 'not_serialized',
                      f'{item.ida if item else "This line"} is not a serialized item; type its quantity.',
                      {'line_id': line.pk})
    return item


def _result(line, model_key: str) -> Dict[str, Any]:
    line.refresh_from_db()
    units = [{'id': s.pk, 'serial_ida': s.serial_ida, 'status': s.status}
             for s in serials_of(line, model_key).order_by('serial_ida')]
    return {'line_id': line.pk, 'quantity': float((line.quantity or {}).get('active') or 0), 'serials': units}


def choose(ctx) -> Dict[str, Any]:
    """invoice_line~serials {serial_ids}: the units this line ships."""
    from apps.core.services.door import Refused
    from apps.core.services.verbs import run_command
    from apps.products.models.serial import Serial
    line, data = ctx.obj, ctx.data or {}
    item = _serialized_item(line, 'invoice_line')
    wanted = data.get('serial_ids')
    if not isinstance(wanted, list):
        raise Refused(400, 'serial_ids_required', 'Send "serial_ids": the whole list of units this line ships.')
    wanted = [int(x) for x in wanted]
    invoice = line.invoice
    if not invoice.customer_id:
        raise Refused(409, 'customer_required', 'Name the invoice\'s customer first; the units are issued to them.')
    held = {s.pk: s for s in serials_of(line, 'invoice_line')}
    give_up(line, 'invoice_line', [held[pk] for pk in held if pk not in wanted])
    for pk in [p for p in wanted if p not in held]:
        unit = Serial.objects.select_for_update().filter(pk=pk).first()
        if unit is None or (unit.item_id != item.pk and unit.item_ida != item.ida):
            raise Refused(409, 'not_this_item', f'Unit {pk} is not a unit of {item.ida}.', {'serial_id': pk})
        if unit.status not in IN_STOCK:
            raise Refused(409, 'not_in_stock', f'Serial {unit.serial_ida} is {unit.status}, not in stock.',
                          {'serial_id': pk, 'status': unit.status})
        run_command(ctx.actor, 'issue', 'serial', pk,
                    {'customer_id': invoice.customer_id, 'invoice_id': invoice.pk, 'invoice_line_id': line.pk})
    _set_quantity(ctx, line, 'invoice_line', len(set(wanted)))
    return _result(line, 'invoice_line')


def received(ctx) -> Dict[str, Any]:
    """receipt_line~serials {serial_idas}: the serial numbers this line received."""
    from apps.core.services.door import Refused
    from apps.products.services.serial.serial_receive import receive_unit
    line, data = ctx.obj, ctx.data or {}
    item = _serialized_item(line, 'receipt_line')
    wanted = data.get('serial_idas')
    if not isinstance(wanted, list):
        raise Refused(400, 'serial_idas_required', 'Send "serial_idas": the whole list of serial numbers this line received.')
    wanted = [str(x).strip() for x in wanted if str(x).strip()]
    if len(set(wanted)) != len(wanted):
        raise Refused(400, 'serial_twice', 'A serial number is in the list twice.')
    held = {s.serial_ida: s for s in serials_of(line, 'receipt_line')}
    give_up(line, 'receipt_line', [held[ida] for ida in held if ida not in wanted])
    receipt = line.receipt
    cost = float(((line.cost or {}) if isinstance(getattr(line, 'cost', None), dict) else {}).get('unit') or 0)
    for ida in [i for i in wanted if i not in held]:
        receive_unit(ctx.actor, item.pk, ida, vendor_id=getattr(receipt, 'vendor_id', None), cost=cost,
                     receipt_line_id=line.pk)
    _set_quantity(ctx, line, 'receipt_line', len(wanted))
    return _result(line, 'receipt_line')


def in_stock(item_id: int) -> List[Dict[str, Any]]:
    """The item's units a line may ship."""
    from apps.products.models.serial import Serial
    return [{'id': s.pk, 'serial_ida': s.serial_ida, 'status': s.status}
            for s in Serial.objects.filter(item_id=item_id, status__in=IN_STOCK).order_by('serial_ida')]


def register() -> None:
    from apps.core.services.verbs import register_command
    from apps.core.services.verbs import PARTY_POSTS, Holds
    # The units are serial records: each goes to a caller who could read it, as they read it (F7).
    units = dict(says=('line_id',), shows={'quantity': 'quantity.active'}, holds={'serials': Holds('serial', by='id')},
                 posts=('serial', 'action', 'item', 'inventory_layer', 'products.inventorymovement', *PARTY_POSTS))
    register_command('invoice_line', 'serials', choose, **units)
    register_command('receipt_line', 'serials', received, **units)
