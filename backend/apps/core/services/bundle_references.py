"""The records a row points at, read one way for the bundle loader, the packer and a merge.

A bundle keeps its ids, so an id in it that is not one of its own records would name whatever record
has that number where it is loaded: a cash row could move a real customer's balance, and a contact
could be given a real customer's portal (review of the loader, 2026-12-26, 1). The loader refuses a
file that holds one; the packer leaves them out and says how many.

Every whole number in a row is an id unless this module knows it for something else: a figure
(FIGURES, _MEASURE, NUMBERS), or an entry's number in its own row's list. What kind of record an id names is
read from the name it is kept under (``customer_id``, ``refs.links.invoice``, ``company.id``), and only
where that name is of no kind (``parent_id``, ``source_id``, an entry of ``children``) from the field
beside it that says. An entry's own ``type`` never overrides the name it is kept under.

An id is an integer, and in a text column a string of digits. The database stores ``true`` as 1 and
``"5"`` as 5, so any other form of a number in an id's place is a fault (NOT_AN_ID), never skipped; so is
a number under a name this module does not know (UNLISTED), and a new one is added here.

A Setting and a Report are definitions (DEFINITIONS): their numbers are widths, limits and the like under
names anybody may choose, so there an unknown name is a figure, and only an id's name or a kind's is judged.

A merge (merge_links.py) finds what names the record it removes here too, so a pointer is made known in
this one place for all three. It rewrites only what is ``sure``: a count kept under a kind's name
("customers": 3) is a reference to a loader being careful, and must never be changed to an id.

Not seen: a number written as text under a name that says nothing of an id ("zip": "55401").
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
    'original_quote_line': 'transactions.QuoteLine', 'gl': 'accounts.GlJournal', 'reversal_of': 'accounts.GlJournal',
    'from_order': 'transactions.Order', 'from': _CONTACT, 'to': _CONTACT,       # Touch refs.parents
    'for': _CONTACT,                                                            # whom a signoff is signed for
    **dict.fromkeys(('sender_contact', 'receiver_contact', 'put_to'), _CONTACT),
}
#: Names that hold a contact's id and do not end as an id's does: an Action's refs.contact_links, the next
#: action of any record (actions.who), a quarantined document's reviewer, an old merge's two sides.
_PEOPLE = ('id_contact', 'who', 'athena_reviewer', 'merged_from', 'merged_into')
#: What an entry with an ``id`` is, by a name that is a kind's nowhere else.
_ENTRIES_OF = {**dict.fromkeys(('who', 'named', 'system_admin'), _CONTACT),
               **dict.fromkeys(('primary_org', 'partner'), _ORG)}
#: A line of the row's own document, or of the row's own kind when it is a line.
_OWN_LINE = ('line', 'parent_line', 'root_line', 'of_line')
#: ``*_id`` leaves that number something other than a record of WebClerk.
NOT_RECORDS = frozenset(('event', 'type', 'batch', 'email_message', 'gateway_transaction', 'gateway_payment_intent',
                         'linkage', 'cash_method', 'tax_exempt', 'token', 'client', 'hypothesis', 'carrier_shipment',
                         'question', 'answer'))      # a checklist's own numbering (docs/services/checklists.py)
#: The field beside an id that says what kind it names, in the order they are asked.
_SAID_BY = {'parent': ('parent_model', 'model_name'), 'source': ('source_model', 'source_model_name', 'source_type'), 'original': ('converted_from',),
            'record': ('model_name', 'record_model', 'target_model', 'parent_model'), 'line': ('line_model',)}
#: Lists of bare ids whose name does not end in _ids.
_BARE_LISTS = ('parents', 'children')
#: What an entry is kept under when that says no kind, so the entry does, by one of _ENTRY_SAYS.
#: credits: the invoice a credit memo credits, refs.credits {model, id, ida} (credit_memo.py). Its lines say
#: theirs by name (refs.credits.invoice_id, invoice_line_id) and need no entry here.
_ANY_KIND = ('parent', 'parents', 'child', 'children', 'source', 'original', 'record', 'used',      # used: a report's uses
             'credits')
_ENTRY_SAYS = ('model_name', 'model', 'type')
#: JSON columns of figures: a number in one is an amount, unless its name is an id's or a kind's.
FIGURES = frozenset(('totals', 'price', 'cost', 'quantity', 'metrics', 'finance', 'shipping', 'financial', 'commission',
                     'physical', 'tax', 'stats', 'relationship_stats', 'count', 'measure', 'costs'))
#: Groups inside them that count or cost by kind (shipping.costs.customer, touches.email).
_BY_KIND = frozenset(('costs', 'minimums', 'touches', 'counts', 'commissions', 'issued', 'received', 'expenses', 'rebates'))
#: Words that make a name a measure's, wherever it is kept ("unit_cost", "deficit_qty", "days_due"). An
#: id's ending or a kind's name is asked first, so "count_id" and "order" are never measures.
_MEASURE = re.compile(r'(^|_)(dt|date|days|hours|minutes|seconds|duration|period|year|month|qty|quantity|count|amount|value|total|'
                      r'sum|balance|cost|price|rate|margin|percent|pct|weight|width|height|length|size|version|rev|'
                      r'sequence|precision|priority|difficulty|progress|limit|offset|accessed|used)(_|$)')
#: The other numbers that are no record's id, by name.
NUMBERS = frozenset((
    # columns
    'security_level', 'health_rating', 'sort_order', 'day_cut_off_invoice', 'day_cut_off_due', 'division',
    'line_increment', 'line_number', 'burndown', 'profit_velocity', 'impact', 'plan', 'attempts', 'linkage',
    # envelopes
    'short',                                     # events.consumed.short: sold before its stock came
    'change',                                    # adjustment.change: stock to add or take off, in place of new_quantity
    'taxable', 'recorded', 'claimed', 'difference', 'consume', 'created', 'places', 'depth', 'build', 'active', 'remaining', 'on_hand', 'on_in', 'on_po', 'on_qt', 'on_so', 'on_wo', 'on_rc',
    # a checklist, its rounds and its signoff
    'round', 'corrects', 'answered', 'open', 'pass_threshold', 'image_max',
    # a report's form
    'cols', 'lines_page_1', 'lines_following', 'max_description_lines', 'checked_out_at',
))
#: Where a checklist's questions and answers carry their own ids: the set, the standard answers, what was offered.
_CHECKLIST_IDS = ('config.questions', 'config.answers', 'config.checklist.answers')
DEFINITIONS = ('core.Setting', 'core.Report')
#: Tick-boxes of a definition whose names end as an id's does: true and false, and nothing else.
_FLAGS = ('collect_tax_ids', 'track_sales_id')
#: Kinds whose own value is a text: refs.links.customer.phone is a number to call.
_TEXTS = ('phone', 'email', 'address', 'domain')
#: Numbers printed on goods, as text: a package's serials are not Serial ids.
_PRINTED = ('contents.items.serials',)
NOT_AN_ID, UNLISTED = 'is not an id', 'is a number under a name bundle_references does not know'


@dataclass
class Reference:
    path: str
    label: Optional[str]            # the model it names; None: the row does not say
    value: Any
    by_uuid: bool
    put: Callable[[Any], None]      # another id in its place
    leave_out: Callable[[], None]
    fault: str = ''                 # NOT_AN_ID or UNLISTED: no reference at all
    sure: bool = True               # its name says it is an id, or it is in a list of a kind's records
    among: Optional[list] = None    # the list it stands in: of bare ids, or of the entries it is the id of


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


def _said(value) -> Optional[str]:
    """The kind a field beside an id says: a model's name, where the org model Other is 'other'."""
    return _ORG if value == 'other' else kind(value)


