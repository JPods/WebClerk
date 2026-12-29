"""The lines of a document — the one line engine, run by the save door.

A header saved with ``lines`` (order, invoice, purchase, workorder, quote) has its lines
written here, inside the door's unit of work, after the header is persisted and before
the derived work is flushed. Each line's own door (line_door) writes the Pending for what
the line holds, so the stock and money move with the line, once.

This was two engines until 2026-09-24: this file, and the loop inside
``save_transaction_with_lines`` behind ``/wcapi/transaction/save/``. That loop was the
stricter one, so it is what survives (Bill, 2026-09-24: one door per verb; the route is
deleted, its work moves into the save and the document hooks):

- a line is looked up among **this header's** lines, locked; a line of another document
  is not found, whatever id the payload names;
- a line that is not found is refused, never skipped (Axiom 6);
- only the line's own fields are written; any other key (``pk``) is refused, never dropped
  (A3-H-1: ``{"id": 5, "pk": 9999}`` wrote line 5's data over line 9999 of any document);
- a line's identity never changes: its document, and its item's id, ida and uuid (Bill,
  2026-10-07) — to change the item, delete the line and add one;
- a line sent with its ``version`` is refused 412 when another save changed it first;
- a JSON field on an update merges into what the line holds;
- a new receipt line of a stocked item names the warehouse its goods land in (Bill, 2026-12-20);
- a new line with no number takes the header's next ``line_increment``;
- a line marked ``_dirty: false`` is left as it is; ``_delete: true`` deletes it;
- ``totals`` are the engine's, never the caller's;
- a value is read, refused and coached as the same value on a header is (_line_value, _judge_line; L9-022);
- the header's ``refs.links.<model>_line`` list is the line signal's to keep, once per unit.
"""
from __future__ import annotations

import logging

from django.db import models

from apps.core.constants.model_registry import get_model
from apps.core.services.door import Refused
from common.schemas.carrier import read_carrier

console_logger = logging.getLogger('console')

# A receipt's lines were dropped without a word until 2026-09-27 (found building purchase.receive,
# R3). Lines sent to any other model are refused, never dropped. Requisition is one: on hold until
# 2026-11-27 (Bill, 2026-09-27; action 31281), its lines are refused until the review.
HEADER_MODELS = frozenset({'order', 'invoice', 'purchase', 'workorder', 'quote', 'receipt'})

#: The documents we sell on: a line's price is ours to ask and its cost is ours to know.
SELL_MODELS = frozenset({'quote', 'order', 'invoice'})

LINE_MODEL_MAP = {
    'order': ('OrderLine', 'order'),
    'invoice': ('InvoiceLine', 'invoice'),
    'purchase': ('PurchaseLine', 'purchase'),
    'workorder': ('WorkOrderLine', 'workorder'),
    'quote': ('QuoteLine', 'quote'),
    'receipt': ('ReceiptLine', 'receipt'),
}

#: JSON fields an update merges into, keeping the keys the payload does not name.
MERGE_FIELDS = frozenset({'item', 'quantity', 'cost', 'price', 'tax', 'action', 'physical',
                          'flow', 'source',
                          'refs'})     # a line's refs.contacts is sent alone (readme 109 P6)


def _normalize_model_key(model_key: str) -> str:
    return model_key.replace('_', '').lower()


def _is_new_line(line_id) -> bool:
    """Detect new lines: null, temp-*, or negative IDs."""
    if line_id is None:
        return True
    if isinstance(line_id, str) and line_id.startswith('temp-'):
        return True
    if isinstance(line_id, (int, float)) and line_id < 0:
        return True
    return False


#: What names a line's item. None of it changes once the line is saved (Bill, 2026-10-07).
ITEM_IDENTITY_KEYS = ('ida_item', 'uuid_item')


def _writable_fields(line_model, skip_fields: tuple) -> dict:
    """The keys a line payload may name → the attribute each one writes.

    A line's concrete fields, by name and by column (``item_fk`` and ``item_fk_id`` both
    write ``item_fk_id``). Nothing else: ``pk``, a property or a reverse relation is no field
    of the line, and is refused rather than set (A3-H-1).
    """
    writable = {}
    for f in line_model._meta.concrete_fields:
        for key in (f.name, f.attname):
            if key not in skip_fields:
                writable[key] = f.attname
    return writable


