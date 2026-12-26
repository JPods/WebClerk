"""The records a bundle's rows point at, read one way for the loader and the packer.

A bundle keeps its ids, so an id in it that is not one of its own records would name whatever record
has that number where it is loaded: a cash row could move a real customer's balance, and a contact
could be given a real customer's portal (review of the loader, 2026-12-26, 1). The loader refuses a
file that holds one; the packer leaves them out and says how many.

An id is a foreign key, a plain ``*_id`` column, or a leaf of a JSON envelope: ``*_id``, ``*_ids``,
``*_by``, an entry of ``refs.links.<kind>`` (the bare id, or its ``id``), or the ``id`` under ``company``, ``assigned_to`` and the
like. What kind of record it names is read from the name, or from the field beside it that says
(``parent_id`` with ``parent_model``). A name this module does not know is not guessed: the loader
refuses it, so a new one is added here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable, Iterator, Optional

_CONTACT, _ORG, _ITEM, _DOCUMENT, _TAX = (
    'core.Contact', 'orgs.OrgBase', 'products.Item', 'docs.Document', 'accounts.TaxJurisdiction')

#: Names of a kind of record that are not its model's own name.
_ALIASES = {
    **dict.fromkeys(('user', 'owner', 'person', 'attendee', 'assigned_to', 'by'), _CONTACT),
    **dict.fromkeys(('org', 'orgbase', 'customer', 'vendor', 'manufacturer', 'rep', 'employee', 'other_org'), _ORG),
    **dict.fromkeys(('item_fk', 'variant_item', 'parent_item', 'child_item', 'adjustment'), _ITEM),
    **dict.fromkeys(('doc', 'template', 'conditions', 'specification'), _DOCUMENT),
    **dict.fromkeys(('sales_tax', 'cost_tax', 'tax_code', 'tax_lookup', 'tax_service'), _TAX),
    'layer': 'products.InventoryLayer', 'bom': 'products.BillOfMaterial', 'allocation': 'transactions.Order',
    'source_cash': 'transactions.Cash', 'source_pending': 'core.Pending', 'outbound_touch': 'communications.Touch',
    'original_quote_line': 'transactions.QuoteLine', 'gl': 'accounts.GlJournal',
}
#: A line of the row's own document, or of the row's own kind when it is a line.
_OWN_LINE = ('line', 'parent_line', 'root_line', 'of_line')
#: ``*_id`` leaves that number something other than a record of WebClerk.
NOT_RECORDS = frozenset(('event', 'type', 'batch', 'email_message', 'gateway_transaction', 'gateway_payment_intent',
                         'linkage', 'cash_method', 'tax_exempt', 'token', 'client', 'hypothesis'))
#: The field beside an id that says what kind it names, in the order they are asked.
_SAID_BY = {'parent': ('parent_model',), 'source': ('source_model', 'source_type'), 'original': ('converted_from',),
            'record': ('model_name', 'record_model', 'target_model', 'parent_model'), 'line': ('line_model',)}
#: Lists of bare ids whose name does not end in _ids.
_BARE_LISTS = ('parents', 'children')


@dataclass
class Reference:
    path: str
    label: Optional[str]            # the model it names; None: the row does not say
    value: Any
    by_uuid: bool
    put: Callable[[Any], None]      # another id in its place
    leave_out: Callable[[], None]


def _snake(name: str) -> str:
    return re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '_', name).lower()


@lru_cache(maxsize=1)
def _models() -> dict:
    from django.apps import apps
    out = {}
    for Model in apps.get_models():
        if Model.__module__.startswith('apps.') and not Model._meta.proxy:
            for name in (Model._meta.model_name, _snake(Model.__name__)):
                out.setdefault(name, Model._meta.label)
    return out


def kind(name) -> Optional[str]:
    """The model label a name stands for ('invoice_line', 'invoiceline', 'customer'), or None."""
    name = _snake(str(name or '').strip())
    for ending in ('_reversal', '_commission'):
        name = name.removesuffix(ending)
    return _ALIASES.get(name) or _models().get(name) or (_ORG if name.endswith('_orgbase') else None)


def _number(value) -> Optional[int]:
    """The id a value is, or None where it is empty or no number ('OB', '{{id}}', a map)."""
    if value is None or isinstance(value, (bool, dict, list)):
        return None
    try:
        return int(value) or None
    except ValueError:
        return None
    except OverflowError:                       # Infinity: no record's id, and not nothing
        return -1


def _own_line(label: str) -> str:
    return label if label.endswith('Line') else f'{label}Line'


def _named(name: str, beside: dict, label: str) -> tuple[bool, Optional[str]]:
    """(whether the leaf is an id of a record, the model it names) for the name without its _id."""
    if name in NOT_RECORDS:
        return False, None
    for key in _SAID_BY.get(name, ()):
        if beside.get(key):
            return True, kind(beside[key])
    if name in _OWN_LINE:
        return True, _own_line(label)
    if name in _SAID_BY:
        return True, None
    return True, kind(name)


def _entry_kind(container: str, entry: dict, path: str) -> tuple[bool, Optional[str]]:
    """The same for a JSON entry's own ``id``, by the name it is kept under."""
    links = re.search(r'(^|\.)links\.[^.]+$', path)
    if links:
        return True, kind(container)
    for key in ('model_name', 'model', 'type'):
        if isinstance(entry.get(key), str) and kind(entry[key]):
            return True, kind(entry[key])
    if container == 'company':
        return True, _ORG
    if path.endswith('actions.items'):
        return True, 'core.Action'
    if container.endswith('_by'):
        return True, _CONTACT
    if '.' not in path and container in ('actions', 'events'):
        return False, None                      # the row's own list, numbered by itself
    if container == 'lines':
        return False, None                      # lines kept in a document's JSON number themselves
    known = kind(container) or (kind(container.removesuffix('s')) if container.endswith('s') else None)
    return known is not None, known