def _number(value) -> Optional[int]:
    """The id a value is stored as, whatever its form, or None where it is empty or no number ('OB', '{{id}}')."""
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value) or None
    except (TypeError, ValueError):
        pass
    except OverflowError:                       # Infinity: no record's id, and not nothing
        return -1
    try:
        return -1 if isinstance(value, str) and float(value) else None      # '5.0', '1e3', 'nan'
    except ValueError:
        return None


def _fault(value, text: bool = False) -> str:
    """'' for an integer, or in a text column digits; NOT_AN_ID for any other form of a number."""
    if type(value) is int or (text and isinstance(value, str) and value.isascii() and value.isdigit()):
        return ''
    return NOT_AN_ID


def _own_line(label: str) -> str:
    if label == 'transactions.Package':          # its goods are its order's lines
        return 'transactions.OrderLine'
    return label if label.endswith('Line') else f'{label}Line'


def _named(name: str, beside: dict, label: str) -> tuple[bool, Optional[str]]:
    """(whether the leaf is an id of a record, the model it names) for the name without its _id."""
    if name in NOT_RECORDS:
        return False, None
    for key in _SAID_BY.get(name, ()):
        if beside.get(key):
            return True, _said(beside[key])
    if name in _OWN_LINE:
        return True, _own_line(label)
    if name in _SAID_BY:
        return True, None
    return True, _CONTACT if name.endswith('_by') else kind(name)      # count.counted_by_id


