"""A cost changed by hand: it stands, and it leaves a process comment on the item and an entry in the Log.

Bill, 2026-12-31, Q908: "I think the users will have a justification for by hand changes. We can add a
comments.process. Should we add a log record also so it is easier to audit such changes." Q909: "yes and put it in
this version we already have app.core.log model".

By hand is one of two things, each seen at the one place it is stored:

- a login saves the item and a cost figure on it is another figure afterwards (cost.standard, cost.last,
  cost.landed, a figure under cost.components): read before the save and compared with what is stored after it,
  at verbs.before and verbs.after, with the reading cost_log makes there (cost_log._figures: the payload's shape
  is not read, what counts is what the stored figures became);
- an inventory adjustment that names a new cost is completed (inventory_adjustment._adjust): the item's figures
  before the adjustment's line against what its stock is worth after it.

Not by hand, and nothing is written: a receipt offering its price, a receipt that ends giving a figure back, the
recalculation of the average, a migration, a package or bundle load, a clone's copy, anything our own code or a
Connection writes. An adjustment of quantity alone sets no cost.

What is written, in the transaction of the change (both or neither, and the change with them):

- one entry of the item's comments.process, stamped as every process comment is (comment_stamp.append_comment),
  in plain words: each figure, old → new, how, and the reason when one was given;
- one Log row, purpose audit, action cost_changed_by_hand, about the item (model_name item, record_id), by the
  login (user_id), at dt_created (UTC), each said once and in the Log's own fields. The same sentence is the
  row's comments.process. The figures are config.changes {path: {old, new}} and the rest config.details
  (CostChangedByHand): how, the reason, the adjustment. (Bill asked for these under metadata.issue; a Log is a
  CoreModel and has no metadata field, and giving it one is a schema migration, which he ruled out. config is the
  Log's content envelope, where every audit entry keeps its changes.)

The reason is asked for and never required (Bill: coach, do not block): `_reason` on the item's save
(ItemBehaviour.SIGNALS), the adjustment's own reason on an adjustment.

This is not cost.log (cost_log.py). That one is an alert list on the record of the costs an AGENT set, which a
person clears once the figure is checked. This one is the audit trail of every cost changed by hand, by a person
or an agent, and no one clears it: a Log row is kept three years. An agent login's change gets the Log row, and
no comment: its cost.log entry is already the note on the record.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Any, Dict, Optional

from apps.core.services import access, cost_log

ACTION = 'cost_changed_by_hand'
ITEM = 'item'
TYPED = 'typed on the item'
ADJUSTED = 'inventory adjustment'
REASON_MOST = 300
#: The most figures one comment names; a Log row holds them all.
MOST_NAMED = 6


def _is_login(actor) -> bool:
    """A person or an agent, signed in. Our own code, a Connection and a visitor change no cost by hand."""
    return getattr(actor, 'kind', None) in ('user', 'staff')


def _figures(values: Dict[str, Any]) -> Dict[str, Any]:
    """Every cost figure an item holds, as cost_log reads a save. The average is the layers' (no save sets it),
    and is the figure an adjustment of cost sets."""
    return cost_log._figures(ITEM, values, 'save')


def before(ctx) -> None:
    """Asked by verbs.before: the item's cost figures as stored, before a login's save of it. A clone's costs
    are a copy of its source's, not typed."""
    key = access.model_key(ctx.model_key) or ctx.model_key
    if key == ITEM and ctx.verb == 'save' and ctx.obj is not None and not ctx.costs_are_servers and _is_login(ctx.actor):
        ctx.cost_by_hand = _figures(ctx.was)


def after(ctx) -> None:
    """Asked by verbs.after once the save has stood. Not one of the after hooks, whose failure leaves the save
    standing: a cost changed by hand that cannot be recorded is not changed."""
    if ctx.cost_by_hand is None or ctx.obj is None or ctx.obj.pk is None:
        return
    stored = type(ctx.obj).objects.filter(pk=ctx.obj.pk).first()
    if stored is None:
        return
    changes = cost_log._changed(ctx.cost_by_hand, _figures(cost_log._values(stored)))
    if changes:
        record(ctx.actor, ctx.obj, changes, how=TYPED, reason=(ctx.data or {}).get('_reason'))


def adjusted(actor, item_before, line, reason: str) -> None:
    """An inventory adjustment's line gave the item a new cost: what the item's figures were (the item as read
    before the line moved anything) against what they are now."""
    if not _is_login(actor):
        return
    stored = type(item_before).objects.filter(pk=item_before.pk).first()
    if stored is None:
        return
    changes = cost_log._changed(_figures({'cost': item_before.cost}), _figures({'cost': stored.cost}))
    if changes:
        workorder = line.workorder
        record(actor, stored, changes, how=ADJUSTED, reason=reason,
               source={'model': 'workorder', 'id': workorder.pk, 'ida': workorder.ida or '', 'line_id': line.pk})


def _said(value) -> str:
    """A figure in a sentence: 4.5, not 4.50000; nothing when there was none."""
    if value in cost_log.EMPTY:
        return 'nothing'
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return str(value)[:40]
    return format(number.normalize(), 'f') if number.is_finite() else str(value)[:40]


def words(changes: list, how: str, reason: str, source: Optional[dict]) -> str:
    """The comment a person reads on the item."""
    named = [f'{path} {_said(old)} → {_said(new)}' for path, old, new in changes[:MOST_NAMED]]
    if len(changes) > MOST_NAMED:
        named.append(f'and {len(changes) - MOST_NAMED} more (the log lists them)')
    by = f'{how} {source["ida"] or source["id"]}' if source else how
    return f'Cost changed by hand ({by}): {", ".join(named)}.' + (f' Reason: {reason}' if reason else ' No reason was given.')


def record(actor, item, changes: list, *, how: str, reason=None, source: Optional[dict] = None) -> None:
    """Write the Log row and, for a person, the process comment. ``changes`` is [(path, old, new)]."""
    from apps.core.models.log import Log
    from apps.core.models.log_pydantic import CostChangedByHand
    from apps.core.services.comment_stamp import append_comment
    reason = ' '.join(str(reason or '').split())[:REASON_MOST]
    by_agent = cost_log._is_agent_login(actor)
    text = words(changes, how, reason, source)
    details = CostChangedByHand(ida=str(item.ida or ''), how=how, reason=reason, source=source, by_agent=by_agent)
    said = SimpleNamespace(comments={})                 # the entry's own comments.process: the same sentence, stamped
    append_comment(said, 'process', text, user=actor.user, source=ACTION)
    Log.write('audit', ACTION, user=actor.user, model_name=ITEM, record_id=item.pk, comments=said.comments,
              changes={path: {'old': cost_log._kept(old), 'new': cost_log._kept(new)} for path, old, new in changes},
              details=details.model_dump(exclude_none=True))
    if by_agent:
        return                                          # its cost.log entry is the note on the record
    held = SimpleNamespace(comments=type(item).objects.filter(pk=item.pk).values_list('comments', flat=True).first())
    append_comment(held, 'process', text, user=actor.user, source=ACTION)
    type(item).objects.filter(pk=item.pk).update(comments=held.comments)
    item.comments = held.comments


def how_to_list() -> str:
    """The list read that shows every cost changed by hand, newest first; and one item's."""
    return f'/wcapi/log/?purpose=audit&action={ACTION}&ordering=-dt_created (one item: &model_name=item&record_id=<id>)'
