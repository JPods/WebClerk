"""A serial's claim and service are Actions (Bill, 2026-11-29): "This will be one or more action
records. That action record many trigger purchases, workorder, cash, return (negative invoice)...
But the primary serial management is an action. ... Anyone can work on an action and serial item.
It is mostly an operation task."

    serial~claim    {notes?}                 open a warranty claim: an Action, purpose warranty-claim,
                                             linked to the serial, its customer and its invoice. The
                                             serial goes to 'warranty'. Out of warranty the claim still
                                             opens, marked chargeable.
    serial~service  {notes?}                 the unit goes into service. One Action carries a unit's
                                             problem (Bill, 2026-12-01: "should be only one at this
                                             time"): with an Action open on the unit the service is
                                             recorded on it; with none, one is opened, purpose
                                             serial_service. The serial goes to 'in-service'.
    serial~resolve  {outcome, notes?}        the unit's outcome: to-customer (issued again),
                                             to-stock (available), scrapped. Each open claim and
                                             service Action on it is completed with the outcome.

The Action is the hub: a purchase, work order, cash or return made while servicing the unit is
made the ordinary way and carries the Action and the serial in refs.links (the standard shape),
so everything done for one unit totals from the serial and from the Action. Nothing here makes
those documents.

Each event is also one entry in the Action's comments.public (Bill, 2026-12-01: "As events take
place, they are recorded in the action record.comments.public. This is appended to, not
edited"): that is what the customer and the person the unit is placed with read. What staff note
stays in comments.process and config.serial.

serial~claim is also the assignee's: the person a unit is placed with opens a claim on their own
unit from their account. Every other command here is staff's.

One open Action per unit. serial~claim on a unit that already has one is refused and names it.
The Action links the serial, its customer, its contact (the person the customer placed the unit
with) and its invoice. It is assigned to the employee who opened it and, when named, a contact
at the customer: {customer_contact_id?} on claim and service.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

CLAIM = 'warranty-claim'
SERVICE = 'serial-service'
PURPOSE_LABELS = {CLAIM: 'Warranty claim on a serialized unit', SERVICE: 'Service of a serialized unit'}
#: A claim is opened on a unit a customer holds.
CLAIMABLE = ('issued', 'referenced')
OUTCOMES = {'to-customer': 'issued', 'to-stock': 'available', 'scrapped': 'scrapped'}
#: What the customer and the assignee read when the unit's outcome is stated.
PUBLIC_OUTCOME = {'to-customer': 'Resolved. The unit is back with the customer.',
                  'to-stock': 'Resolved. The unit was taken back.',
                  'scrapped': 'Resolved. The unit was taken out of use.'}
CLOSED = ('complete', 'canceled')


def _now() -> datetime:
    return datetime.now(timezone.utc)


def in_warranty(serial, now: Optional[datetime] = None) -> bool:
    dt_end = _warranty_end(serial)
    return dt_end is not None and (now or _now()) <= dt_end


def _warranty_end(serial) -> Optional[datetime]:
    """warranty.dt_end as a time, or None: a text, or the epoch ms serial_ops stored."""
    end = (serial.warranty or {}).get('dt_end') if isinstance(serial.warranty, dict) else None
    if not end:
        return None
    try:
        dt_end = (datetime.fromtimestamp(end / 1000, timezone.utc) if type(end) in (int, float)
                  else datetime.fromisoformat(str(end)))
    except (ValueError, OverflowError, OSError):
        return None
    return dt_end if dt_end.tzinfo else dt_end.replace(tzinfo=timezone.utc)


def _links(serial, *extra) -> Dict[str, List[dict]]:
    """The serial and the people and documents it already names, plus any extra (bucket, record)."""
    from common.denorm_registry import link_entry
    links = {'serial': [link_entry(serial, 'serial')]}
    own = ((serial.refs or {}).get('links') or {}) if isinstance(serial.refs, dict) else {}
    for bucket in ('customer', 'contact', 'invoice'):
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


def _roster(actor, customer_contact_id=None) -> List[dict]:
    """The employee acting (responsible, first), then the customer's contact when one is named."""
    roster = []
    user = getattr(actor, 'user', None)
    if getattr(user, 'pk', None):
        roster.append({'id': user.pk})
    if customer_contact_id and int(customer_contact_id) != getattr(user, 'pk', None):
        roster.append({'id': int(customer_contact_id)})
    return roster