def _entry_kind(container: str, entry: dict, path: str) -> tuple[bool, Optional[str]]:
    """The same for a JSON entry's own ``id``, by the name it is kept under."""
    if '.' not in path and container in ('actions', 'events'):
        return False, None                      # the row's own list, numbered by itself
    if container in ('questions', 'answers') and (path.startswith('config.qa_templates.') or path in _CHECKLIST_IDS):
        return False, None                      # a template's own numbering
    if path == 'config.signoff.entries':
        return True, 'docs.QuestionAnswer'
    if container == 'lines' and not path.endswith('children_active.lines'):
        return False, None                      # lines kept in a document's JSON number themselves
    if path.endswith('actions.items'):
        return True, 'core.Action'
    if container == 'company':
        return True, _ORG
    if container in _ENTRIES_OF:
        return True, _ENTRIES_OF[container]
    if container in _ANY_KIND:
        return True, next((_said(entry[key]) for key in _ENTRY_SAYS if _said(entry.get(key))), None)
    return True, _CONTACT if container.endswith('_by') else _one_of(container)


def _one_of(name: str) -> Optional[str]:
    """The kind of a name, singular or plural."""
    return kind(name) or kind(name.removesuffix('s')) or kind(name.removesuffix('es'))


def _json_leaf(key: str, holder: dict, container: str, path: str, label: str, listed: bool) -> tuple[bool, Optional[str], bool]:
    """(whether a number here is an id, the model it names, whether the name itself says it is an id)."""
    name = _snake(key)
    if name in ('id', 'pk', 'id_num'):          # item.id_num: a line's item, beside its item_id
        is_one, named = _entry_kind(container, holder, path)
        return is_one, named, True
    if name == 'by' or name.endswith('_by'):
        return True, _CONTACT, True
    if name in _PEOPLE:
        return True, _CONTACT, True
    if path.split('.')[0] == 'relations':           # an organization's, whatever the list is called
        return True, _ORG, True
    if name.endswith('_id'):
        return (*_named(name[:-3], holder, label), True)
    if name.endswith('_ids'):
        return name[:-4] not in NOT_RECORDS, kind(name[:-4]), True
    if container == 'links':                    # refs.links.<kind>: an entry may be the bare id
        return True, _one_of(name), True
    if label in DEFINITIONS and name == 'order':
        return False, None, False               # the place of a tier or a section, not a document
    column = path.split('.')[0]
    if name in _BARE_LISTS and listed:
        return True, None, True
    named = _one_of(name) if listed else kind(name)
    if named and not (column in FIGURES and container in _BY_KIND):
        return True, named, column == 'refs' and name.removesuffix('s') not in _TEXTS
    if column in FIGURES or name in NUMBERS or _MEASURE.search(name):
        return False, None, False
    return True, None, False


def _in_json(node, label: str, path: str, container: str, entry_of: Optional[list] = None) -> Iterator[Reference]:
    if isinstance(node, list):
        for entry in node:
            yield from _in_json(entry, label, path, container, node)
        return
    if not isinstance(node, dict):
        return
    for key, value in list(node.items()):
        here, listed = f'{path}.{key}', isinstance(value, list)
        is_one, named, says_so = _json_leaf(str(key), node, container, path, label, listed)
        for one in ([v for v in value if not isinstance(v, (dict, list))] if listed else
                    [value] if is_one and not isinstance(value, dict) else ()):
            if is_one and not (key in _FLAGS and isinstance(one, bool)) and (ref := _judged(one, named, says_so, here, label)):
                _reach(ref, node, key, value, entry_of if key in ('id', 'pk') else None)
                ref.sure = says_so or (listed and bool(named) and label not in DEFINITIONS)
                yield ref
        yield from _in_json(value, label, here, str(key))