def _stamp_line_comments(line_data: dict, actor) -> None:
    """A comment entry sent with a line (an adjust line's reason) is stamped by the server with
    who and when, as CommentsPanel's are; an entry that already carries its time is left alone."""
    from apps.core.services.comment_stamp import stamp
    comments = line_data.get('comments')
    if not isinstance(comments, dict):
        return
    user = getattr(actor, 'user', None) if actor is not None else None
    for channel, entries in comments.items():
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict) and not entry.get('time'):
                entry.update({k: v for k, v in stamp(user, channel).items() if not entry.get(k)})


def _copy_line_fields(line_obj, line_data: dict, skip_fields: tuple, writable: dict,
                      merge: bool, model_key: str):
    """Copy the line's own fields from line_data; refuse any key that is not one."""
    from apps.core.services.save_field_assignment import _coach_unknown
    from apps.core.services.dt_fields import SYSTEM_DT_FIELDS
    from apps.core.services.save import _same_as_stored

    unknown = [key for key in line_data
               if key not in skip_fields and key != 'version' and not key.startswith('_')
               and key not in writable]
    if unknown:
        json_names = {f.name for f in type(line_obj)._meta.concrete_fields
                      if isinstance(f, models.JSONField)}
        details = [_coach_unknown(key, type(line_obj), json_names) for key in unknown]
        raise Refused(400, 'unknown_field', f"Not fields of a {model_key} line: " + '; '.join(details),
                      {'line_id': line_data.get('id'), 'unknown': details})
    refused = []
    for field_name, field_value in line_data.items():
        if field_name in skip_fields or field_name == 'version' or field_name.startswith('_'):
            continue
        attname = writable[field_name]
        if attname in SYSTEM_DT_FIELDS or (attname == 'ida' and line_obj.pk):
            # Written by its event, as on the header (Bill, 2026-09-28): an echo is left alone.
            if not _same_as_stored(line_obj, attname, field_value):
                raise Refused(400, 'system_field' if attname != 'ida' else 'ida_locked',
                              f"A line's {attname} is the server's; it cannot be sent.",
                              {'line_id': line_obj.pk, 'field': attname})
            continue
        if merge and attname in MERGE_FIELDS and isinstance(field_value, dict):
            held = getattr(line_obj, attname, None)
            if isinstance(held, dict) and held:
                field_value = {**held, **field_value}
        try:
            setattr(line_obj, attname, _line_value(line_obj, attname, field_value))
        except _LeaveAsItIs:
            continue
        except ValueError as e:
            refused.append(f'{field_name}: {e}')
    if refused:
        raise Refused(400, 'invalid_field', 'Not saved: ' + '; '.join(refused), refused)


class _LeaveAsItIs(Exception):
    """An empty box sent for a number that must have a value: the line keeps the one it has."""


def _line_value(line_obj, attname: str, value):
    """The value as the line's column holds it, read as a header's is (save_field_assignment): its size,
    no file in a text field, a number for a number. Raises ValueError in words for the person."""
    from apps.core.services.save_field_assignment import NUMERIC_FIELD_NAMES, _check_binary_content, check_field_size, column_value
    from common.models import save_field_cap
    line_model = type(line_obj)
    field = line_model._meta.get_field(attname)
    if value == '' and (field.is_relation or type(field).__name__ in NUMERIC_FIELD_NAMES):
        if not field.null:
            raise _LeaveAsItIs
        return None
    if value is None:
        return None
    binary = _check_binary_content(value, attname, line_model._meta.model_name)
    if binary:
        raise ValueError(binary)
    cap = save_field_cap(line_model, attname)
    if cap is not None:
        check_field_size(value, cap, attname)
    if isinstance(field, models.JSONField):
        if not isinstance(value, (dict, list)):
            raise ValueError(f'holds an object or a list, not {str(value)[:40]!r}')
        return value
    if field.is_relation:
        value = value.get('id') if isinstance(value, dict) else value      # {id, ida, name}, as it is served
        if not str(value).strip().isdigit() or int(value) < 1:          # no record is 0, and the database refuses it
            raise ValueError(f'{str(value)[:40]!r} is not the id of a record')
        return int(value)
    return column_value(value, line_model, attname)