def _open_action(actor, serial, purpose: str, title: str, description: str, links: dict, facts: dict,
                 verb: str = '', customer_contact_id=None):
    from apps.core.models.action import Action
    from apps.core.services import select_lists
    from apps.core.services.save import save_record
    if select_lists.unlisted('action', {'purpose': purpose}):
        select_lists.add_value('action', 'purpose', purpose, label=PURPOSE_LABELS[purpose])
    made = save_record(_on_behalf(actor, verb), {'purpose': purpose, 'status': 'open', 'priority': 2,
                               'action': {'en': title}, 'description': {'en': description},
                               'assigned_to': _roster(actor, customer_contact_id),
                               'refs': {'links': links}}, model_key='action')
    action = Action.objects.get(pk=made.obj_id)
    _record_facts(action, {**facts, 'opened_by': _who(actor)})
    _link_serial_to(serial, action)
    return action


def _check_facts(facts: dict) -> None:
    """Refuse what the Action's schema does not declare: stored, it would stop every later save of the config."""
    from pydantic import ValidationError
    from apps.core.models.action_pydantic import ActionSerial
    from apps.core.services.door import Refused
    try:
        ActionSerial.model_validate(facts)
    except ValidationError as e:
        wrong = {'.'.join(str(p) for p in error['loc']): error['msg'] for error in e.errors()}
        raise Refused(400, 'serial_facts_invalid', "Nothing was recorded. Correct these and send it again: "
                      + '; '.join(f'{name}: {why}' for name, why in wrong.items()) + '.', wrong) from e


def _notes(data) -> str:
    """The notes a person sent with the command; none is ''."""
    from apps.core.services.door import Refused
    notes = (data or {}).get('notes')
    if notes is None:
        return ''
    if not isinstance(notes, str):
        raise Refused(400, 'notes_not_text', 'Send notes as one text, or leave them out.', {'field': 'notes'})
    return notes


def _record_facts(action, facts: dict) -> None:
    """config.serial: what the command found (coverage, the claim it serves, the outcome). The
    command's to write, no person's, so no save sends it; the command's audit Log covers it."""
    from apps.core.models.action import Action
    _check_facts(facts)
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


def _public(action, text: str, actor) -> None:
    from apps.core.services.action_comment import add_public
    add_public(action, text, user=getattr(actor, 'user', None), source='serial')


def _actions_on(serial, purposes=(CLAIM, SERVICE)):
    from apps.core.models.action import Action
    return [a for a in Action.objects.filter(purpose__in=purposes).exclude(status__in=CLOSED).order_by('pk')
            if any(l.get('id') == serial.pk for l in (((a.refs or {}).get('links') or {}).get('serial') or []))]


def claim(ctx) -> Dict[str, Any]:
    """Open a warranty claim on the unit: an Action with the serial, customer and invoice linked.

    {notes?}. The unit must be with a customer (issued or referenced). Out of warranty the claim
    still opens, marked chargeable. The serial goes to 'warranty'.
    """
    from apps.core.services import access
    from apps.core.services.door import Refused
    serial = ctx.obj
    by_assignee = access.is_portal(ctx.actor)
    if by_assignee:
        # Admitted past the role gate, so the command checks the unit is placed with them.
        from apps.core.services.record_serialize import visible_queryset
        if ctx.actor.role != 'assignee' or not visible_queryset('serial', actor=ctx.actor)[1].filter(pk=serial.pk).exists():
            raise Refused(404, 'not_found', 'Record not found', 'Record not found')
    have = next(iter(_actions_on(serial)), None)
    if have is not None:
        raise Refused(409, 'action_open',
                      f'Action {have.pk} is already open on unit {serial.serial_ida}. One Action carries a '
                      f"unit's problem: work it there, or resolve it first.", {'action_id': have.pk})
    if serial.status not in CLAIMABLE:
        raise Refused(409, 'not_with_a_customer',
                      f'A claim is opened on a unit a customer holds; this one is {serial.status}.',
                      {'status': serial.status})
    covered, end = in_warranty(serial), _warranty_end(serial)
    notes = _notes(ctx.data)
    if by_assignee:
        notes = notes.strip()[:900]   # their words go into one public entry
    before = serial.status
    action = _open_action(
        ctx.actor, serial, CLAIM, f'Warranty claim: {serial.serial_ida}',
        ('In warranty.' if covered else 'Out of warranty: chargeable.') + (f' {notes}' if notes else ''),
        _links(serial), {'serial_id': serial.pk, 'in_warranty': covered, 'chargeable': not covered,
                         'warranty_end': end.isoformat() if end else None}, verb='claim',
        customer_contact_id=None if by_assignee else (ctx.data or {}).get('customer_contact_id'))
    # The claimant's own words are public; what staff note when they open a claim is not.
    _public(action, 'Claim opened.' + (f' {notes}' if notes and by_assignee else ''), ctx.actor)
    serial.status = 'warranty'
    serial.save()
    serial.log_action('Warranty claim opened', doc_type='action', doc_id=action.pk, notes=notes,
                      status_before=before)
    return {'serial_id': serial.pk, 'status': serial.status, 'claim_id': action.pk,
            'in_warranty': covered, 'chargeable': not covered}