def _judged(value, named: Optional[str], says_so: bool, path: str, label: str) -> Optional[Reference]:
    """The reference a scalar is, or None where it is no number, or a figure by its form."""
    if value is None or _number(value) is None or path in _PRINTED:
        return None
    if says_so:
        fault = _fault(value)
    elif isinstance(value, bool):               # a flag, unless it stands where a record is named
        if not named or label in DEFINITIONS:
            return None
        fault = NOT_AN_ID
    elif isinstance(value, str):                # a text; digits alone, under a kind's name, are an id
        if not named or path.split('.')[-1].removesuffix('s') in _TEXTS or not value.strip().isdigit():
            return None
        fault = NOT_AN_ID
    elif named:
        fault = _fault(value)
    elif float(value).is_integer() and label not in DEFINITIONS:
        fault = UNLISTED
    else:
        return None
    return Reference(path, named, value, False, lambda new: None, lambda: None, fault)


def _reach(ref: Reference, holder: dict, key: str, value, entry_of: Optional[list]) -> None:
    """How the reference is changed, and left out: its key, its place in a list, or its whole entry."""
    def put(new):
        if isinstance(value, list):
            value[:] = [new if v is ref.value or (type(v) is type(ref.value) and v == ref.value) else v for v in value]
        else:
            holder[key] = new

    def leave_out():
        if isinstance(value, list):
            value[:] = [v for v in value if type(v) is not type(ref.value) or v != ref.value]
        elif entry_of is not None:              # the entry is about the record that is not there
            entry_of[:] = [e for e in entry_of if e is not holder]
        else:
            holder.pop(key, None)
    ref.put, ref.leave_out = put, leave_out
    ref.among = value if isinstance(value, list) else entry_of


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
        text = isinstance(f, (models.CharField, models.TextField))
        if f.is_relation:
            by_uuid = f.target_field.attname == 'uuid'
            if by_uuid or _number(value) is not None or not isinstance(value, int):
                out.append(Reference(name, f.related_model._meta.concrete_model._meta.label, value, by_uuid, put, clear,
                                     '' if by_uuid else _fault(value)))
        elif isinstance(f, models.JSONField):
            out += _in_json(value, label, name, name)
        elif isinstance(f, models.IntegerField) or (text and name.endswith('_id')):
            if name.endswith('_id'):
                is_one, named = _named(name[:-3], row, label)
            else:
                is_one, named = _is_column_of_ids(name)
            if is_one and (_number(value) is not None or not (text or value == 0)):
                out.append(Reference(name, named, value, False, put, clear,
                                     _fault(value, text) or ('' if named or name.endswith('_id') else UNLISTED)))
    return out


def _is_column_of_ids(name: str) -> tuple[bool, Optional[str]]:
    if name.endswith('_by'):
        return True, _CONTACT
    if kind(name):
        return True, kind(name)
    return not (name in NUMBERS or _MEASURE.search(name)), None


def outside(data: dict, held: bool = True) -> list[tuple[str, dict, Reference]]:
    """(label, row, reference) of each reference to a record the bundle does not hold, and of each
    number that is no reference at all (``fault``). ``held`` False: the rows are stored under other ids,
    so no numeric id in them names one of them."""
    ids = {label: {row.get('id') for row in rows if type(row.get('id')) is int} if held else set() for label, rows in data.items()}
    uuids = {label: {str(row.get('uuid')) for row in rows} for label, rows in data.items()}
    return [(label, row, ref) for label, rows in data.items() for row in rows for ref in references(label, row)
            if ref.fault or (str(ref.value) not in uuids.get(ref.label, ()) if ref.by_uuid
                             else _number(ref.value) not in ids.get(ref.label, ()))]
