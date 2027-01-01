"""Found stock nobody could value, told to the admins (Bill, 2026-12-28, Q797: "In real data, we should
report these to users to clean up"): one open Action per item, naming every line that brought some in.

``item~value_found`` is the clean-up: accounting or an admin gives the unit cost once, and the stock, the
lines that found it, the sales already made from it and the journal all take it. Adjusting the stock out and
in again reaches none of the units already sold.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Tuple

KEY = 'found_without_cost'
#: The Action that names what the command could not post again, for accounting to post.
TO_POST = 'found_cost_to_post'
#: The documents whose posted cost the command corrects: reversed and posted again, whole.
REPOSTS = ('invoice', 'workorder')


def tell_unvalued(line, quantity: float) -> None:
    """``quantity`` of this count or adjust line's item came into stock at 0. Called by the line's save."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.core.services.verbs import open_admin_action, open_admin_actions
    from apps.products.models import Item
    from apps.transactions.models.base_line_model import line_item_id
    item = Item.objects.only('id', 'ida', 'name').get(pk=line_item_id(line))
    name = item.ida or item.name or item.pk
    row = f'- {quantity:g} on workorder {line.workorder.ida or line.workorder_id}, line {line.line_number or line.pk}'
    action = open_admin_actions(**{f'refs__{KEY}__item_id': item.pk}).order_by('id').first()
    if action is None:
        open_admin_action(
            source='inventory', title=f'{name}: found stock is in at a cost of 0', priority=3,
            description=(f'Stock of {name} was found, no cost was given, and the item has no average cost, so it is '
                         'in stock at 0 and sells at a cost of 0. To value it, open the item and choose Workflow, '
                         'Value Found Stock (accounting or an admin; the command item~value_found), and give its unit '
                         'cost. The stock and the sales already made from it take that cost, and this Action is '
                         f'completed. Do not adjust the stock out and in: units already sold would keep the cost of 0.\n\n{row}'),
            refs={KEY: {'item_id': item.pk, 'lines': [line.pk]}})
        return
    said = (action.description or {}).get('en') or ''
    lines = [*action.refs[KEY]['lines'], line.pk]
    save_record(Actor.system(source='inventory'), {
        'id': action.pk, 'description': {'en': f'{said}\n{row}'},
        f'refs.{KEY}': {'item_id': item.pk, 'lines': list(dict.fromkeys(lines))}}, model_key='action')


def _at_zero(item_id: int, line_id: int = 0) -> list:
    """The item's layers of found stock standing at a cost of 0, locked. A layer its own line took all the
    way back out (the find was undone) holds nothing to value."""
    from django.db.models import Sum
    from apps.products.models.inventory_layer import InventoryLayer, InventoryMovement
    from apps.transactions.models import WorkOrderLine
    from apps.transactions.services.line_door import is_correction
    layers = InventoryLayer.objects.select_for_update().filter(item_id=item_id, parent_model='workorderline')
    if line_id:
        layers = layers.filter(parent_id=line_id)
    layers = [l for l in layers.order_by('id') if not float((l.cost or {}).get('landed') or 0)]
    lines = {l.pk: l for l in WorkOrderLine.objects.select_related('workorder').filter(pk__in=[l.parent_id for l in layers])}
    return [l for l in layers if l.parent_id in lines and is_correction(lines[l.parent_id])
            and InventoryMovement.objects.filter(inventory_layer=l, parent_model='workorderline', parent_id=l.parent_id)
            .aggregate(net=Sum('quantity'))['net']]


def _give_cost(layer, unit: Decimal) -> None:
    """The layer at its cost, and the movement of no units that says so in the inventory journal."""
    from apps.products.models.inventory_layer import InventoryMovement
    layer.update_cost_after_receipt(unit_po=float(unit), freight=0.0, duty=0.0, handling=0.0, vat=0.0)
    layer.save(update_fields=['cost'])
    InventoryMovement.objects.create(
        item_id=layer.item_id, warehouse=layer.warehouse, inventory_layer=layer, site_code=layer.warehouse.site_code,
        movement_type=InventoryMovement.MOVEMENT_ADJUST, quantity=0, reason=f'found stock valued: 0 to {unit:g}'[:120],
        metadata={'recost': {'from': 0, 'to': float(unit)}}, parent_model=layer.parent_model, parent_id=layer.parent_id)