def _leaf(holder: dict, key: str, path: str, label, value, entry_of: Optional[list] = None) -> Reference:
    def leave_out():
        if entry_of is not None:                # the entry is about the record that is not there
            entry_of[:] = [e for e in entry_of if e is not holder]
        else:
            holder.pop(key, None)
    return Reference(path, label, value, False, lambda new: holder.__setitem__(key, new), leave_out)


def _in_list(values: list, value, path: str, label) -> Reference:
    def put(new):
        values[:] = [new if v == value else v for v in values]

    def leave_out():
        values[:] = [v for v in values if v != value]
    return Reference(path, label, value, False, put, leave_out)


def _in_json(node, label: str, path: str, container: str, entry_of: Optional[list] = None) -> Iterator[Reference]:
    if isinstance(node, list):
        for entry in node:
            yield from _in_json(entry, label, path, container, node)
        return
    if not isinstance(node, dict):
        return
    for key, value in node.items():
        here = f'{path}.{key}'
        if key == 'id':
            if _number(value) is not None:
                is_one, named = _entry_kind(container, node, path)
                if is_one:
                    yield _leaf(node, key, here, named, value, entry_of)
        elif key.endswith('_id') or ((key == 'by' or key.endswith('_by')) and not isinstance(value, (dict, list, str))):
            if _number(value) is not None:
                is_one, named = _named(key[:-3], node, label) if key.endswith('_id') else (True, _CONTACT)
                if is_one:
                    yield _leaf(node, key, here, named, value)
        elif key.endswith('_ids') or key in _BARE_LISTS:
            of_orgs = path == 'relations'
            maps = value if isinstance(value, dict) else {key.removesuffix('_ids'): value}
            for name, ids in maps.items():
                for one in dict.fromkeys(v for v in ids if _number(v) is not None) if isinstance(ids, list) else ():
                    yield _in_list(ids, one, here, _ORG if of_orgs else kind(name))
        elif container == 'links':              # refs.links.<kind>: an entry may be the bare id
            if _number(value) is not None:
                yield _leaf(node, key, here, kind(key), value)
            for one in dict.fromkeys(v for v in value if _number(v) is not None) if isinstance(value, list) else ():
                yield _in_list(value, one, here, kind(key))
        if isinstance(value, (dict, list)):
            yield from _in_json(value, label, here, key)


def references(label: str, row: dict) -> list[Reference]:
    """Every record a row of ``label`` names, wherever it names it."""
    from django.apps import apps
    from django.db import models
    out = []
    for f in apps.get_model(label)._meta.concrete_fields:
        name, value = f.attname, row.get(f.attname)
        if f.primary_key or name not in row or value in (None, ''):
            continue
        empty = None if f.null else '' if isinstance(f, (models.CharField, models.TextField)) else 0
        put = (lambda new, n=name: row.__setitem__(n, new))
        clear = (lambda n=name, e=empty: row.__setitem__(n, e))
        if f.is_relation:
            by_uuid = f.target_field.attname == 'uuid'
            if by_uuid or _number(value) is not None:
                out.append(Reference(name, f.related_model._meta.concrete_model._meta.label, value, by_uuid, put, clear))
        elif isinstance(f, models.JSONField):
            out += _in_json(value, label, name, name)
        elif name.endswith(('_id', '_by')) and _number(value) is not None:
            is_one, named = _named(name[:-3], row, label) if name.endswith('_id') else (True, _CONTACT)
            if is_one:
                out.append(Reference(name, named, value, False, put, clear))
    return out


def outside(data: dict) -> list[tuple[str, dict, Reference]]:
    """(label, row, reference) of each reference to a record the bundle does not hold."""
    ids = {label: {row.get('id') for row in rows} for label, rows in data.items()}
    uuids = {label: {str(row.get('uuid')) for row in rows} for label, rows in data.items()}
    return [(label, row, ref) for label, rows in data.items() for row in rows for ref in references(label, row)
            if (str(ref.value) not in uuids.get(ref.label, ()) if ref.by_uuid
                else _number(ref.value) not in ids.get(ref.label, ()))]
