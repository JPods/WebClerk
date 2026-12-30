"""<any>~clone: a fresh copy of a record and its lines, made as the person acting would make it
(the lead, 2026-11-29: "the partial copy. It is the person's own edit through the door").

    POST /wcapi/<model>/<id>/clone/  {include_children?: true}

The copy is `new` on the model, then one save_record with the source's values and, for a
document, its lines in the save's `lines` payload. The door decides what the person's role may
write; anything it does not take is named in "Not saved". All in one transaction: a refused save
leaves no empty record behind, and a copy that would lack a required value is refused with what
is missing rather than saved half-made.

What a copy does not take from its source: id, uuid, ida, dates, version, journal mark, parent
link, totals (the save computes them), commission accrual and amounts (an invoice's copy takes each line's reps and
rates, and its save works the amounts out), applied cash, the tag of the bundle it
was loaded from (refs.demo_source), and the system's own metadata. A document's status is where its lifecycle starts ('planned', validate_status); any other
model's is its first listed status. refs.cloned_from {model, id, ida} is
written by the door. A sell document's lines are priced again by the customer (reprice.reprice_line);
a line a person fixed keeps its price. A copied invoice line of hours with time entries behind it starts at 0:
those hours are the source's to bill, once (time_billing.refuse_hours_twice).
"""
from __future__ import annotations

import copy
from decimal import Decimal
from typing import Any, Dict, List

from common.schemas.envelopes import without_bundle_tag

#: Documents and their line model's foreign key to the header.
CHILDREN_MAP = {
    'order': ('OrderLine', 'order'),
    'invoice': ('InvoiceLine', 'invoice'),
    'quote': ('QuoteLine', 'quote'),
    'purchase': ('PurchaseLine', 'purchase'),
    'workorder': ('WorkOrderLine', 'workorder'),
}
#: The models a clone is made of (each registers <model>~clone).
CLONEABLE = tuple(CHILDREN_MAP) + ('action',)
#: Never copied: identity, time, the journal, the parent, and what the save computes.
SKIP_FIELDS = {
    'id', 'uuid', 'ida', 'dt_created', 'dt_modified', 'version', 'dt_journaled', 'dt_approved',
    'parent_id', 'parent_model', 'totals', 'total', 'balance', 'metadata', 'times_used', 'dt_last_used',
    'status', 'search_vector', 'line_increment',
}
#: Counted or computed by the server, so a copy starts without it: what stock holds, what it cost,
#: what it sold (lead, 2026-12-18). A whole field, or one leaf of it.
COUNTED = {
    'item': ('quantity', 'cost.avg', 'cost.last', 'cost.landed', 'cost.history', 'price.history', 'stats',
             'row_version', 'margin_velocity', 'margin_pct', 'annual_turns', 'velocity_category'),
    # The shipment is the source's, and its packages are records of their own that name it.
    'invoice': ('shipping.status', 'shipping.dt_shipped',
                'shipping.dt_delivered', 'shipping.weight', 'shipping.costs'),
}
#: What a line copy carries: what a person enters on a line. The rest (physical, dimensions,
#: totals) the line derives from its item and its document, as a new line does.
LINE_COPY = ('item', 'item_fk_id', 'quantity', 'price', 'cost', 'tax', 'line_type', 'price_level',
             'line_number', 'refs', 'assigned_to_id')


def first_status(model_key: str):
    """The model's first listed status, in the definition's order; None if it lists none."""
    from apps.core.models import Setting
    s = Setting.objects.filter(purpose='wc:model', parent_model=model_key).first()
    options = (((s.config or {}).get('selectlists') or {}).get('status') or []) if s else []
    for o in options:
        value = o.get('value') if isinstance(o, dict) else o
        if value and value != 'delete':
            return value
    return None


def _values(record, skip) -> Dict[str, Any]:
    """The record's filled fields but `skip` and what is COUNTED, as a person would send them."""
    out = {}
    from apps.core.services import cost_log
    # A copy starts with no cost log: the entries are about the source's figures, and no
    # payload writes the log (cost_log.hold would refuse the copy, to an admin as well).
    counted = (*COUNTED.get(record._meta.model_name, ()), *cost_log.leaf_of(record._meta.model_name))
    for field in record._meta.concrete_fields:
        name = field.attname if getattr(field, 'many_to_one', False) else field.name
        if field.name in skip or name in skip or name in counted or field.primary_key:
            continue
        value = getattr(record, name, None)
        if isinstance(value, dict):
            value = {k: v for k, v in value.items() if f'{name}.{k}' not in counted}
        if value in (None, '', [], {}):
            continue
        out[name] = str(value) if isinstance(value, Decimal) else copy.deepcopy(value)
    return out