def _tell_line(line, layer_ids: set, unit: Decimal) -> None:
    """The line's record of what it took from these layers, at their cost: a later return, a build and the
    margin read it there. What it said before stays beside it."""
    events = []
    for event in line.events or []:
        consumed = event.get('consumed') if isinstance(event, dict) else None
        if isinstance(consumed, dict) and any(t.get('layer_id') in layer_ids for t in consumed.get('layers') or []):
            added, layers = Decimal('0'), []
            for take in consumed['layers']:
                if take.get('layer_id') in layer_ids:
                    was = Decimal(str(take.get('unit_cost') or 0))
                    added += Decimal(str(take.get('qty') or 0)) * (unit - was)
                    take = {**take, 'unit_cost': float(unit), 'unit_cost_was': float(was)}
                layers.append(take)
            event = {**event, 'consumed': {**consumed, 'layers': layers,
                                           'cost': float(Decimal(str(consumed.get('cost') or 0)) + added)}}
        events.append(event)
    line.events = events
    type(line).objects.filter(pk=line.pk).update(events=events)      # its own save would run its stock door


def _documents(layer_ids: set) -> Dict[Tuple[str, int], list]:
    """{(document model, id): its lines} of every line that moved these layers."""
    from django.apps import apps
    from apps.products.models.inventory_layer import InventoryMovement
    moved: Dict[str, set] = {}
    for model, pk in InventoryMovement.objects.filter(inventory_layer_id__in=layer_ids).values_list('parent_model', 'parent_id'):
        moved.setdefault(model, set()).add(pk)
    found: Dict[Tuple[str, int], list] = {}
    for model, ids in sorted(moved.items()):
        for line in apps.get_model('transactions', model).objects.filter(pk__in=ids).order_by('pk'):
            found.setdefault((line.parent._meta.model_name, line.parent_id_value), []).append(line)
    return found


def _why_not(model: str, document) -> str:
    """Why a posted document is left for accounting; '' when it is reversed and posted again."""
    from django.db.models import Max
    from apps.accounts.models.gl_journal import GlJournal, document_date
    from apps.accounts.services.period_close import closed_through
    from apps.transactions.services.document_lock import lock_of
    if model not in REPOSTS:
        return f'a {model} is posted again by hand'
    if lock_of(document):
        return 'it is locked by hand'
    rows = GlJournal.objects.filter(source_model=model, source_id=document.pk).aggregate(last=Max('dt_document'))
    if (rows['last'] or document_date(model, document.pk)) <= closed_through():
        return 'its period is closed'
    return ''


def _post_again(actor, model: str, document, reason: str, warnings: list) -> str:
    """Reverse the document's entry and post it at the layers' cost now. '' or why it could not be: then
    nothing of it changed. What the posting warned of is added to ``warnings``."""
    from django.db import transaction
    from apps.core.services.door import Refused
    from apps.core.services.verbs import run_command
    from apps.transactions.services.pricing.totals_compute import recalculate_totals
    try:
        with transaction.atomic():
            run_command(actor, 'unjournalize', model, document.pk, {'reason': reason})
            if model == 'workorder':
                recalculate_totals(document.pk, model)
            said = run_command(actor, 'journalize', model, document.pk, {}).get('warning')
    except Refused as refusal:
        return refusal.message
    if said:
        warnings.append(said)
    return ''


