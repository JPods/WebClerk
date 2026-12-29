"""Production workorders: one item per line, signed — Expand and Complete.

Bill, 2026-09-26: "Deal with workorders 1 item at a time in a uniform way, regardless of + or -."
A line is one item and a signed quantity: a **build** line (+) is the item being made; a **consume**
line (−) a part it uses; a **scrap** line (−) the part expected lost, corrected to the actual scrap
before Complete (Bill, 2026-09-27). Three behaviours:

1. No BOM — lines entered by hand, the + line's cost entered on it.
2. One BOM level — Expand depth 1: a − line per child.
3. Full BOM — Expand depth 0: a − line per item with no children; a + and a − line for each item that
   has children (built and used: net zero stock, its cost carried up).

A **negative workorder** (a − build line) is the reversal of a workorder, as a credit memo is of an
invoice (Bill, 2026-12-29, Q840: "Users will have to reverse it by issuing a negative workorder similar
to a credit memo (negative invoice)"). Complete is the same function with the sign turned. One that names the workorder
it reverses gives back what that one used, in proportion (``Original``). One that names none is hand work: its parts are
the lines a person entered, whatever they are, and what that did to the books is said (``by_hand``; Bill, Q846: "should
not return based on bom ... This is a very messy area where hand work is almost always required").

Nothing moves until **Complete**, which writes every line's Pending through the line door, deepest
first — a node's parts, then its + line (costed from the layers they consumed), then its own − line
— in one transaction: all of it, or none of it.
~/Allie/readmes/assessments/2026-09-26-workorder-window.md
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional

from apps.core.services.door import Refused

PRODUCTION_TYPES = ('build', 'consume', 'scrap')


def _lines(wo):
    from apps.transactions.models import WorkOrderLine
    return list(WorkOrderLine.objects.select_for_update().filter(workorder_id=wo.pk).order_by('line_number', 'id'))


def _bom(line) -> Dict[str, Any]:
    refs = line.refs if isinstance(getattr(line, 'refs', None), dict) else {}
    return refs.get('bom') if isinstance(refs.get('bom'), dict) else {}


def _item_env(item) -> Dict[str, Any]:
    return {'item_id': item.pk, 'id_num': item.pk, 'ida': item.ida or '', 'description': item.name or ''}


def is_full_bom_locked(workorder_id) -> bool:
    """A workorder expanded by full BOM is locked from normal editing (Bill, 2026-09-27: "This
    applies to workorders exploded by all BOM. If exploding by 1 BOM user might edit.")."""
    from apps.transactions.models import WorkOrderLine
    return WorkOrderLine.objects.filter(workorder_id=workorder_id, refs__bom_expand__depth=0).exists()


def _refuse_production_state(wo, lines) -> None:
    if getattr(wo, 'kind', '') == 'count':
        raise Refused(400, 'count_workorder', 'A count workorder has no BOM to expand or build to complete.', wo.pk)
    if getattr(wo, 'status', '') == 'complete' or any(l.events for l in lines):
        raise Refused(409, 'workorder_complete',
                      'This workorder is complete; make a new workorder for another build.', wo.pk)


def _bom_children(item_id: int):
    from apps.products.services.bom_ops import list_bom_lines
    return [b for b in list_bom_lines(item_id, as_of=date.today())
            if not b.is_alternate and getattr(b, 'is_active', True)]


# ── Expand ──────────────────────────────────────────────────────────────────────────────────

def expand(ctx) -> Dict[str, Any]:
    """POST /wcapi/workorder/<id>/expand/ {line_id, depth: 1|0}.

    Replaces the lines an earlier expand made under that build line, then writes the BOM's lines:
    depth 1 one level, depth 0 the whole tree. A component's − line takes the BOM's stated quantity
    (``op_data.per_batch``: per build, not per unit); a component with a scrap_factor also gets its
    own − scrap line (stated × scrap_factor, fractional allowed). Refused once anything has moved.

    Under a − build line the parts come back: those of the workorder it names as its parent, in proportion, not today's
    BOM; ``depth`` is then that workorder's. Naming none, there is nothing to expand: its parts are entered by hand (Q846).
    """
    from apps.transactions.models import WorkOrderLine
    wo = ctx.obj
    data = ctx.data or {}
    lines = _lines(wo)
    _refuse_production_state(wo, lines)
    try:
        depth = int(data.get('depth', 1))
    except (TypeError, ValueError):
        depth = -1
    if depth not in (0, 1):
        raise Refused(400, 'depth_invalid', 'depth is 1 (one BOM level) or 0 (the full BOM).', data.get('depth'))
    root = next((l for l in lines if str(l.pk) == str(data.get('line_id'))), None)
    if root is None or root.line_type != 'build':
        raise Refused(400, 'build_line_required', "Name the workorder's build (+) line to expand.",
                      data.get('line_id'))
    if _bom(root).get('root_line_id'):
        raise Refused(400, 'expand_the_top', 'Expand the build line at the top of the tree.', root.pk)

    original = reversed_original(wo) if _active(root) < 0 else None
    if _active(root) < 0 and original is None:
        raise Refused(409, 'parts_by_hand', f'This takes back {_named(root)} and names no workorder it reverses, so its parts are '
                      'not filled in: add a line for each part that comes back, with its quantity, then complete it. To give back '
                      'what a workorder used, name that one as the parent, then expand. To start from the bill of materials, run '
                      'Return to Bill of Materials on the item.', root.pk)

    for line in lines:                         # replace what an earlier expand made
        if _bom(line).get('root_line_id') == root.pk:
            line._actor = ctx.actor
            line._by_command = True
            line.delete()

    from apps.products.models import Item
    top = Item.objects.get(pk=root.item_fk_id or (root.item or {}).get('item_id'))
    made: List[int] = []

    def write(line_type: str, item, qty: Decimal, bom: Dict[str, Any], cost_unit=None) -> WorkOrderLine:
        line = WorkOrderLine(workorder=wo, line_type=line_type, item=_item_env(item), item_fk_id=item.pk,
                             quantity={'active': float(qty)}, refs={'bom': {'root_line_id': root.pk, **bom}})
        if cost_unit is not None:
            line.cost = {'unit': float(cost_unit)}
        line._actor = ctx.actor
        line._by_command = True
        line.save()
        made.append(line.pk)
        return line

    def walk(parent_item, parent_qty: Decimal, parent_line_id: int, level: int, seen: frozenset):
        for b in _bom_children(parent_item.pk):
            child = b.child_item
            if child.pk in seen:
                raise Refused(400, 'bom_cycle', f'{child.ida or child.pk} contains itself in its BOM.', child.pk)
            per_batch = bool((b.op_data or {}).get('per_batch'))
            qty = Decimal(str(b.quantity)) * (1 if per_batch else parent_qty)
            has_children = depth == 0 and bool(_bom_children(child.pk))
            ref = {'bom_id': b.pk, 'parent_line_id': parent_line_id, 'depth': level}
            if has_children:
                plus = write('build', child, qty, {**ref, 'role': 'subassembly'})
                write('consume', child, -qty, {**ref, 'role': 'subassembly-used', 'of_line_id': plus.pk})
                walk(child, qty, plus.pk, level + 1, seen | {child.pk})
            else:
                # Labor and other untracked items carry cost only: stated hours × the item's
                # standard rate (09-22 ruling 1a.2).
                rate = (child.cost or {}).get('standard') if child.is_not_tracked else None
                part = write('consume', child, -qty, {**ref, 'role': 'component'}, cost_unit=rate)
                scrap = Decimal(str(b.scrap_factor or 0))
                if scrap > 0:
                    write('scrap', child, -(qty * scrap).quantize(Decimal('0.0001')),
                          {**ref, 'role': 'scrap', 'of_line_id': part.pk})

    def mirror(original: 'Original') -> int:
        """The lines of the workorder being reversed, scaled to what is taken back; the depth it was expanded to."""
        theirs, ours = original.tops(top.pk), {}
        if not theirs:
            raise Refused(409, 'reverses_nothing', f'{original.name} did not make {top.ida or top.name}, or is not complete yet. '
                          'Name the workorder that did as the parent, or none.', original.wo.pk)
        ours.update({t.pk: root.pk for t in theirs})
        for l, used in original.share(top.pk, -_active(root)):
            link = _bom(l)
            write(l.line_type, l.item_fk, -used, {
                **{k: v for k, v in link.items() if k in ('bom_id', 'depth', 'role')},
                'parent_line_id': ours.get(link.get('parent_line_id'), root.pk),
                **({'of_line_id': ours[link['of_line_id']]} if link.get('of_line_id') in ours else {})},
                cost_unit=(l.cost or {}).get('unit') or None)
            ours[l.pk] = made[-1]
        return ((theirs[0].refs or {}).get('bom_expand') or {}).get('depth', 1)

    if original:
        depth = mirror(original)
    else:
        walk(top, _active(root), root.pk, 1, frozenset({top.pk}))
    # How it was expanded, on the build line itself. Full BOM locks the workorder from normal
    # editing (Bill, 2026-09-27); one level stays editable. .update(): no door, nothing moves.
    refs = dict(root.refs) if isinstance(root.refs, dict) else {}
    refs['bom_expand'] = {'depth': depth}
    WorkOrderLine.objects.filter(pk=root.pk).update(refs=refs)
    return {'workorder_id': wo.pk, 'line_id': root.pk, 'depth': depth, 'lines_created': made}


# ── Complete ────────────────────────────────────────────────────────────────────────────────

def _apply(line, item_id: int, deltas: Dict[str, float], *, reason: str, layer=None, event_extra=None):
    """One line's Pending through the door's writer; it must apply now, or Complete is refused whole."""
    from apps.transactions.services.line_door import _write
    pending = _write(line, item_id, deltas, reason=reason, layer=layer, event_extra=event_extra)
    pending.refresh_from_db()
    if not pending.is_processed():
        raise Refused(409, 'item_locked',
                      f'Item {item_id} is busy (locked by another save); nothing was completed. Try again.',
                      {'line_id': line.pk, 'item_id': item_id})
    line.refresh_from_db()
    return pending


def _consumed_cost(line) -> Decimal:
    """What a − line took from the layers (its last event), or, for an untracked line, its cost."""
    for event in reversed(line.events or []):
        if isinstance(event, dict):
            if isinstance(event.get('consumed'), dict):
                return Decimal(str(event['consumed'].get('cost') or 0))
            if 'cost' in event:
                return Decimal(str(event.get('cost') or 0))
    return Decimal('0')


def complete(ctx) -> Dict[str, Any]:
    """POST /wcapi/workorder/<id>/complete/ — the build moves its stock, all or nothing.

    Per build line, deepest first: its subassemblies (each built, then used from the layer it just
    made), its parts and scrap, then the + line itself, costed from the layers its − lines consumed
    (Bill: "Actual costs come from inventory_layers consumed"). Every Pending goes through the line
    door's writer; the applier is the only thing that moves stock. A Pending that cannot apply now
    refuses the whole Complete.

    A build line of − (a negative workorder, Bill, Q840) runs the same steps from the other end: what was
    made leaves the shelf, then its parts, scrap and labor come back, each subassembly back on the shelf and
    then taken apart. Naming the workorder it reverses (``reversed_original``), it moves the layers and costs
    that one moved. Naming none, what was made leaves by the item's costing method and the parts entered come back at
    average cost, as goods on a credit memo do, and the answer says what went to variance (``by_hand``).
    """
    from apps.products.models import Item
    from apps.products.services.price_resolver import resolve_cost
    from apps.transactions.models.base_line_model import line_item_id
    from apps.transactions.services.line_door import _is_tracked, _stock_warehouse

    wo = ctx.obj
    lines = _lines(wo)
    _refuse_production_state(wo, lines)
    others = [l for l in lines if l.line_type not in PRODUCTION_TYPES]
    if others:
        raise Refused(400, 'production_line_type',
                      "A workorder's lines are build, consume or scrap.",
                      {'line_ids': [l.pk for l in others]})
    builds = [l for l in lines if l.line_type == 'build']
    tops = [l for l in builds if not _bom(l).get('parent_line_id')]
    if not tops:
        raise Refused(400, 'build_line_required', 'A build needs a build line: the item being made.', wo.pk)

    def children(build) -> List:
        kids = [l for l in lines if _bom(l).get('parent_line_id') == build.pk]
        if build in tops and len(tops) == 1:
            # Lines entered by hand (no BOM link) belong to the one item being made.
            kids += [l for l in lines if l is not build and not _bom(l) and l.line_type != 'build']
        return kids

    unlinked = [l for l in lines if not _bom(l) and l.line_type != 'build']
    if unlinked and len(tops) > 1:
        raise Refused(400, 'line_unlinked', 'With several items being made, link each part to its build line.',
                      {'line_ids': [l.pk for l in unlinked]})

    original = reversed_original(wo) if any(_active(l) < 0 for l in tops) else None
    done: List[int] = []
    said: List[str] = []
    capped: List[str] = []

    def comes_back(line, item_id: int, qty: Decimal) -> List[Dict[str, Any]]:
        """Where a part a negative workorder gives back lands, and at what cost."""
        history = original.used(line, item_id) if original else []
        if history:
            return [{'give_back': float(qty), 'history': history}]
        worth = resolve_cost(item_id, basis='avg')
        if worth.basis != 'avg':
            said.append(f'{_named(line)}: it has no average cost, so what came back is in stock at '
                        + ('0.' if worth.basis == 'none' else f'its {worth.basis} cost.'))
        return [{'return': float(qty), 'warehouse_id': _stock_warehouse(line), 'unit_cost': float(worth.unit)}]

    def use(line, sign: int, from_layers=()) -> Decimal:
        """A part of a build: out of stock (−), or back into it (+) under a negative one. Its cost, signed."""
        item_id = line_item_id(line)
        qty = _active(line)
        if not qty:
            return Decimal('0')
        if (qty > 0) == (sign > 0):
            raise Refused(409, 'line_direction', f'{_named(line)} moves the same way as the item being made. '
                          'Save the line again: its sign follows the build line.', {'line_id': line.pk})
        line._actor = ctx.actor
        if not _is_tracked(item_id):
            rate = ((original.rate(line, item_id) if original else None) or (line.cost or {}).get('unit')
                    or ((Item.objects.filter(pk=item_id).values_list('cost', flat=True).first() or {}).get('standard')))
            _apply(line, item_id, {}, reason=line.line_type,
                   event_extra={'qty': float(qty), 'cost': float(Decimal(str(rate or 0)) * -qty)})
        else:
            _apply(line, item_id, {'on_hand': float(qty)}, reason=line.line_type,
                   layer=comes_back(line, item_id, qty) if qty > 0 else _out_of(-qty, from_layers))
        done.append(line.pk)
        return _consumed_cost(line)

    def make(line, qty: Decimal, *, cost=None, from_layers=()) -> None:
        """The item itself: onto the shelf in a layer of its own at the cost of its parts, or off it."""
        line._actor = ctx.actor
        if qty > 0:
            parts, unit = cost
            _apply(line, line_item_id(line), {'on_hand': float(qty)}, reason='build',
                   layer=[{'build': float(qty), 'warehouse_id': _stock_warehouse(line), 'unit_cost': float(unit)}],
                   event_extra={'unit_cost': float(unit), 'parts_cost': float(parts)})
        else:
            _apply(line, line_item_id(line), {'on_hand': float(qty)}, reason='build',
                   layer=_out_of(-qty, from_layers))
            _refuse_shortfall(line, -qty)
        done.append(line.pk)

    def build(line, from_layers=()) -> Optional[int]:
        qty = _active(line)
        if not qty:
            raise Refused(400, 'build_quantity', 'A build line needs its quantity: + to make the item, − to take '
                          'back what a workorder made.', line.pk)
        sign = 1 if qty > 0 else -1
        total = Decimal('0')
        kids = children(line)
        subs = {l.pk: l for l in kids if l.line_type == 'build'}
        if sign < 0:                                       # what was made goes first
            make(line, qty, from_layers=from_layers)
        for kid in kids:                                   # subassemblies, each built and then used,
            if kid.line_type == 'build':                   # or put back and then taken apart
                continue
            pair = _bom(kid).get('of_line_id')
            if kid.line_type == 'consume' and pair in subs:
                sub = subs.pop(pair)
                if sign > 0:
                    layer_id = build(sub)
                    total += use(kid, sign, [(layer_id, _active(sub))])
                else:
                    use(kid, sign)
                    build(sub, _landed_in(kid))
        for kid in kids:                                   # then parts and scrap
            if kid.line_type in ('consume', 'scrap') and kid.pk not in done:
                used = use(kid, sign)
                # Scrap is expensed, not built into the item (Bill, 2026-09-30): it leaves stock
                # like any part, and its cost posts to scrap when the workorder is journalized.
                if kid.line_type == 'consume':
                    total += used
        if sign > 0:
            entered = Decimal(str((line.cost or {}).get('unit') or 0))
            make(line, qty, cost=(total, (total / qty) if kids else entered))     # case 1: the cost entered on the line
        return line.inventory_layer_id

    def take_back(top) -> Optional[int]:
        """Each asks what is left to take back when it moves, so two lines of one workorder do not take the same units."""
        parts = [l for l in lines if l not in tops and _bom(l).get('root_line_id', tops[0].pk) == top.pk]
        layers = original.made(top, line_item_id(top), -_active(top), bool(children(top))) if original else ()
        fewer = original.settle(top, parts) if original else []
        less = _to_what_is_on_hand(top, parts)
        if less:
            capped.append(less)
            fewer = original.settle(top, parts) if original else []
        said.extend(fewer)
        return build(top, layers)

    made = [{'line_id': top.pk, 'layer_id': take_back(top) if _active(top) < 0 else build(top)} for top in tops]
    wo.status = 'complete'
    wo.save(update_fields=['status', 'dt_modified', 'version'])
    hand = by_hand(wo)
    notes = [*(c.split(OVERRIDE)[0].strip() for c in capped), *([hand['said']] if hand else [])]
    out = {'workorder_id': wo.pk, 'made': made, 'lines_applied': len(done), 'messages': [*capped, *said, *notes[len(capped):]]}
    if notes:
        out['process_note'] = f"workorder~complete: {' '.join(notes)}"
    return out


def on_hand(item_id: int) -> Decimal:
    """What is on the shelf of an item, 0 when it is short; its row held, so it stays so until this is done."""
    from apps.products.models import Item
    quantity = Item.objects.select_for_update().values_list('quantity', flat=True).get(pk=item_id)
    return max(Decimal(str((quantity or {}).get('on_hand') or 0)), Decimal('0'))


#: What someone with authority does when more is to be taken back than is on hand (Bill, Q845).
OVERRIDE = ('To take back the rest, put it on hand first: a credit memo for units that were sold, or, with the authority to, a stock '
            'count (Adjust Inventory) and its cost (Value Found Stock). A value alone is corrected by a manual journal '
            'entry on the inventory account.')


def _to_what_is_on_hand(top, parts) -> str:
    """Bring a line that takes back more than is on hand to what is, its parts in proportion, and say so; '' when it is all
    there. "allow only the quantity on hand and inform the user" (Bill, Q845). With none on hand nothing can be done."""
    from apps.transactions.models.base_line_model import line_item_id
    asked, held = -_active(top), on_hand(line_item_id(top))
    if asked <= held:
        return ''
    if not held:
        raise Refused(409, 'made_units_gone', f'{_named(top)}: asked {_n(asked)}, none on hand; nothing was taken back. {OVERRIDE}',
                      {'line_id': top.pk, 'asked': float(asked), 'on_hand': 0.0, 'short': float(asked)})
    for line, qty in [(top, -held), *((l, (_active(l) * held / asked).quantize(Decimal('0.0001'))) for l in parts)]:
        line.quantity = {**line.quantity, 'active': float(qty)}
        line._by_command = True
        line.save()
    return (f'{_named(top)}: asked {_n(asked)}, {_n(held)} on hand, took back {_n(held)}; {_n(asked - held)} not reversed. {OVERRIDE} '
            'Then take it back on another negative workorder.')


def by_hand(wo) -> Optional[Dict[str, Any]]:
    """What a negative workorder that names no original did, from its lines' events: {out, back, variance, said}, or None
    when it is not one or has moved nothing. Any part may be entered; none of it is silent (Bill, Q846). Scrap that comes back
    is its own account's, so it is said and is no part of the variance."""
    if wo.parent_model == 'workorder' and wo.parent_id:
        return None
    lines = list(wo.lines.order_by('line_number', 'id'))
    tops = [l for l in lines if l.line_type == 'build' and _active(l) < 0 and not _bom(l).get('parent_line_id')]
    made = [l for l in lines if l.line_type == 'build' and not _bom(l).get('parent_line_id')]
    moved = [l for l in lines if l.events and (l in tops or (l not in made and any(_bom(l).get('root_line_id', t.pk) == t.pk for t in tops)))]
    if not moved:
        return None
    worth = {l.pk: _consumed_cost(l).quantize(Decimal('0.01')) for l in moved}       # out of stock +, back into it -
    taken = [l for l in moved if l in tops]
    parts = [l for l in moved if l not in tops and _bom(l).get('role') not in ('subassembly', 'subassembly-used')]
    out = sum((worth[l.pk] for l in taken), Decimal('0'))
    back = -sum((worth[l.pk] for l in moved if l not in taken and l.line_type != 'scrap'), Decimal('0'))
    def listed(which):  # noqa: E306
        return ', '.join(f'{_n(abs(_active(l)))} {_named(l)} worth {abs(worth[l.pk])}' for l in which)
    left = out - back
    said = (f'Takes {listed(taken)} out of stock. ' + (f'Returns {listed(parts)}. ' if parts else 'Returns no parts. ')
            + (f'{abs(left)} goes to inventory cost variance: {"less" if left > 0 else "more"} came back than went out.'
               if left else 'Nothing goes to variance.'))
    return {'out': out, 'back': back, 'variance': left, 'said': said}


def _active(line) -> Decimal:
    return Decimal(str((line.quantity or {}).get('active') or 0))


def _event_qty(event) -> Decimal:
    return Decimal(str(event.get('qty') or 0))


def _done(line) -> Decimal:
    """What Complete moved on this line, signed."""
    return sum((_event_qty(e) for e in line.events or [] if isinstance(e, dict)), Decimal('0'))


def _n(quantity: Decimal) -> str:
    return f'{float(quantity):g}'


def _named(line) -> str:
    item = line.item if isinstance(line.item, dict) else {}
    return (item.get('ida_item') or item.get('ida') or item.get('description')
            or (line.item_fk.ida if line.item_fk_id else '') or f'Line {line.line_number or line.pk}')


def _out_of(qty: Decimal, from_layers) -> List[Dict[str, Any]]:
    """Take qty from these layers [(id, quantity)] first, the rest by the item's costing method."""
    specs = []
    for layer_id, held in from_layers:
        take = min(qty, Decimal(str(held)))
        if take > 0:
            specs.append({'consume': float(take), 'layer_id': layer_id})
            qty -= take
    return specs + ([{'consume': float(qty), 'layer_id': None}] if qty > 0 else [])


def _landed_in(line) -> List:
    """[(layer, quantity)] a part that just came back landed in."""
    consumed = (line.events or [{}])[-1].get('consumed') or {}
    return [(e['layer_id'], -Decimal(str(e['qty']))) for e in consumed.get('layers') or []]


def _refuse_shortfall(line, qty: Decimal) -> None:
    """What a negative workorder takes back came whole out of layers: its quantity was on hand (_to_what_is_on_hand), so a
    layer that lacks it means the count and the layers differ. The refusal undoes the whole Complete."""
    short = Decimal(str(((line.events or [{}])[-1].get('consumed') or {}).get('short') or 0))
    if short > 0:
        raise Refused(409, 'made_units_gone', f'{_named(line)}: {_n(qty)} are on hand, and the inventory layers hold {_n(short)} fewer. '
                      'Count the item first (Adjust Inventory): that brings the two together.',
                      {'line_id': line.pk, 'asked': float(qty), 'on_hand': float(qty - short), 'short': float(short)})


# ── The workorder a negative one reverses ───────────────────────────────────────────────────

def reversed_original(wo) -> Optional['Original']:
    """The workorder a negative workorder names as its parent (parent_model 'workorder', parent_id), locked so
    two reversals of it cannot both take back the same units; None when it names none."""
    from apps.transactions.models import WorkOrder
    if wo.parent_model != 'workorder' or not wo.parent_id:
        return None
    named = WorkOrder.objects.select_for_update().filter(pk=wo.parent_id).first()
    if named is None or named.pk == wo.pk:
        raise Refused(409, 'reverses_nothing', f'This workorder names workorder #{wo.parent_id} as its parent, and there is '
                      'no such workorder to reverse. Name the one that made the goods, or none.', wo.parent_id)
    return Original(named)


class Original:
    """What a workorder made and used, less what the negative workorders that name it took back: read from the events
    the applier wrote on their lines, never from the lines' own figures, and read again at each question, for the
    workorder asking may have just moved some of it. The workorder is locked, so no other reversal of it comes between."""

    def __init__(self, wo):
        from apps.transactions.models import WorkOrderLine
        self.wo, self.name = wo, f'Workorder {wo.ida or wo.pk}'
        self.lines = list(WorkOrderLine.objects.filter(workorder_id=wo.pk).order_by('line_number', 'id'))

    def _events(self, line_type: str, item_id: int, tops: bool = False) -> List[Dict[str, Any]]:
        """Its events of an item, and what each workorder that names it did the other way, oldest first."""
        from django.db.models import Q
        from apps.transactions.models import WorkOrderLine
        from apps.transactions.models.base_line_model import line_item_id
        back = -1 if line_type == 'build' else 1                 # a unit taken back leaves stock; a part given back enters it
        found = []
        for line in WorkOrderLine.objects.filter(
                Q(workorder_id=self.wo.pk) | Q(workorder__parent_model='workorder', workorder__parent_id=self.wo.pk),
                line_type=line_type).order_by('workorder_id', 'line_number', 'id'):
            if line_item_id(line) != item_id or (tops and _bom(line).get('parent_line_id')):
                continue
            found += [e for e in line.events or [] if isinstance(e, dict)
                      and (line.workorder_id == self.wo.pk or _event_qty(e) * back > 0)]
        return sorted(found, key=lambda e: e.get('dt') or 0)

    def tops(self, item_id: int) -> List:
        """The lines that say it made this item."""
        from apps.transactions.models.base_line_model import line_item_id
        return [l for l in self.lines if l.line_type == 'build' and line_item_id(l) == item_id
                and not _bom(l).get('parent_line_id') and _done(l) > 0]

    def items(self) -> List:
        """The items it made, in the order of its lines."""
        from apps.products.models import Item
        from apps.transactions.models.base_line_model import line_item_id
        made = dict.fromkeys(line_item_id(l) for l in self.lines if l.line_type == 'build' and not _bom(l).get('parent_line_id') and _done(l) > 0)
        held = Item.objects.in_bulk(made)
        return [held[pk] for pk in made if pk in held]

    def left(self, item_id: int) -> Decimal:
        """How many of an item it made that no negative workorder took back yet."""
        return sum((_event_qty(e) for e in self._events('build', item_id, tops=True)), Decimal('0'))

    def share(self, item_id: int, units: Decimal) -> List:
        """[(line, quantity)]: what ``units`` of the item are of each line under it, signed as the line moved. Counted from
        all that was taken back before to all that is after, at four places, so the parts of every reversal of a build add
        up to exactly what it used."""
        tops = self.tops(item_id)
        roots, made = {l.pk for l in tops}, sum((_done(l) for l in tops), Decimal('0'))
        before = made - sum((_event_qty(e) for e in self._events('build', item_id, tops=True)), Decimal('0'))
        def upto(used, n):  # noqa: E306
            return used if n == made else (used * n / made).quantize(Decimal('0.0001'))
        return [(l, upto(_done(l), before + units) - upto(_done(l), before)) for l in self.lines
                if l.pk not in roots and l.item_fk_id and _done(l) and _bom(l).get('root_line_id', tops[0].pk) in roots]

    def settle(self, top, lines) -> List[str]:
        """Hold the parts of a line that takes units back to what those units used: another part, or more of one, is refused;
        fewer is allowed, and said. A line within rounding is brought to the exact quantity."""
        from apps.transactions.models.base_line_model import line_item_id
        due: Dict[Any, Decimal] = {}
        for l, used in self.share(line_item_id(top), -_active(top)):
            key = (l.line_type, line_item_id(l))
            due[key] = due.get(key, Decimal('0')) - used
        sent: Dict[Any, List] = {}
        for l in lines:
            sent.setdefault((l.line_type, line_item_id(l)), []).append(l)
        said = []
        for key in {**due, **sent}:
            own = sent.get(key, [])
            should, does = due.get(key, Decimal('0')), sum((_active(l) for l in own), Decimal('0'))
            off = abs(does) - abs(should)
            if abs(off) <= Decimal('0.0002') * len(own):              # a line cut to what is on hand is rounded twice
                if off:
                    own[-1].quantity = {**own[-1].quantity, 'active': float(_active(own[-1]) + should - does)}
                    own[-1]._by_command = True
                    own[-1].save()
                continue
            name = _named(own[0]) if own else _named(next(l for l in self.lines if (l.line_type, line_item_id(l)) == key))
            if off > 0:
                raise Refused(409, 'more_than_used', f'{name}: {_n(-_active(top))} of {_named(top)} from {self.name} used '
                              f'{_n(abs(should)) if should else "none"}, and this gives back {_n(abs(does))}. Set the line to '
                              f'{_n(abs(should))}{"" if should else " or take it off"}, or expand again. For anything else, make a negative '
                              'workorder that names no parent, and enter its parts by hand.',
                              {'line_id': own[0].pk, 'asked': float(abs(does)), 'used': float(abs(should))})
            said.append(f'{name}: {_n(abs(does))} of the {_n(abs(should))} used came back; the value of the rest goes to variance.')
        return said

    def made(self, line, item_id: int, qty: Decimal, has_parts: bool) -> List:
        """[(layer, quantity)] this workorder made of the item and still stands for, newest first."""
        held: Dict[int, Decimal] = {}
        for event in self._events('build', item_id, tops=True):
            for e in (event.get('consumed') or {}).get('layers') or []:
                held[e['layer_id']] = held.get(e['layer_id'], Decimal('0')) - Decimal(str(e['qty']))
        left = sum(held.values(), Decimal('0'))
        if qty > left:
            raise Refused(409, 'more_than_made', f'{self.name} made {_n(max(left, Decimal(0)))} of {_named(line)} that are not yet '
                          f'taken back, and this takes back {_n(qty)}. Take back what it made, or name the workorder that '
                          'made the rest on another negative workorder.',
                          {'line_id': line.pk, 'asked': float(qty), 'left': float(left)})
        if not has_parts and any(l.line_type != 'build' for l in self.lines):
            raise Refused(409, 'parts_missing', f'{self.name} used parts, and this workorder has none to give back. '
                          'Expand its build line first: that writes what the workorder used.', {'line_id': line.pk})
        return sorted(((k, v) for k, v in held.items() if v > 0), reverse=True)

    def used(self, line, item_id: int) -> List[Dict[str, Any]]:
        """What it took of a part, for give_back; [] for one it never took."""
        history = [e['consumed'] for e in self._events(line.line_type, item_id) if isinstance(e.get('consumed'), dict)]
        if any(float(h.get('short') or 0) for h in history):
            raise Refused(409, 'original_was_short', f'{self.name} used more {_named(line)} than was in stock, so part of it '
                          'never came from a layer and has no layer to go back to. Receive the missing goods first, then '
                          'make this workorder without naming the one it reverses, and enter its parts by hand: they come '
                          'back at average cost.',
                          {'line_id': line.pk})
        return history

    def rate(self, line, item_id: int) -> Optional[Decimal]:
        """What it paid for one of an item that holds no stock (labor)."""
        from apps.transactions.models.base_line_model import line_item_id
        paid = [e for l in self.lines if l.line_type == line.line_type and line_item_id(l) == item_id
                for e in l.events or [] if isinstance(e, dict) and 'cost' in e and e.get('qty')]
        qty = sum((_event_qty(e) for e in paid), Decimal('0'))
        return abs(sum((Decimal(str(e['cost'])) for e in paid), Decimal('0')) / qty) if qty else None


def register() -> None:
    from apps.core.services.verbs import register_command
    register_command('workorder', 'expand', expand, says=('workorder_id', 'line_id', 'depth', 'lines_created'), posts=('item',))
    from apps.core.services.verbs import Holds
    register_command('workorder', 'complete', complete, says=('workorder_id', 'lines_applied', 'messages'),
                     holds={'made': Holds('workorder_line', says=('line_id', 'layer_id'))},
                     # a part taken short opens an Action (inventory_layers._create_deficit_alert)
                     posts=('inventory_layer', 'products.inventorymovement', 'item', 'action'))
