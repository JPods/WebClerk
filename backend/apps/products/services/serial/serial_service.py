"""A serial's claim and service are Actions (Bill, 2026-11-29): "This will be one or more action
records. That action record many trigger purchases, workorder, cash, return (negative invoice)...
But the primary serial management is an action. ... Anyone can work on an action and serial item.
It is mostly an operation task."

    serial~claim    {notes?}                 open a warranty claim: an Action, purpose warranty_claim,
                                             linked to the serial, its customer and its invoice. The
                                             serial goes to 'warranty'. Out of warranty the claim still
                                             opens, marked chargeable.
    serial~service  {claim_id?, notes?}      open a service: an Action, purpose serial_service,
                                             linked to the serial, the claim and the customer. More
                                             than one may exist for a unit. The serial goes to
                                             'in_service'.
    serial~resolve  {outcome, notes?}        the unit's outcome: to_customer (issued again),
                                             to_stock (available), scrapped. Each open claim and
                                             service Action on it is completed with the outcome.

The Action is the hub: a purchase, work order, cash or return made while servicing the unit is
made the ordinary way and carries the Action and the serial in refs.links (the standard shape),
so everything done for one unit totals from the serial and from the Action. Nothing here makes
those documents.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

CLAIM = 'warranty_claim'
SERVICE = 'serial_service'
PURPOSE_LABELS = {CLAIM: 'Warranty claim on a serialized unit', SERVICE: 'Service of a serialized unit'}
#: A claim is opened on a unit a customer holds.
CLAIMABLE = ('issued', 'referenced')
OUTCOMES = {'to_customer': 'issued', 'to_stock': 'available', 'scrapped': 'scrapped'}
CLOSED = ('complete', 'canceled')


def _now() -> datetime:
    return datetime.now(timezone.utc)


def in_warranty(serial, now: Optional[datetime] = None) -> bool:
    end = (serial.warranty or {}).get('dt_end') if isinstance(serial.warranty, dict) else None
    if not end:
        return False
    try:
        dt_end = datetime.fromisoformat(str(end))
    except ValueError:
        return False
    if dt_end.tzinfo is None:
        dt_end = dt_end.replace(tzinfo=timezone.utc)
    return (now or _now()) <= dt_end


def _links(serial, *extra) -> Dict[str, List[dict]]:
    """The serial and the people and documents it already names, plus any extra (bucket, record)."""
    from common.denorm_registry import link_entry
    links = {'serial': [link_entry(serial, 'serial')]}
    own = ((serial.refs or {}).get('links') or {}) if isinstance(serial.refs, dict) else {}
    for bucket in ('customer', 'invoice'):
        if own.get(bucket):
            links[bucket] = list(own[bucket])
    for bucket, record in extra:
        if record is not None:
            links.setdefault(bucket, []).append(link_entry(record, bucket))
    return links


def _on_behalf(actor, verb: str):
    """The Action a serial verb opens or completes is the verb's to write: whoever may work the
    serial works its Action (Bill: "Anyone can work on an action and serial item"), whatever their
    role's own Action rights. The command's audit Log names the person; the facts record them."""
    from apps.core.services.door import Actor
    return Actor.system(source=f'serial~{verb}')


def _who(actor):
    user = getattr(actor, 'user', None)
    return {'id': getattr(user, 'pk', None), 'email': getattr(user, 'email', '') or ''}


def _open_action(actor, serial, purpose: str, title: str, description: str, links: dict, facts: dict,
                 verb: str = ''):
    from apps.core.models.action import Action
    from apps.core.services import select_lists
    from apps.core.services.save import save_record
    if select_lists.unlisted('action', {'purpose': purpose}):
        select_lists.add_value('action', 'purpose', purpose, label=PURPOSE_LABELS[purpose])
    made = save_record(_on_behalf(actor, verb), {'purpose': purpose, 'status': 'open', 'priority': 2,
                               'action': {'en': title}, 'description': {'en': description},
                               'refs': {'links': links}}, model_key='action')
    action = Action.objects.get(pk=made.obj_id)
    _record_facts(action, {**facts, 'opened_by': _who(actor)})
    _link_serial_to(serial, action)
    return action


def _record_facts(action, facts: dict) -> None:
    """config.serial: what the command found (coverage, the claim it serves, the outcome). The
    command's to write, no person's, so no save sends it; the command's audit Log covers it."""
    from apps.core.models.action import Action
    config = dict(action.config or {})
    config['serial'] = {**(config.get('serial') or {}), **facts}
    Action.objects.filter(pk=action.pk).update(config=config)
    action.config = config


def _link_serial_to(serial, action) -> None:
    from common.denorm_registry import link_entry
    refs = dict(serial.refs) if isinstance(serial.refs, dict) else {}
    links = dict(refs.get('links') or {})
    have = [a for a in (links.get('action') or []) if a.get('id') != action.pk]
    links['action'] = have + [link_entry(action, 'action')]
    refs['links'] = links
    serial.refs = refs