def _fresh_commission(values: dict) -> None:
    comm = values.get('commission')
    if isinstance(comm, dict):
        values['commission'] = {**comm, 'accrued': False, 'dt_accrued': 0}


def _line_payload(line, fk: str) -> Dict[str, Any]:
    values = {k: copy.deepcopy(getattr(line, k)) for k in LINE_COPY
              if getattr(line, k, None) not in (None, '', [], {})}
    _fresh_commission(values)
    refs = without_bundle_tag(values.get('refs'))
    refs.pop('links', None)                           # derived by the line's own save (item, contact)
    source = refs.pop('source', None)
    if source:
        refs['cloned_from'] = source                   # a clone is standalone; its origin is history
    values.pop('refs', None)
    if refs:
        values['refs'] = refs
    quantity = dict(values.get('quantity') or {})
    if quantity:
        active = quantity.get('active', quantity.get('staged', 0))
        values['quantity'] = {k: v for k, v in quantity.items() if k not in ('remaining', 'is_complete')}
        values['quantity'].update(active=active, staged=active)
    return values


def _name_the_lines_copied(actor, source, copy_of) -> None:
    """Each line of an invoice's copy names the invoice line it is the copy of: refs.cloned_from.invoice_line_id.
    Made negative, the copy is that invoice's credit memo, and its goods come back at the cost that line took them
    out at (Bill, 2026-12-30, Q884; line_door.credited_lines). The server's own note, as the header's
    refs.cloned_from is, so it passes the role's field list."""
    from apps.core.services.door import Refused
    from apps.core.services.save import save_record
    theirs, ours = list(source.lines.order_by('line_number', 'pk')), list(copy_of.lines.order_by('line_number', 'pk'))
    if len(theirs) != len(ours):
        raise Refused(500, 'lines_changed', f'Nothing was made: the copy has {len(ours)} lines and invoice '
                      f'{source.ida or source.pk} has {len(theirs)}, so its lines cannot be named one for one.')
    lines = []
    for line, made in zip(theirs, ours):
        refs = dict(made.refs) if isinstance(made.refs, dict) else {}
        origin = refs.get('cloned_from') if isinstance(refs.get('cloned_from'), dict) else {}
        lines.append({'id': made.pk, 'refs': {**refs, 'cloned_from': {**origin, 'invoice_line_id': line.pk}}})
    if lines:
        save_record(actor, {'id': copy_of.pk}, model_key='invoice', server_set={'lines': lines})


def _leave_hours(sources: list, lines: list) -> Dict[int, tuple]:
    """Set each line of recorded hours to 0 in the copy: {its item: (name, the time entries)}."""
    from apps.transactions.models.base_line_model import line_item_id
    from apps.transactions.services.time_billing import copied_hours
    left = {}
    for source, line in zip(sources, lines):
        entries = copied_hours(source)
        if entries:
            line['quantity'] = {**(line.get('quantity') or {}), 'active': 0, 'staged': 0}
            name, others = left.get(line_item_id(source), ((source.item or {}).get('description')
                                                           or f'Line {source.line_number}', []))
            left[line_item_id(source)] = (name, [*others, *entries])
    return left


def _hold_hours(copy_of, hours: Dict[int, tuple]) -> list:
    """Each entry knows the copy did not get it, so it is not typed there. What to say, by line."""
    from apps.transactions.models.base_line_model import line_item_id
    from apps.transactions.services.time_billing import remember
    said = []
    for line in copy_of.lines.order_by('-line_number', '-pk'):
        if line_item_id(line) not in hours:
            continue
        name, entries = hours.pop(line_item_id(line))
        remember(entries, line)
        said.append(f'{name}: copied at 0 hours, because the hours on the source are recorded time, which is billed '
                    'once. Bill new hours by To Invoice on their order, or by Add Time on this invoice.')
    return said


