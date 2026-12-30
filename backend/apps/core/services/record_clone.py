"""<any>~clone: a fresh copy of a record and its lines, made as the person acting would make it
(the lead, 2026-11-29: "the partial copy. It is the person's own edit through the door").

    POST /wcapi/<model>/<id>/clone/  {include_children?: true, include_comments?: false}

Bill, 2026-12-30, Q885: "when a transaction is cloned users should be asked if comments are to be
cloned. Costs and lines are set as if being entered." And Q891: "update the cost and price and keep
the discount. Users can remove it if desired."

The copy is `new` on the model, then one save_record with the source's values and, for a
document, its lines in the save's `lines` payload. The door decides what the person's role may
write; anything it does not take is named in "Not saved". All in one transaction: a refused save
leaves no empty record behind, and a copy that would lack a required value is refused with what
is missing rather than saved half-made.

The header of a quote, order, invoice or purchase (Bill, 2026-12-30: "Clones copy line items with
discounts, but in other respects is the sames as manually entering the lines in a new transaction
record. Price_point is set by the customer's."): the copy takes from its source who it is for (the
customer, the vendor) and the document's own discount, and nothing else. The rest is what the save
of a new document gives when its customer or vendor is chosen (party_fill.take_party, the one fill
entry uses): terms, price level, source, addresses, emails, phones, attention, tax, the customer's
own defaults, its primary contact; and what a new record starts with (dates, purpose, shipping).
So the copy's price level is the customer's today, whatever the source carried, and its lines are
priced at it. A work order and an Action name no customer or vendor to fill from, and are copied
whole as before.

Comments: the caller says (``include_comments``; the screen asks the person). True: the copy
carries the source's comments, every channel, with who wrote each and when, whatever the caller's
role (they are the server's copy, not the caller's typing), and so does each of its lines (Bill,
2026-12-30, Q898: "yes"). Anything else: none, on the document or on a line. A caller that does
not send it gets none.

Lines are set as if being entered today (line_payload): the copy's line carries what a person types
(item, quantity, a typed tax rate, the line's discount on price and on cost) and the server works
out the rest by the code a new line goes through. Cost: the save's own fill
(save_line_processing.filled_cost: the item's cost now). Price, on a sell document: the customer's
price now (reprice.reprice_line: price_resolver.resolve_price), for every line that has an item,
a line whose price was marked fixed on the source included. Totals and tax: the totals engine, from
today's price less the kept discount. A line with no item (a freight charge, a note) keeps the
price and cost typed on it: the server has nothing to work them out from.

What a copy does not take from its source: id, uuid, ida, dates the server stamps, version, journal
mark, parent link, totals (the save computes them), its events (cash applied and the like), commission
accrual and amounts (an invoice's copy takes each line's reps and
rates, and its save works the amounts out), applied cash, the tag of the bundle it
was loaded from (refs.demo_source), and the system's own metadata. A document's status is where its lifecycle starts ('planned', validate_status); any other
model's is its first listed status. refs.cloned_from {model, id, ida} is
written by the door. A copied invoice line of hours with time entries behind it starts at 0:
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
    # What happened to the source (cash applied to it, when it ended) did not happen to the copy.
    'events', 'dt_completed',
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
LINE_COPY = ('item', 'item_fk_id', 'quantity', 'price', 'cost', 'tax', 'line_type',
             'line_number', 'refs', 'assigned_to_id')
#: A line's discount, on its price and on its cost: kept on the copy (Bill, Q891).
DISCOUNT = ('discount_percent', 'discount_amount')
#: Of a line's price and cost, what the copy of a line with an item takes: the discount and how the
#: figures are rounded. The unit is today's, from the server. (Q891 was first open on a price a
#: person had fixed; to keep one, the change is here: carry 'unit' and 'is_fixed' for such a line.)
RATE_KEPT = (*DISCOUNT, 'precision')
#: Of a line's quantity, what is not the copy's: what is left and done on the source, what
#: order~complete took off it (put back: the copy's quantity is the one that was entered), and
#: the lock on its rates (the copy's rates are today's).
QUANTITY_LEFT = ('remaining', 'is_complete', 'cancel', 'is_fixed')
#: The documents whose copy has the header of one entered today (the module doc), and all a copy's
#: header takes from its source: who it is for, and the discount on the whole document (Q891: "keep
#: the discount"; a document's shipping and other charges are not a discount, and are not kept).
ENTERED = ('quote', 'order', 'invoice', 'purchase')
PARTIES = ('customer_id', 'vendor_id')
#: The body's key for the comments (clone_command).
INCLUDE_COMMENTS = 'include_comments'
#: What the copy's answer says of its lines' figures.
TODAYS_FIGURES = "The copy's lines are at today's costs and prices. Each line's discount was kept; remove it on the line if it is not wanted."
#: And of its header, on a document that names a customer or vendor (ENTERED).
TODAYS_HEADER = ('Everything else is as on a new {model} for this {party} today: its terms, price level, tax, '
                 'addresses, contact and dates are not the source\'s.')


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


def _rate(held, with_unit: bool) -> Dict[str, Any]:
    """A price or a cost as the copy takes it: its discount and precision, and its unit only where the
    server has no item to work one out from (``with_unit``). Nothing that is zero or empty."""
    held = held if isinstance(held, dict) else {}
    keys = (*RATE_KEPT, 'unit') if with_unit else RATE_KEPT
    return {k: copy.deepcopy(held[k]) for k in keys if held.get(k) not in (None, '', 0, 0.0)}


def _line_payload(line) -> Dict[str, Any]:
    """The line as a person would enter it today (the module doc)."""
    from apps.transactions.models.base_line_model import line_item_id
    has_item = bool(line.item_fk_id or line_item_id(line))
    values = {k: copy.deepcopy(getattr(line, k)) for k in LINE_COPY
              if getattr(line, k, None) not in (None, '', [], {})}
    _fresh_commission(values)
    # The source's unit price rides along so the answer can say what it was: on a sell document
    # reprice_line, after the save, sets today's on every line that has an item.
    values['price'] = _rate(values.get('price'), with_unit=True)
    # No unit on the cost of a line with an item: the save fills it (filled_cost), as on a new line.
    values['cost'] = _rate(values.get('cost'), with_unit=not has_item)
    # A rate typed on the line is the person's; what the engine worked out is not.
    values['tax'] = {k: v for k, v in (values.get('tax') or {}).items() if v not in (None, '', 0, 0.0)}
    refs = {k: v for k, v in without_bundle_tag(values.get('refs')).items() if v not in (None, '', [], {})}
    refs.pop('links', None)                           # derived by the line's own save (item, contact)
    source = refs.pop('source', None)
    if source:
        refs['cloned_from'] = source                   # a clone is standalone; its origin is history
    values['refs'] = refs
    quantity = dict(values.get('quantity') or {})
    if quantity:
        active = quantity.get('active', quantity.get('staged', 0))
        if quantity.get('cancel'):
            active = float(active or 0) + float(quantity['cancel'])
        values['quantity'] = {k: v for k, v in quantity.items() if k not in QUANTITY_LEFT}
        values['quantity'].update(active=active, staged=active)
    return {k: v for k, v in values.items() if v not in (None, '', [], {})}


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


def _comments_of(source) -> Dict[str, Any]:
    """The source's comments as a copy carries them: who wrote each and when stay as they were; that
    the source was emailed is not so of the copy. Channels left with nothing are left out."""
    from apps.core.services.comment_stamp import EMAIL
    held = source.comments if isinstance(getattr(source, 'comments', None), dict) else {}
    kept = {channel: [copy.deepcopy(e) for e in said if not (isinstance(e, dict) and e.get('source') == EMAIL)]
            if isinstance(said, list) else copy.deepcopy(said) for channel, said in held.items()}
    return {channel: said for channel, said in kept.items() if said not in (None, '', [], {})}


def _header_as_entered(model_cls, behaviour, values: dict) -> dict:
    """Of the source's header, what the copy of an ENTERED document takes: who it is for, the document's own
    discount, and any value without which the record cannot be made. The save fills the rest (the module doc)."""
    kept = {k: v for k, v in values.items() if k in PARTIES or k in _required(model_cls, behaviour)}
    held = values.get('allocations') if isinstance(values.get('allocations'), dict) else {}
    discount = {k: held[k] for k in DISCOUNT if held.get(k) not in (None, '', 0, 0.0)}
    if discount:
        kept['allocations'] = discount
    return kept


def _copy_line_comments(actor, model_key: str, sources: list, copy_of) -> int:
    """Each line of the copy takes the comments of the line it is the copy of, as the document takes its own
    (_comments_of), stamps kept: the lines are sent as the server's own (server_set), as a conversion's are. How
    many comments went."""
    from apps.core.services.door import Refused
    from apps.core.services.save import save_record
    ours = list(copy_of.lines.order_by('line_number', 'pk'))
    if len(ours) != len(sources):
        raise Refused(500, 'lines_changed', f'Nothing was made: the copy has {len(ours)} lines and its source has '
                      f'{len(sources)}, so the comments on its lines cannot be copied line for line.')
    lines, count = [], 0
    for line, made in zip(sources, ours):
        said = _comments_of(line)
        if said:
            lines.append({'id': made.pk, 'comments': said})
            count += sum(len(entries) for entries in said.values() if isinstance(entries, list))
    if lines:
        save_record(actor, {'id': copy_of.pk}, model_key=model_key, server_set={'lines': lines})
    return count


def clone(actor, model_key: str, source, include_children: bool = True,
          include_comments: bool = False) -> Dict[str, Any]:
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
    if model_key in ENTERED:
        values = _header_as_entered(model_cls, behaviour, values)
    # A document starts where its lifecycle starts (validate_status.TRANSITIONS: 'planned'); a list's
    # first entry ('draft' in the bundles) is a status no transition leads out of (2026-11-30).
    status = getattr(model_cls, 'STATUS_PLANNED', None) or first_status(model_key)
    if not status:
        default = model_cls._meta.get_field('status').get_default() if hasattr(source, 'status') else None
        status = default or None
    if status:
        values['status'] = status
    lines: List[Dict[str, Any]] = []
    sources: list = []
    hours: Dict[int, tuple] = {}
    if include_children and model_key in CHILDREN_MAP:
        from django.apps import apps as dj_apps
        line_name, fk = CHILDREN_MAP[model_key]
        line_cls = dj_apps.get_model('transactions', line_name)
        sources = list(line_cls.objects.filter(**{f'{fk}_id': source.pk}).order_by('line_number', 'pk'))
        lines = [{**_line_payload(line), '_dirty': True} for line in sources]
        if model_key == 'invoice':
            hours = _leave_hours(sources, lines)
    cloned_from = {'model': model_key, 'id': source.pk, 'ida': getattr(source, 'ida', '') or ''}
    refs = without_bundle_tag(values.pop('refs', None))
    refs['cloned_from'] = cloned_from
    requires = tuple(getattr(behaviour, 'NEW_REQUIRES', ()) or ())
    # What the lines carry of cost (the source's discount on it; the unit too on a line with no
    # item) is the server's copy, not a figure the caller typed: it stands whoever clones, so it is
    # not offered against the role's edit list. A portal login's lines are priced by the door, as
    # their own are.
    from apps.core.services import access
    servers_cost = not access.is_portal(actor)
    costs = [line.pop('cost', None) for line in lines] if servers_cost else []
    # The comments are never the caller's to offer: the answer to "copy the comments?" decides, the
    # same for every role (Bill, Q885). Before, they rode with the role's edit list.
    values.pop('comments', None)
    values, lines, offered_out = _offer(actor, model_key, values, lines)
    for line, cost in zip(lines, costs):
        if cost is not None:
            line['cost'] = cost
    ours = {'refs': refs}
    comments = _comments_of(source) if include_comments else {}
    if comments:
        ours['comments'] = comments
    # A document's discount, shipping and other charges are spread over its product lines, and the
    # header is saved before its lines are: sent with them, the save was refused for want of a
    # line to carry them (allocations_without_product_line). They go in a save of their own, after.
    allocations = values.pop('allocations', None) if lines else None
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
        said = list(getattr(result, 'messages', None) or [])
        if allocations:
            spread = save_record(actor, {'allocations': allocations}, model_key=model_key, record_id=record_id,
                                 expected_version=obj.version)
            obj.refresh_from_db()
            not_saved |= set(getattr(spread.obj, '_not_saved', None) or [])
            said += [m for m in getattr(spread, 'messages', None) or [] if m not in said]
        source_had = _values(source, SKIP_FIELDS)
        missing = sorted(n for n in _required(model_cls, behaviour) - {'status'}
                         if n in source_had and getattr(obj, n, None) in (None, ''))
        if missing:
            raise Refused(403, 'clone_incomplete',
                          f'The copy would lack {", ".join(missing)}, which your role may not write; nothing was made.',
                          {'missing': missing})
        # What the save itself repriced comes back as one structured message (reprice_lines):
        # those entries are the answer's ``repriced``, and its messages are sentences.
        if hours:
            said += _hold_hours(obj, hours)
        on_lines = _copy_line_comments(actor, model_key, sources, obj) if include_comments and lines else 0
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
            # every comment that came along, and how many of them are on its lines
            'comments_cloned': on_lines + sum(len(said_there) for said_there in comments.values() if isinstance(said_there, list)),
            'line_comments_cloned': on_lines,
            'not_saved': sorted(not_saved),
            'messages': [*(m for m in said if isinstance(m, str)), *([TODAYS_FIGURES] if lines else []),
                         *([TODAYS_HEADER.format(model=model_key, party='vendor' if getattr(obj, 'vendor_id', None)
                                                 and not getattr(obj, 'customer_id', None) else 'customer')]
                           if model_key in ENTERED else [])]}


def clone_command(ctx) -> Dict[str, Any]:
    """A fresh copy of the record (and its lines), made through the door as the person acting.

    {include_children?: true, include_comments?: false}. ``include_comments`` is the person's answer
    to "copy the comments?": true copies them, false or absent does not (an agent that does not say
    gets none), and anything else is refused. What the role may not write is named in "Not saved";
    a copy that would lack a required value is refused, and nothing is made.
    """
    from apps.core.services.door import Refused
    data = ctx.data or {}
    with_comments = data.get(INCLUDE_COMMENTS, False)
    if not isinstance(with_comments, bool):
        raise Refused(400, 'include_comments_not_a_boolean',
                      f'{INCLUDE_COMMENTS} is true to copy the comments or false to leave them; '
                      f'{with_comments!r} is neither. Nothing was copied.', {INCLUDE_COMMENTS: with_comments})
    return clone(ctx.actor, ctx.model_key, ctx.obj, include_children=data.get('include_children', True) is not False,
                 include_comments=with_comments)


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
                               'lines_cloned', 'comments_cloned', 'line_comments_cloned', 'not_saved', 'messages'),
                         holds={'repriced': Holds(model_key, says=('resolved_by',),
                                                  shows=repriced_shows('lines.') if priced else {})},
                         # the copy's number, its items' quantities, the Actions its save opens, the
                         # erosion a document's own discount is recorded as, and on the source's
                         # recorded hours that the copy did not get them (_hold_hours)
                         # An invoice's copy sells its lines again until a person changes them: the stock
                         # layers it draws on, when the item has any, and their movements (as order~to_invoice).
                         posts=(*NEW_DOCUMENT_POSTS, 'action', 'accounts.erosion',
                                *(('time_entry', 'inventory_layer', 'products.inventorymovement') if model_key == 'invoice' else ())))