def _actions_on(serial, purposes=(CLAIM, SERVICE)):
    from apps.core.models.action import Action
    return [a for a in Action.objects.filter(purpose__in=purposes).exclude(status__in=CLOSED).order_by('pk')
            if any(l.get('id') == serial.pk for l in (((a.refs or {}).get('links') or {}).get('serial') or []))]


def claim(ctx) -> Dict[str, Any]:
    """Open a warranty claim on the unit: an Action with the serial, customer and invoice linked.

    {notes?}. The unit must be with a customer (issued or referenced). Out of warranty the claim
    still opens, marked chargeable. The serial goes to 'warranty'.
    """
    from apps.core.services.door import Refused
    serial = ctx.obj
    if serial.status not in CLAIMABLE:
        raise Refused(409, 'not_with_a_customer',
                      f'A claim is opened on a unit a customer holds; this one is {serial.status}.',
                      {'status': serial.status})
    covered = in_warranty(serial)
    notes = (ctx.data or {}).get('notes', '')
    before = serial.status
    action = _open_action(
        ctx.actor, serial, CLAIM, f'Warranty claim: {serial.serial_ida}',
        ('In warranty.' if covered else 'Out of warranty: chargeable.') + (f' {notes}' if notes else ''),
        _links(serial), {'serial_id': serial.pk, 'in_warranty': covered, 'chargeable': not covered,
                         'warranty_end': (serial.warranty or {}).get('dt_end')}, verb='claim')
    serial.status = 'warranty'
    serial.save()
    serial.log_action('Warranty claim opened', doc_type='action', doc_id=action.pk, notes=notes,
                      status_before=before)
    return {'serial_id': serial.pk, 'status': serial.status, 'claim_id': action.pk,
            'in_warranty': covered, 'chargeable': not covered}


def service(ctx) -> Dict[str, Any]:
    """Open a service on the unit: an Action linked to the serial, its claim and its customer.

    {claim_id?, notes?}. With no claim named, the unit's open claim (if any) is linked. More than
    one service may be open on a unit. The serial goes to 'in_service'.
    """
    from apps.core.models.action import Action
    from apps.core.services.door import Refused
    serial = ctx.obj
    if serial.status == 'scrapped':
        raise Refused(409, 'scrapped', 'A scrapped unit is not serviced.', {'status': serial.status})
    data = ctx.data or {}
    claim_action = None
    if data.get('claim_id'):
        claim_action = Action.objects.filter(pk=data['claim_id'], purpose=CLAIM).first()
        if claim_action is None:
            raise Refused(404, 'claim_not_found', f"No warranty claim {data['claim_id']}.")
    else:
        claim_action = next(iter(_actions_on(serial, (CLAIM,))), None)
    notes = data.get('notes', '')
    before = serial.status
    action = _open_action(
        ctx.actor, serial, SERVICE, f'Service: {serial.serial_ida}', notes or 'Service of the unit.',
        _links(serial, ('action', claim_action)),
        {'serial_id': serial.pk, 'claim_id': getattr(claim_action, 'pk', None)}, verb='service')
    serial.status = 'in_service'
    serial.save()
    serial.log_action('Service opened', doc_type='action', doc_id=action.pk, notes=notes, status_before=before)
    return {'serial_id': serial.pk, 'status': serial.status, 'service_id': action.pk,
            'claim_id': getattr(claim_action, 'pk', None)}


def resolve(ctx) -> Dict[str, Any]:
    """State the unit's outcome and complete its open claim and service Actions.

    {outcome: to_customer | to_stock | scrapped, notes?}. to_customer: back with its customer
    (issued); to_stock: available, its customer and invoice links cleared; scrapped: written off.
    """
    from apps.core.services.door import Refused
    from apps.core.services.save import save_record
    serial = ctx.obj
    data = ctx.data or {}
    outcome = data.get('outcome')
    if outcome not in OUTCOMES:
        raise Refused(400, 'outcome_required', 'Say what happens to the unit: "outcome" is one of '
                      + ', '.join(OUTCOMES) + '.', {'outcomes': list(OUTCOMES)})
    notes = data.get('notes', '')
    before = serial.status
    if outcome == 'to_stock':
        serial.make_available()
    elif outcome == 'scrapped':
        serial.scrap(notes)
    else:
        serial.status = 'issued'
        serial.save()
        serial.log_action('Returned to the customer after service', notes=notes, status_before=before)
    closed = []
    for action in _actions_on(serial):
        _record_facts(action, {'outcome': outcome, 'resolved_by': _who(ctx.actor)})
        save_record(_on_behalf(ctx.actor, 'resolve'), {'status': 'complete'}, model_key='action', record_id=action.pk)
        closed.append(action.pk)
    return {'serial_id': serial.pk, 'status': serial.status, 'outcome': outcome, 'actions_completed': closed}


def register() -> None:
    from apps.core.services.verbs import register_command
    register_command('serial', 'claim', claim)
    register_command('serial', 'service', service)
    register_command('serial', 'resolve', resolve)