def _judge_line(line_obj, was: dict, line_data: dict, actor, line_key: str) -> None:
    """What the header's fields are held to once they are set (save._write): terms and price level that
    exist, listed values, text that fits its column, envelopes their schemas accept."""
    from apps.core.services import save
    from apps.core.services.save_envelope import refused_by_schema
    try:
        save._terms_are_named(line_obj, was)
        save._price_level_is_named(line_obj, was)
        if actor is not None:
            save._values_are_listed(actor, line_obj, was, line_key)
        save._values_fit(line_obj, was, line_key)
        refused = refused_by_schema(line_obj, line_key, line_data, was)
        if refused:
            raise Refused(400, 'envelope_invalid', f'Envelope validation failed: {refused}', refused)
    except Refused as e:
        e.message = f"Line {line_obj.line_number or line_obj.pk or '(new)'}: {e.message}"
        e.args = (e.message,)
        raise


def _keep_hidden_commission(line_obj, stored, actor, norm_model: str, notes: list) -> None:
    """On a quote or order line, the shares of a commission a rep is not shown stand (with_hidden_commission)."""
    from apps.core.services.access import REP_SELLS
    from apps.core.services.field_projection import SHARED_COMMISSION, with_hidden_commission
    if norm_model not in REP_SELLS:
        return
    line_obj.commission, whole = with_hidden_commission(actor, stored, line_obj.commission)
    if not whole and SHARED_COMMISSION not in notes:
        notes.append(SHARED_COMMISSION)


def _item_id(envelope) -> object:
    if not isinstance(envelope, dict):
        return None
    return envelope.get('item_id') or envelope.get('id')


def _derive_item_fk(line_obj, line_data: dict):
    """Set item_fk_id from item envelope if not already set."""
    if getattr(line_obj, 'item_fk_id', None):
        return
    item_id = _item_id(line_data.get('item'))
    if item_id:
        line_obj.item_fk_id = item_id


def _same(a, b) -> bool:
    return (a in (None, '') and b in (None, '')) or str(a) == str(b)


def _item_identity(line_obj) -> dict:
    envelope = getattr(line_obj, 'item', None) or {}
    envelope = envelope if isinstance(envelope, dict) else {}
    return {'item_fk_id': getattr(line_obj, 'item_fk_id', None), 'item_id': _item_id(envelope),
            **{k: envelope.get(k) for k in ITEM_IDENTITY_KEYS}}


def _refuse_identity_change(line_obj, held: dict, model_key: str) -> None:
    """A saved line's item is its identity: id, ida and uuid never change (Bill, 2026-10-07).
    To change the item, delete the line and add one."""
    now = _item_identity(line_obj)
    changed = sorted(k for k in now if not _same(held[k], now[k])
                     # the column filled from the envelope it already held is not a change
                     and not (k == 'item_fk_id' and held[k] in (None, '')
                              and _same(now[k], held['item_id'])))
    if changed:
        if line_obj._meta.model_name == 'purchaseline':
            from apps.transactions.services import reversal
            reversal.refuse_line(line_obj, line_obj._loaded, line_obj._held_values())
        raise Refused(
            400, 'line_item_change',
            f"Line {line_obj.pk} of this {model_key} is item {held['item_id'] or held['item_fk_id']}; "
            f"its item cannot change ({', '.join(changed)}). Delete the line and add a new one.",
            {'line_id': line_obj.pk, 'changed': changed,
             'held': {k: held[k] for k in changed}, 'offered': {k: now[k] for k in changed}})


def _settle_new_line_item(line_obj, model_key: str) -> None:
    """A new line's item is named once, and named the same everywhere: the column, the
    envelope's id, and the ida and uuid of that Item. A blank ida or uuid is filled from the
    Item; one that names another item is refused."""
    ident = _item_identity(line_obj)
    if ident['item_fk_id'] and ident['item_id'] and not _same(ident['item_fk_id'], ident['item_id']):
        raise Refused(400, 'line_item_mismatch',
                      f"item_fk {ident['item_fk_id']} and item.item_id {ident['item_id']} name two items.",
                      {'item_fk_id': ident['item_fk_id'], 'item_id': ident['item_id']})
    item_pk = ident['item_fk_id'] or ident['item_id']
    if not item_pk:
        return                                  # a line with no item (shipping, a note)
    from apps.products.models import Item
    item = Item.objects.filter(pk=_as_pk(item_pk)).only('pk', 'ida', 'uuid').first()
    if item is None:
        raise Refused(400, 'line_item_not_found', f'Item {item_pk} does not exist.', {'item_id': item_pk})
    truth = {'ida_item': item.ida or '', 'uuid_item': str(item.uuid) if item.uuid else ''}
    wrong = sorted(k for k in ITEM_IDENTITY_KEYS if ident[k] not in (None, '') and not _same(ident[k], truth[k]))
    if wrong:
        raise Refused(400, 'line_item_mismatch',
                      f"Item {item.pk} is {truth['ida_item']}; the line names another ({', '.join(wrong)}).",
                      {'item_id': item.pk, 'offered': {k: ident[k] for k in wrong},
                       'item': {k: truth[k] for k in wrong}})
    envelope = dict(getattr(line_obj, 'item', None) or {})
    envelope.update({'item_id': item.pk, **truth})
    line_obj.item = envelope
    line_obj.item_fk_id = item.pk


