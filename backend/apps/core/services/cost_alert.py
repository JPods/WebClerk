"""An agent's cost is raised to the people who own the data (Q656).

Bill, 2026-12-25: "yes Alice can set costs, but should alert the user when she must. Users need
to fix their data." An agent login may view and set cost in operations (access.AGENT_COST_MODELS:
item, inventory layer, work order and its lines, bill of material, serial). Each time one does,
through the save door, an Action is opened for the admins: the record, each cost with its old and
new value, and who set it. It is the mechanism a failing after hook uses (verbs.open_admin_action),
not a second one. While a record's action is open, a further change is added to it.

Only a figure the agent's own payload named is reported, with its old and new value: a figure the
server worked out in the same save is not the agent's, and a list kept under cost (an item's
cost.history) is not a figure. Each entry is this change alone: when (UTC), who, the record, the
figures. An action that is full, complete, inactive or unassigned takes no more: the next change
opens a new one, so the state or size of an alert never refuses the agent's save and never hides
a later change. If the action cannot be written at all the save fails with it: a cost set by an
agent and told to no one is what the ruling forbids.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from apps.core.services import access

REFS_KEY = 'cost_alert'
PRIORITY = 3            # high (1 low … 4 critical)


def _is_agent_login(actor) -> bool:
    """A login whose contact is an agent, whatever role it acts as and whatever flags it carries:
    the alert is about who set the figure, not about what the access check let through. An agent
    login that is also ticked superuser (an older install, S2-017) reads as role superuser to the
    access check and is still an agent here."""
    return (getattr(actor, 'kind', None) in ('user', 'staff')
            and getattr(getattr(actor, 'user', None), 'role', None) == 'agent')


#: A leaf under one of these is a record of past changes, not a figure (item cost.history).
NOT_FIGURES = frozenset({'history'})
EMPTY = (None, '', {}, [])


def _cost_leaves(key: str, values: Dict[str, Any], heads) -> Dict[str, Any]:
    """{dotted path: value} for each cost figure under the top-level fields in ``heads``: single
    values only. A list (cost.history, cost.components) is not one figure and is left out."""
    out: Dict[str, Any] = {}

    def walk(path: str, value) -> None:
        if isinstance(value, dict) and value:
            for name, inner in value.items():
                if name not in NOT_FIGURES:
                    walk(f'{path}.{name}', inner)
        elif not isinstance(value, list) and access.figure_kind(path, key) == 'cost':
            out[path] = value

    for name in heads:
        if name in values and name not in NOT_FIGURES:
            walk(name, values[name])
    return out


def _nested(payload: dict) -> dict:
    """A payload with its dotted keys opened ('cost.standard': 5 is {'cost': {'standard': 5}})."""
    out: Dict[str, Any] = {}
    for key, value in (payload or {}).items():
        parts = str(key).split('.')
        node = out
        for part in parts[:-1]:
            if not isinstance(node.get(part), dict):
                node[part] = {}
            node = node[part]
        node[parts[-1]] = value
    return out


def _empty(value) -> bool:
    if value in EMPTY:
        return True
    try:
        return float(value) == 0
    except (TypeError, ValueError):
        return False


def _same(a, b) -> bool:
    """Nothing, an empty value and zero are one: nothing → 0 is no change of cost."""
    if _empty(a) and _empty(b):
        return True
    try:
        return abs(float(a) - float(b)) < 1e-9
    except (TypeError, ValueError):
        return a == b


def _set_by_sender(sent: Dict[str, Any], old: Dict[str, Any], new: Dict[str, Any]) -> list:
    """[(path, old, new)] for the figures the payload itself named and the save changed. A figure
    sent empty that the server then filled (a new line priced from its item) is the server's."""
    return [(path, old.get(path), value) for path, value in sorted(new.items())
            if path in sent and not _same(old.get(path), value)
            and not (_empty(sent[path]) and not _empty(value))]


def _values(obj) -> Dict[str, Any]:
    return {f.name: getattr(obj, f.attname, None) for f in obj._meta.concrete_fields}


def _line_model(model_key: str):
    from apps.core.constants.model_registry import get_model
    from apps.core.services.save_line_processing import HEADER_MODELS, LINE_MODEL_MAP, _normalize_model_key
    norm = _normalize_model_key(model_key)
    if norm not in HEADER_MODELS or f'{norm}_line' not in access.AGENT_COST_MODELS:
        return None, None, None
    name, fk = LINE_MODEL_MAP[norm]
    return get_model(name.lower()), f'{fk}_id', f'{norm}_line'