def service(ctx) -> Dict[str, Any]:
    """The unit goes into service, on the one Action that carries its problem.

    {notes?, customer_contact_id?}. With an Action open on the unit (its claim), the service is
    recorded on that Action. With none, one is opened. The serial goes to 'in-service'.
    """
    from apps.core.services.comment_stamp import append_comment
    from apps.core.services.door import Refused
    from apps.core.models.action import Action
    serial = ctx.obj
    if serial.status == 'scrapped':
        raise Refused(409, 'scrapped', 'A scrapped unit is not serviced.', {'status': serial.status})
    data = ctx.data or {}
    notes = _notes(data)
    before = serial.status
    action = next(iter(_actions_on(serial)), None)
    opened = action is None
    if opened:
        action = _open_action(
            ctx.actor, serial, SERVICE, f'Service: {serial.serial_ida}', notes or 'Service of the unit.',
            _links(serial), {'serial_id': serial.pk, 'service': {'by': _who(ctx.actor), 'notes': notes}},
            verb='service', customer_contact_id=data.get('customer_contact_id'))
    else:
        _record_facts(action, {'service': {'by': _who(ctx.actor), 'notes': notes,
                                           'dt': _now().strftime('%Y-%m-%dT%H:%M:%SZ')}})
        append_comment(action, 'process', 'Unit in service.' + (f' {notes}' if notes else ''),
                       user=getattr(ctx.actor, 'user', None), source='serial~service')
        Action.objects.filter(pk=action.pk).update(comments=action.comments)
    _public(action, 'The unit is in service.', ctx.actor)
    # On the board the unit's Action is in work.
    Action.objects.filter(pk=action.pk).update(kanban_column='InProcess')
    serial.status = 'in-service'
    serial.save()
    serial.log_action('In service', doc_type='action', doc_id=action.pk, notes=notes, status_before=before)
    return {'serial_id': serial.pk, 'status': serial.status, 'action_id': action.pk, 'opened': opened}


def resolve(ctx) -> Dict[str, Any]:
    """State the unit's outcome and complete its open claim and service Actions.

    {outcome: to-customer | to-stock | scrapped, notes?}. to-customer: back with its customer
    (issued); to-stock: available, its customer and invoice links cleared; scrapped: written off.
    """
    from apps.core.services.door import Refused
    from apps.core.services.save import save_record
    serial = ctx.obj
    data = ctx.data or {}
    outcome = data.get('outcome')
    if outcome not in OUTCOMES:
        raise Refused(400, 'outcome_required', 'Say what happens to the unit: "outcome" is one of '
                      + ', '.join(OUTCOMES) + '.', {'outcomes': list(OUTCOMES)})
    notes = _notes(data)
    before = serial.status
    if outcome == 'to-stock':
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
        _public(action, PUBLIC_OUTCOME[outcome], ctx.actor)
        save_record(_on_behalf(ctx.actor, 'resolve'), {'status': 'complete', 'kanban_column': 'Complete'},
                    model_key='action', record_id=action.pk)
        closed.append(action.pk)
    return {'serial_id': serial.pk, 'status': serial.status, 'outcome': outcome, 'actions_completed': closed}


def register() -> None:
    from apps.core.services.verbs import register_command
    opened = ('action', 'contact', 'customer', 'invoice')     # the claim's Action, and who and what it links
    register_command('serial', 'claim', claim, admit=lambda actor: actor.role == 'assignee',
                     says=('serial_id', 'claim_id', 'in_warranty', 'chargeable'), posts=opened)
    register_command('serial', 'service', service, says=('serial_id', 'action_id', 'opened'), posts=opened)
    register_command('serial', 'resolve', resolve, says=('serial_id', 'outcome', 'actions_completed'), posts=opened)