#: What comes off a cost, by percent or as an amount for the whole line.
COST_DISCOUNTS = ('discount_percent', 'discount_amount')


def filled_cost(line_obj, actor=None):
    """The cost a new line gets when its caller sent none, {unit, and a discount}, or None for a line with no item.
    The one function: the save fills with it (_fill_unsent_cost) and the cost log measures a new
    line against it (cost_log._filled).

    A receipt line that names its purchase line (refs.source.purchase_line_id, as
    purchase~to_receipt writes it) costs what that purchase line does: the price agreed with the
    vendor, which becomes the stock layer. It was filled at the item's cost (final review 6: a
    purchase line at 30 was received at the item's 45). The purchase line must be of the same
    item and one the caller could read by the read door. Stock a count or adjustment found: the
    item's average (WorkOrderLine.found_cost; Bill, Q560); stock it found missing: none. Every
    other line: the item's own (resolve_cost)."""
    from apps.products.services.price_resolver import resolve_cost
    from apps.transactions.services.line_door import is_correction
    if not line_obj.item_fk_id:
        return None
    if is_correction(line_obj):
        return float(line_obj.found_cost().unit) if line_obj.found_qty else None
    named = named_purchase_cost(line_obj, actor)
    return named or {'unit': float(resolve_cost(line_obj.item_fk_id).unit)}


def named_purchase_cost(line_obj, actor=None):
    """The cost of the purchase line a receipt line names, its unit and the discount agreed on it, or
    None when it names none (or one of another item, or one whose purchase the caller could not read
    by the read door). A flat discount is the whole purchase line's: the line's save takes its share
    (line_parent.prorate_flat_discount)."""
    from apps.core.services.record_serialize import visible_queryset
    from apps.transactions.services.line_parent import parent_line_id_from_refs
    if line_obj._meta.model_name != 'receiptline' or not line_obj.item_fk_id:
        return None
    source_id = parent_line_id_from_refs(line_obj)
    source = (get_model('purchaseline').objects.filter(pk=source_id, item_fk_id=line_obj.item_fk_id).first()
              if source_id else None)
    if source is None:
        return None
    if actor is not None and actor.is_guarded and \
            not visible_queryset('purchase', actor=actor)[1].filter(pk=source.purchase_id).exists():
        return None
    cost = source.cost if isinstance(source.cost, dict) else {}
    if cost.get('unit') in (None, ''):
        return None
    return {'unit': float(cost['unit']), **{key: float(cost[key]) for key in COST_DISCOUNTS if cost.get(key)}}


def _fill_unsent_cost(line_obj, line_data: dict, actor=None) -> None:
    """A new line that reaches here with no cost.unit gets the server's figure (filled_cost: the
    purchase line's for a receipt line that names one, else the item's own), whoever saves it:
    the server is the source of the figure and the screen's is a preview. That is a
    line whose caller sent none, and a line whose caller's cost was taken off before here (a role
    not shown cost, drop_unseen_cost; a role that may not edit the leaf). A cost a permitted
    caller typed stands, 0 included. Without this a sell line cost nothing and read 100% margin,
    and a purchase line was saved at 0 (it was filled only for a login not shown cost, Q628).
    A count or adjust line settles its own once its save has taken the book (WorkOrderLine.save)."""
    from apps.transactions.services.line_door import is_correction
    if not line_obj.item_fk_id or is_correction(line_obj):
        return
    sent = line_data.get('cost') if isinstance(line_data.get('cost'), dict) else {}
    if sent.get('unit') in (None, ''):
        held = line_obj.cost if isinstance(line_obj.cost, dict) else {}
        filled = filled_cost(line_obj, actor)
        if any(sent.get(key) not in (None, '') for key in COST_DISCOUNTS):
            filled = {'unit': filled['unit']}                      # the discount is the caller's
        line_obj.cost = {**held, **filled}