class Watch:
    """What an agent's save may change of cost, read before the save and compared after it."""

    def __init__(self, actor, model_key: str, obj, data: dict, snapshot: Dict[str, Any]):
        self.actor, self.key = actor, access.model_key(model_key) or model_key
        sent = _nested({k: v for k, v in (data or {}).items() if k != 'lines'})
        self.heads = set(sent)
        self.sent = _cost_leaves(self.key, sent, self.heads)
        self.before = _cost_leaves(self.key, snapshot, self.heads)
        self.line_model, self.line_fk, self.line_key = _line_model(self.key)
        self.lines_before: Dict[int, Dict[str, Any]] = {}
        lines = data.get('lines') if isinstance(data.get('lines'), list) else []
        self.sent_lines = [line for line in lines if isinstance(line, dict)]
        if self.line_model and self.sent_lines and obj.pk:
            self.lines_before = {line.pk: _values(line)
                                 for line in self.line_model.objects.filter(**{self.line_fk: obj.pk})}

    def _line_changes(self, obj) -> list:
        from apps.core.services.save_line_processing import _is_new_line
        if not (self.line_model and self.sent_lines):
            return []
        named: Dict[int, dict] = {}                  # a saved line's id -> what its payload sent
        new_sent: Dict[str, Any] = {}                # what the payloads of new lines sent, together
        for line in self.sent_lines:
            sent = _nested({k: v for k, v in line.items() if k != 'id'})
            if _is_new_line(line.get('id')):
                new_sent.update(_cost_leaves(self.line_key, sent, set(sent)))
            else:
                try:
                    named[int(line['id'])] = _cost_leaves(self.line_key, sent, set(sent))
                except (TypeError, ValueError):
                    continue
        changes = []
        for line in self.line_model.objects.filter(**{self.line_fk: obj.pk}).order_by('line_number', 'pk'):
            was = self.lines_before.get(line.pk)
            sent = named.get(line.pk, {}) if was is not None else new_sent
            heads = {path.split('.', 1)[0] for path in sent}
            found = _set_by_sender(sent, _cost_leaves(self.line_key, was or {}, heads),
                                   _cost_leaves(self.line_key, _values(line), heads))
            label = f'line {line.line_number or line.pk}'
            changes += [(f'{label} {path}', old, new) for path, old, new in found]
        return changes

    def raise_changes(self, obj) -> Optional[int]:
        """Open (or add to) the record's action when the save changed a cost. Returns its id."""
        changes = _set_by_sender(self.sent, self.before, _cost_leaves(self.key, _values(obj), self.heads))
        changes += self._line_changes(obj)
        if not changes:
            return None
        return _open(self.actor, self.key, obj, changes)


def watch(actor, model_key: str, obj, data: dict, snapshot: Dict[str, Any]) -> Optional[Watch]:
    """A Watch when an agent login saves a record on which it may set cost; None for anyone else
    and anywhere else (a Pending is written by the stock services, never typed)."""
    key = access.model_key(model_key) or model_key
    if key not in access.AGENT_COST_MODELS or key == 'pending' or not _is_agent_login(actor):
        return None
    return Watch(actor, model_key, obj, data, snapshot)


def told_of(actor, model_key: str, obj, changes: list) -> Optional[int]:
    """For a command that sets a cost itself (serial~stock): the same action, when the caller is
    an agent login and a cost changed. ``changes`` is [(path, old, new)]."""
    key = access.model_key(model_key) or model_key
    changes = [(path, old, new) for path, old, new in changes if not _same(old, new)]
    if key not in access.AGENT_COST_MODELS or not changes or not _is_agent_login(actor):
        return None
    return _open(actor, key, obj, changes)


#: The one thing the login an alert reports may do to it: say something (action~comment only adds).
MAY_SAY = frozenset({'comment'})


def _mark(refs) -> dict:
    mark = refs.get(REFS_KEY) if isinstance(refs, dict) else None
    return mark if isinstance(mark, dict) else {}