def _writable(value, path: str, allowed: set, dropped: list):
    """The part of `value` at `path` the role may write: a leaf is kept when it or a field above it
    is in `allowed`; what is left out is added to `dropped` (dotted paths)."""
    if path in allowed:
        return value
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            kept = _writable(v, f'{path}.{k}', allowed, dropped)
            if kept is not None:
                out[k] = kept
        return out or None
    dropped.append(path)
    return None


def _offer(actor, model_key: str, values: dict, lines: list) -> tuple:
    """(values, lines, not_saved): only what the person's role may write is offered to the door,
    which would refuse a whole document save over one line leaf. The rest is named, not copied."""
    from apps.core.services.role_filter import get_allowed_fields
    allowed = set(get_allowed_fields(actor, model_key, mode='edit')) if actor.is_guarded else None
    if allowed is None:
        return values, lines, []
    dropped: list = []
    kept = {}
    for k, v in values.items():
        part = _writable(v, k, allowed, dropped)
        if part is not None:
            kept[k] = part
    kept_lines = []
    for line in lines:
        one = {}
        for k, v in line.items():
            if k.startswith('_'):
                one[k] = v
                continue
            part = _writable(v, f'lines.{k}', allowed, dropped)
            if part is not None:
                one[k] = part
        kept_lines.append(one)
    return kept, kept_lines, sorted(set(dropped))


def _required(model_cls, behaviour) -> set:
    names = set(getattr(behaviour, 'NEW_REQUIRES', ()) or ())
    for f in model_cls._meta.concrete_fields:
        if not f.blank and not f.null and not f.has_default() and not f.primary_key and f.name not in SKIP_FIELDS:
            names.add(f.attname if getattr(f, 'many_to_one', False) else f.name)
    return names


def clone(actor, model_key: str, source, include_children: bool = True) -> Dict[str, Any]:
    """Make the copy through the door as `actor`; one transaction (see the module doc)."""
    from django.db import transaction
    from apps.core.services.behaviours import behaviour_for
    from apps.core.services.door import Refused
    from apps.core.services.new import new_record
    from apps.core.services.save import save_record
    model_cls = type(source)
    behaviour = behaviour_for(model_key)
    values = _values(source, SKIP_FIELDS)
    _fresh_commission(values)
    # A document starts where its lifecycle starts (validate_status.TRANSITIONS: 'planned'); a list's
    # first entry ('draft' in the bundles) is a status no transition leads out of (2026-11-30).
    status = getattr(model_cls, 'STATUS_PLANNED', None) or first_status(model_key)
    if not status:
        default = model_cls._meta.get_field('status').get_default() if hasattr(source, 'status') else None
        status = default or None
    if status:
        values['status'] = status
    lines: List[Dict[str, Any]] = []
    hours: Dict[int, tuple] = {}
    if include_children and model_key in CHILDREN_MAP:
        from django.apps import apps as dj_apps
        line_name, fk = CHILDREN_MAP[model_key]
        line_cls = dj_apps.get_model('transactions', line_name)
        sources = list(line_cls.objects.filter(**{f'{fk}_id': source.pk}).order_by('line_number', 'pk'))
        lines = [{**_line_payload(line, fk), '_dirty': True} for line in sources]
        if model_key == 'invoice':
            hours = _leave_hours(sources, lines)
    cloned_from = {'model': model_key, 'id': source.pk, 'ida': getattr(source, 'ida', '') or ''}
    refs = without_bundle_tag(values.pop('refs', None))
    refs['cloned_from'] = cloned_from
    requires = tuple(getattr(behaviour, 'NEW_REQUIRES', ()) or ())
    # The lines' cost is the server's copy of the source's, not a figure the caller typed: it
    # stands whoever clones, so it is not offered against the role's edit list. A portal login's
    # lines are priced by the door, as their own are.
    from apps.core.services import access
    servers_cost = not access.is_portal(actor)
    costs = [line.pop('cost', None) for line in lines] if servers_cost else []
    values, lines, offered_out = _offer(actor, model_key, values, lines)
    for line, cost in zip(lines, costs):
        if cost is not None:
            line['cost'] = cost
    ours = {'refs': refs}
    if isinstance(values.get('comments'), dict):
        # Who wrote each and when stay as they were; that the source was emailed is not so of the copy.
        from apps.core.services.comment_stamp import EMAIL
        ours['comments'] = {channel: [e for e in said if not (isinstance(e, dict) and e.get('source') == EMAIL)]
                            if isinstance(said, list) else said for channel, said in values.pop('comments').items()}
    with transaction.atomic():
        made = new_record(actor, model_key, {k: values[k] for k in requires if k in values})
        record_id = getattr(made, 'obj_id', None)
        obj = model_cls.objects.get(pk=record_id)
        payload = {k: v for k, v in values.items() if k not in requires}
        if lines:
            payload['lines'] = lines
        result = save_record(actor, payload, model_key=model_key, record_id=record_id,
                             expected_version=obj.version, server_set=ours,
                             lines_cost_is_servers=servers_cost)
        obj.refresh_from_db()
        not_saved = set(getattr(result.obj, '_not_saved', None) or []) | set(offered_out)
        source_had = _values(source, SKIP_FIELDS)
        missing = sorted(n for n in _required(model_cls, behaviour) - {'status'}
                         if n in source_had and getattr(obj, n, None) in (None, ''))
        if missing:
            raise Refused(403, 'clone_incomplete',
                          f'The copy would lack {", ".join(missing)}, which your role may not write; nothing was made.',
                          {'missing': missing})
        # What the save itself repriced comes back as one structured message (reprice_lines):
        # those entries are the answer's ``repriced``, and its messages are sentences.
        said = list(getattr(result, 'messages', None) or [])
        if hours:
            said += _hold_hours(obj, hours)
        if lines and model_key == 'invoice':
            # Its lines' reps and rates as they stand on the source: the copy made negative is its credit memo (Q876).
            from apps.transactions.services.pricing.commission_compute import copy_line_commission
            copy_line_commission(actor, source, obj)
            _name_the_lines_copied(actor, source, obj)
        repriced = [entry for m in said if isinstance(m, dict) for entry in m.get('repriced') or []]
        # Only a sell document's lines are priced again for the copy's customer (reprice.PRICED).
        from apps.transactions.services.reprice import PRICED, reprice_line
        if lines and model_key in PRICED:
            for line in obj.lines.all().order_by('line_number', 'pk'):
                outcome, entry = reprice_line(line, obj)
                if outcome == 'repriced':
                    repriced.append(entry)
            if repriced:
                from apps.transactions.services.pricing.totals_compute import recalculate_totals
                recalculate_totals(obj.pk, model_key)
    obj.refresh_from_db()
    return {'clone_id': obj.pk, 'clone_ida': getattr(obj, 'ida', '') or '', 'model_name': model_key,
            'source_id': source.pk, 'source_ida': cloned_from['ida'],
            'lines_cloned': obj.lines.count() if lines else 0, 'repriced': repriced,
            'not_saved': sorted(not_saved), 'messages': [m for m in said if isinstance(m, str)]}