def _is_the_servers_cost(line: dict) -> bool:
    """A new line sent with the cost the server gives it anyway (resolve_cost, which the screen shows
    beside the price it picked): nobody typed it, so nothing is said about it. Asked only for a role
    that sees cost; for another the silence would tell them the figure."""
    from apps.products.services.price_resolver import resolve_cost
    item = line.get('item') if isinstance(line.get('item'), dict) else {}
    item_id, cost = item.get('item_id') or line.get('item_id'), line.get('cost')
    if str(line.get('id') or '-').isdigit() or not item_id or not isinstance(cost, dict) or set(cost) != {'unit'}:
        return False
    try:
        return _same_number(cost['unit'], resolve_cost(int(item_id)).unit)
    except (TypeError, ValueError):
        return False


def drop_unseen_cost(actor, model_key: str, data: dict) -> str:
    """Take the cost off the sell lines a caller sent when their role is not shown it (the role data
    says, price_resolver.sees_cost_and_margin) or may not set it (their edit list on the document): zero or
    any other figure, on a new line or a saved one. The server's own stands: _fill_unsent_cost on a new
    line, the stored one on a saved line. Lines the server built (a conversion's) do not come here.
    Returns what to tell the caller, or '' (none was sent, or only the server's own came back)."""
    from apps.core.services.role_filter import get_allowed_fields
    from apps.products.services.price_resolver import sees_cost_and_margin
    lines = data.get('lines')
    if (_normalize_model_key(model_key) not in SELL_MODELS or not isinstance(lines, list)
            or not any(isinstance(line, dict) and 'cost' in line for line in lines)
            or (sees_cost_and_margin(actor)[0]
                and not (actor.is_guarded and 'lines.cost.unit' not in get_allowed_fields(actor, model_key, 'edit')))):
        return ''
    shown = sees_cost_and_margin(actor)[0]
    typed = [line for line in lines if isinstance(line, dict) and 'cost' in line
             and not (shown and _is_the_servers_cost(line))]
    data['lines'] = [{k: v for k, v in line.items() if k != 'cost'} if isinstance(line, dict) else line
                     for line in lines]
    if not typed:
        return ''
    return 'Not saved: the cost sent on the lines. Your role does not set cost, so the server does.'


def _line_not_found(line_id, model_key: str, header_id):
    return Refused(404, 'line_not_found',
                   f'Line {line_id} is not a line of {model_key} {header_id}.',
                   {'line_id': line_id, 'model_name': model_key, 'id': header_id})


def _same_number(a, b) -> bool:
    try:
        return abs(float(a or 0) - float(b or 0)) < 1e-9
    except (TypeError, ValueError):
        return False


def _remaining_overwritten(line_obj, line_data: dict, before: dict | None = None):
    """A typed remaining the normalizer did not keep (2026-11-29: it was dropped in silence).
    remaining is calculated, ordered less what was invoiced; a person completes a line with its
    complete box. Typed means remaining is what the edit changed: a save that also changes active
    or is_complete carries the screen's own preview of remaining, and the server's figure wins."""
    sent = line_data.get('quantity') if isinstance(line_data.get('quantity'), dict) else {}
    if 'remaining' not in sent or sent.get('remaining') in (None, ''):
        return None
    before = before or {}
    for key in ('active', 'is_complete'):
        if key in sent and sent.get(key) != before.get(key) and \
                not (key == 'active' and _same_number(sent.get(key), before.get(key))):
            return None
    try:
        typed = float(sent['remaining'])
    except (TypeError, ValueError):
        return None
    kept = float(((line_obj.quantity or {}).get('remaining')) or 0)
    if abs(typed - kept) < 1e-9:
        return None
    return (f"Not saved: line {getattr(line_obj, 'line_number', '') or line_obj.pk} quantity.remaining "
            f"{typed:g}. Remaining is calculated (ordered less invoiced: {kept:g}); tick c to complete the line.")


def _serial_note(line_obj, line_key: str, before_active, notes: list) -> None:
    """A serialized item's quantity is the count of its serial numbers (line_serials)."""
    from apps.transactions.services import line_serials
    note = line_serials.check(line_obj, line_key, before_active)
    if note:
        notes.append(note)