def keep(ctx) -> None:
    """The action door's rule for a cost alert, asked before every verb on an action (save,
    delete, each command: ActionBehaviour.hook), by what the action is: an alert is not changed,
    closed, unassigned, deactivated or deleted by a login whose cost it reports (its ``by``), nor
    by any login whose cost is alerted (_is_agent_login, the one test of that). Such a login may
    add a comment, which only adds. Everyone else works the alert as any action: it is theirs to
    check and complete.

    The mark itself (refs.cost_alert) is no leaf of the action, so no role's edit list holds it
    and the save door drops it from any payload: only the server writes it
    (tests/test_agent_cost_alert.py holds that)."""
    from apps.core.services.door import Refused
    actor = ctx.actor
    if not actor.is_guarded or ctx.verb in MAY_SAY:
        return
    stored = ctx.was.get('refs') if ctx.verb == 'save' else getattr(ctx.obj, 'refs', None)
    mark = _mark(stored)
    if mark and (_is_agent_login(actor) or actor.user_id in (mark.get('by') or [])):
        raise Refused(403, 'cost_alert_is_the_admins',
                      f'This action tells the admins of a cost set on {mark.get("model")} '
                      f'#{mark.get("record_id")} by an agent login. It is theirs to check, change and '
                      f'complete. You may add a comment to it (action~comment) to say why the cost was set.',
                      {'action_id': getattr(ctx.obj, 'pk', None), 'may': sorted(MAY_SAY)})


def _shown(value) -> str:
    return 'nothing' if value in EMPTY else str(value)[:40]


def _who(actor) -> str:
    user = actor.user
    name = ' '.join(p for p in (getattr(user, 'name_first', ''), getattr(user, 'name_last', '')) if p)
    said = f'{name or getattr(user, "email", "") or "agent"} (agent login #{user.pk})'
    return said + (f', acting as {actor.acting_as}' if getattr(actor, 'acting_as', None) else '')


#: The most figures one save's entry lists (the rest are counted), and the most text one action
#: holds before the next change opens a new one. Both far under what one save may send for a
#: field (common.models.MAX_SAVE_FIELD_SIZE): an alert never grows until its own save is refused.
MOST_LINES = 30
MOST_TEXT = 4000


def _entry(actor, label: str, changes: list) -> str:
    """This change and nothing else: when (UTC), who, the record, each figure old → new."""
    from datetime import datetime, timezone
    when = datetime.now(tz=timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    lines = [f'  {path}: {_shown(old)} → {_shown(new)}' for path, old, new in changes[:MOST_LINES]]
    if len(changes) > MOST_LINES:
        lines.append(f'  and {len(changes) - MOST_LINES} more cost figures on this record')
    return f'{when}: {_who(actor)} set cost on {label}:\n' + '\n'.join(lines)


def _takes_more(action) -> bool:
    """May a further change be added to this action: it is still in front of someone (active,
    not complete, assigned), and has room. Otherwise the change opens a new one, so no state an
    alert is left in makes a later change go unseen or refuses the agent's save."""
    text = (action.description or {}).get('en', '') if isinstance(action.description, dict) else ''
    return bool(action.is_active and action.kanban_column != 'Complete' and action.assigned_to
                and len(text) <= MOST_TEXT)


def _open(actor, key: str, obj, changes: list) -> int:
    from apps.core.models import Action
    from apps.core.services import verbs
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    label = f'{key} {getattr(obj, "ida", "") or ""} (#{obj.pk})'.replace('  ', ' ')
    said = _entry(actor, label, changes)
    latest = (Action.objects.filter(**{f'refs__{REFS_KEY}__model': key, f'refs__{REFS_KEY}__record_id': obj.pk})
              .order_by('-pk').first())
    if latest is not None and _takes_more(latest):
        mark = dict((latest.refs or {}).get(REFS_KEY) or {})
        mark['by'] = sorted({*(mark.get('by') or []), actor.user.pk})
        save_record(Actor.system(source='cost-alert'),
                    {'description': {'en': f'{latest.description["en"]}\n\n{said}'}, 'refs': {REFS_KEY: mark}},
                    model_key='action', record_id=latest.pk, expected_version=latest.version)
        return latest.pk
    return verbs.open_admin_action(
        source='cost-alert',
        title=f'Check the cost an agent set: {label}',
        description=(f'An agent may set cost in operations (Q656). Check each figure against your own '
                     f'records and correct the {key} if it is wrong, then complete this action. Further '
                     f'changes by an agent are added here while it is open.\n\n{said}'),
        priority=PRIORITY,
        refs={REFS_KEY: {'model': key, 'record_id': obj.pk, 'by': [actor.user.pk]},
              'links': {key: [{'id': obj.pk}]}})