def clone_command(ctx) -> Dict[str, Any]:
    """A fresh copy of the record (and its lines), made through the door as the person acting.

    {include_children?: true}. What the role may not write is named in "Not saved"; a copy that
    would lack a required value is refused, and nothing is made.
    """
    data = ctx.data or {}
    return clone(ctx.actor, ctx.model_key, ctx.obj, include_children=data.get('include_children', True) is not False)


def register() -> None:
    from apps.core.services.verbs import register_command
    from apps.core.services.verbs import NEW_DOCUMENT_POSTS, Holds
    from apps.transactions.services.reprice import PRICED, repriced_shows
    for model_key in CLONEABLE:
        # A repriced entry is of the copy, which the caller just made: its lines as the document's
        # own leaves, so a role that reads the document's lines reads them here.
        priced = model_key in PRICED
        register_command(model_key, 'clone', clone_command,
                         says=('clone_id', 'clone_ida', 'model_name', 'source_id', 'source_ida',
                               'lines_cloned', 'not_saved', 'messages'),
                         holds={'repriced': Holds(model_key, says=('resolved_by',),
                                                  shows=repriced_shows('lines.') if priced else {})},
                         # the copy's number, its items' quantities, the Actions its save opens, and on
                         # the source's recorded hours that the copy did not get them (_hold_hours)
                         # An invoice's copy sells its lines again until a person changes them: the stock
                         # layers it draws on, when the item has any, and their movements (as order~to_invoice).
                         posts=(*NEW_DOCUMENT_POSTS, 'action',
                                *(('time_entry', 'inventory_layer', 'products.inventorymovement') if model_key == 'invoice' else ())))