def process_lines(obj, data: dict, model_key: str, actor=None) -> list[int]:
    """Write the lines named in ``data['lines']`` for header ``obj`` (already saved).

    ``actor`` is who is saving: each line carries it (``line._actor``) to its door, which
    records it on the line's event and refuses a count nobody is responsible for (plan §16c).

    Returns the ids of the lines created. Raises ``Refused`` for a line that is not this
    header's, or that tries to change its item; the door rolls the whole save back.
    """
    norm_model = _normalize_model_key(model_key)
    lines_data = data.get('lines')
    if lines_data is None or lines_data == []:
        return []
    if norm_model not in HEADER_MODELS:
        raise Refused(400, 'lines_not_accepted', f'{model_key} records have no lines; nothing was saved.',
                      model_key)
    if not isinstance(lines_data, list):
        raise Refused(400, 'lines_not_a_list', '"lines" must be a list of lines.', model_key)

    from apps.core.services.save import _snapshot
    from apps.transactions.services.line_door import require_warehouse
    line_model_name, fk_field_name = LINE_MODEL_MAP[norm_model]
    line_key = f'{norm_model}_line'
    LineModel = get_model(line_model_name.lower())
    if not LineModel:
        raise Refused(500, 'line_model_missing', f'No line model for {model_key}.', model_key)

    # uuid is set once, on a new line, and never copied onto an existing one (a line's uuid
    # cannot change: common/models.py raises — it was an uncaught 500).
    skip_fields = ('id', 'uuid', 'model_name', 'totals', fk_field_name, f'{fk_field_name}_id',
                   'parent', 'parent_id')
    writable = _writable_fields(LineModel, skip_fields)
    held = {line.pk: line for line in
            LineModel.objects.select_for_update().filter(**{f'{fk_field_name}_id': obj.pk})}
    by_uuid = {str(line.uuid): line.pk for line in held.values() if getattr(line, 'uuid', None)}
    # The stored next number is a cache: never below the highest line already there plus 10, so a new
    # line never repeats one (109 wc_demo documents held a stale line_increment, found 2026-12-23).
    highest = max((line.line_number or 0 for line in held.values()), default=0)
    first_number = next_number = max(getattr(obj, 'line_increment', None) or 10, highest + 10)
    new_line_ids: list[int] = []
    notes: list[str] = []
    obj._line_notes = notes
    changed = 0

    for line_data in lines_data:
        if not isinstance(line_data, dict):
            raise Refused(400, 'line_not_an_object', 'Each line is an object.', model_key)
        line_id = line_data.get('id')
        keep_uuid = None
        if _is_new_line(line_id) and line_data.get('uuid'):
            # A line named by uuid (plan §17.13): this document's line with that uuid, or a new
            # line that keeps it.
            import uuid as _uuid
            try:
                keep_uuid = _uuid.UUID(str(line_data['uuid']))
            except (ValueError, AttributeError, TypeError):
                raise Refused(400, 'bad_uuid', f'"{line_data["uuid"]}" is not a uuid.', model_key)
            line_id = by_uuid.get(str(keep_uuid)) or line_id
            if not _is_new_line(line_id):
                keep_uuid = None
            elif LineModel.objects.filter(uuid=keep_uuid).exists():
                raise Refused(409, 'line_uuid_elsewhere',
                              f'Line uuid {keep_uuid} belongs to another document.', model_key)
        carrier = read_carrier(line_data)      # typed; an unknown signal raises
        refs = line_data.get('refs') if isinstance(line_data.get('refs'), dict) else {}
        if 'bom' in refs or 'bom_expand' in refs:
            # Expand writes where a line came from; a request never re-links it (Fable #10).
            raise Refused(400, 'bom_link_is_the_record',
                          "A line's BOM link is set by expand; expand again to change it.",
                          {'line_id': line_data.get('id')})
        if 'events' in line_data:
            # A line's events are what the applier did to it; a request never writes them.
            raise Refused(400, 'events_are_the_record',
                          "A line's events are written by the server as stock moves; send the change, "
                          "not the record of it.", {'line_id': line_data.get('id')})
        for key in (fk_field_name, f'{fk_field_name}_id', 'parent', 'parent_id'):
            if key in line_data and not _same(line_data[key], obj.pk):
                # The document a line belongs to is its identity: an echo of it is fine,
                # another document is a move, and a line never moves (Bill, 2026-10-07).
                raise Refused(400, 'line_parent_change',
                              f'A line of {model_key} {obj.pk} cannot move to {line_data[key]}.',
                              {'line_id': line_data.get('id'), key: line_data[key]})
        for key in getattr(LineModel, 'HEADER_PARTY_FIELDS', ()):
            if key in line_data and not _same(line_data[key], getattr(obj, key, None)):
                # A line's party ids are its header's (Bill, 2026-09-23), refused like its
                # parent rather than silently replaced (Bill, 2026-10-10): change the header.
                raise Refused(400, 'line_party_derived',
                              f"A line's {key} is its {model_key}'s ({getattr(obj, key, None)}); "
                              f"change it on the {model_key}, not the line.",
                              {'line_id': line_data.get('id'), key: line_data[key]})
        _stamp_line_comments(line_data, actor)

        if _is_new_line(line_id):
            if carrier.delete:
                continue                       # never saved; nothing to delete
            line_obj = LineModel()
            if keep_uuid:
                line_obj.uuid = keep_uuid
            line_obj._actor = actor
            was = _snapshot(line_obj)
            setattr(line_obj, f'{fk_field_name}_id', obj.pk)
            _copy_line_fields(line_obj, line_data, skip_fields, writable, merge=False,
                              model_key=model_key)
            _judge_line(line_obj, was, line_data, actor, line_key)
            _keep_hidden_commission(line_obj, {}, actor, norm_model, notes)
            if not getattr(line_obj, 'line_number', 0):
                line_obj.line_number = next_number
                next_number += 10
            _settle_new_line_item(line_obj, model_key)
            _fill_unsent_cost(line_obj, line_data, actor)
            if norm_model == 'receipt':
                require_warehouse(line_obj)
            _serial_note(line_obj, line_key, None, notes)
            line_obj.save()
            notes += getattr(line_obj, 'cost_notes', None) or []
            new_line_ids.append(line_obj.pk)
            changed += 1
            continue

        line_obj = held.get(_as_pk(line_id))
        if line_obj is None:
            raise _line_not_found(line_id, model_key, obj.pk)
        line_obj._actor = actor

        # A removed line arrives marked (Bill, 2026-09-22); the backend deletes it, and the
        # line's post_delete writes the Pending that releases what it held.
        if carrier.delete:
            line_obj.delete()
            changed += 1
            continue
        if not carrier.dirty:
            continue

        sent_version = line_data.get('version')
        if sent_version is not None and not _same(sent_version, getattr(line_obj, 'version', None)):
            raise Refused(412, 'version_conflict',
                          f'Line {line_obj.pk} was changed by another save. Reload and try again.',
                          {'line_id': line_obj.pk, 'expected': sent_version,
                           'current': getattr(line_obj, 'version', None)})
        held_identity = _item_identity(line_obj)
        before_quantity = dict(line_obj.quantity or {})
        stored_commission = getattr(line_obj, 'commission', None)
        was = _snapshot(line_obj)
        _copy_line_fields(line_obj, line_data, skip_fields, writable, merge=True,
                          model_key=model_key)
        _judge_line(line_obj, was, line_data, actor, line_key)
        _keep_hidden_commission(line_obj, stored_commission, actor, norm_model, notes)
        _derive_item_fk(line_obj, line_data)
        _refuse_identity_change(line_obj, held_identity, model_key)
        _serial_note(line_obj, line_key, before_quantity.get('active') or 0, notes)
        line_obj.save()
        notes += getattr(line_obj, 'cost_notes', None) or []
        note = _remaining_overwritten(line_obj, line_data, before_quantity)
        if note:
            notes.append(note)
        changed += 1

    if next_number != first_number and hasattr(obj, 'line_increment'):
        obj.line_increment = next_number
        obj.save(update_fields=['line_increment', 'version', 'dt_modified'])
    if changed:
        # After the commit (Fable, import plan): it called Celery apply_async inside the
        # transaction, so a rolled-back save — an import preview — still started a drain, and a
        # worker started before the commit would not see these rows (walkthrough stop 6).
        from django.db import transaction
        from apps.products.dispatch_pending import dispatch_pending_processing
        transaction.on_commit(lambda: dispatch_pending_processing(limit=200, caller='save_line_processing'))
    return new_line_ids


def _as_pk(line_id):
    try:
        return int(line_id)
    except (TypeError, ValueError):
        return line_id