def value_found(ctx) -> Dict[str, Any]:
    """POST /wcapi/item/<id>/value_found/ {unit_cost, line?}: the unit cost of this item's found stock that
    came in at 0. ``line`` (a count workorder's line) values only what that line found, when two finds are
    worth different costs.

    The layers and the lines that found them take the cost, and each line that took from those layers
    records it. A document not posted yet posts at it. A posted one is reversed and posted again, unless
    it is locked by hand or its period is closed: that one is left as it is and named to accounting. The
    item's Action is completed when none of its found stock is left at 0."""
    from apps.core.services.action_complete import completion
    from apps.core.services.comment_stamp import append_comment
    from apps.core.services.door import Actor, Refused
    from apps.core.services.save import save_record
    from apps.core.services.verbs import open_admin_action, open_admin_actions
    from apps.products.models import Item
    from apps.products.services.inventory.inventory_layers import recalc_average_cost
    from apps.transactions.models import WorkOrderLine
    from apps.transactions.services.pricing.totals_compute import recalculate_totals
    data, item = ctx.data or {}, ctx.obj
    name = item.ida or item.name or str(item.pk)
    try:
        unit = Decimal(str(data.get('unit_cost') or 0)).quantize(Decimal('0.0001'))
        line_id = int(data.get('line') or 0)
    except (InvalidOperation, TypeError, ValueError):
        raise Refused(400, 'unit_cost_needed', 'Give the unit cost as a number: unit_cost.', {})
    if not unit.is_finite() or unit <= 0:
        raise Refused(400, 'unit_cost_needed', f'Give what one {name} is worth, above 0: unit_cost.', {})
    Item.objects.select_for_update().get(pk=item.pk)
    layers = _at_zero(item.pk, line_id)
    if not layers:
        raise Refused(409, 'nothing_at_zero', f'{name} has no found stock in at a cost of 0'
                      + (f' from line {line_id}.' if line_id else '.'), {})
    ids = {layer.pk for layer in layers}
    for layer in layers:
        _give_cost(layer, unit)
    for found in WorkOrderLine.objects.filter(pk__in={layer.parent_id for layer in layers}):
        cost = found.cost if isinstance(found.cost, dict) else {}
        WorkOrderLine.objects.filter(pk=found.pk).update(
            cost={**cost, 'unit': float(unit), 'precision': max(int(cost.get('precision') or 0), 4)})
    reason = f'Found stock of {name} that was in at a cost of 0 is valued (Q797)'
    user = getattr(ctx.actor, 'user', None)
    posted, listed, warnings, units = [], [], [], sum(float((l.quantity or {}).get('received') or 0) for l in layers)
    for (model, pk), lines in _documents(ids).items():
        for line in lines:
            _tell_line(line, ids, unit)
        document = lines[0].parent
        called = f'{model} {document.ida or pk}'
        built = model == 'workorder' and document.kind != 'count'
        if built:
            why = 'what it made was costed with these units at 0, and that layer keeps its cost'
        elif not document.dt_journaled:
            if model == 'workorder':
                recalculate_totals(pk, model)
            continue
        else:
            why = _why_not(model, document) or _post_again(ctx.actor, model, document, reason, warnings)
        (listed if why else posted).append(f'{called}: {why}' if why else called)
    recalc_average_cost(item.pk)
    messages = [f'{units:g} found are valued at the unit cost given, and so are the sales made from them.']
    if posted:
        messages.append('Reversed and posted again: ' + ', '.join(posted) + '.')
    if listed:
        messages.append('Left for accounting: ' + '; '.join(listed) + '. An Action lists them.')
        open_admin_action(
            source='inventory', title=f'{name}: documents to correct for the cost of found stock', priority=3,
            description=(f'{reason}, by {ctx.actor.describe()}. These documents were not posted again. Correct each with '
                         'a journal entry for the difference; or, where it is only locked, unlock it, then unjournalize '
                         'and journalize it, and it posts at the cost given.\n\n' + '\n'.join(f'- {l}' for l in listed)),
            refs={TO_POST: {'item_id': item.pk, 'documents': listed}})
    closed = False
    if not _at_zero(item.pk):
        for action in open_admin_actions(**{f'refs__{KEY}__item_id': item.pk}):
            append_comment(action, 'process', ' '.join(messages), user=user, source='value_found')
            save_record(Actor.system(source='inventory'), {'id': action.pk}, model_key='action',
                        server_set={**completion(), 'comments': action.comments})
            closed = True
    elif line_id:
        messages.append('Other found stock of this item is still in at 0.')
    messages.extend(warnings)          # after the Action's note: these may name an amount
    return {'id': item.pk, 'layers': len(layers), 'posted_again': posted, 'left_for_accounting': listed,
            'action_completed': closed, 'messages': messages,
            'process_note': f'item~value_found: {units:g} found valued; {len(posted)} posted again, {len(listed)} left'}


def register() -> None:
    from apps.core.services import access
    from apps.core.services.verbs import PARTY_POSTS, register_command
    register_command('item', 'value_found', value_found, roles=access.ACCOUNTING_ROLES,
                     says=('layers', 'posted_again', 'left_for_accounting', 'action_completed', 'messages'),
                     posts=('products.inventorylayer', 'products.inventorymovement', 'gl_journal', 'invoice', 'invoice_line',
                            'workorder', 'workorder_line', 'action', 'contact', *PARTY_POSTS))
