"""cost.log: the running log of the costs an agent set, which the users clear (Q656, Q664, Q666).

Bill, 2026-12-25: "yes Alice can set costs, but should alert the user when she must. Users need
to fix their data." Who is told (Q664): the admins, "and there should be a cost.log anomolies".
One action per record or per day (Q666): "I think a running log the users clear."

An agent login may view and set cost in operations (access.AGENT_COST_MODELS). Each cost it sets
is an anomaly until a person has looked at it, and is written by the server to the log on the
record whose cost changed (LOG_AT): the figure, its old and new value, who, when (UTC, epoch ms
as every dt here), and why it is here. A work order line's cost is logged on its work order.

- Only a figure the agent's own payload named is logged: one the server worked out in the same
  save is not the agent's, and a list kept under cost (cost.history, the log itself) is no figure.
- The log is bounded, so it never refuses a save: a further change to the same figure by the same
  login updates its uncleared entry (``old`` stays what it was before the first of them, ``new``
  and ``dt`` are the latest, ``times`` counts them), and past MOST_ENTRIES the oldest are folded
  into one entry that says how many.
- An empty log is no key at all, so the records with uncleared entries are an ordinary list
  filter on the leaf: ?cost__log__isnull=false (config__cost_log on a BOM and a serial).
- The admins are told by ONE standing Action (verbs.open_admin_action, the mechanism a failing
  after hook uses): opened when an entry is written and none is open, so a bulk load raises one,
  and raised again after it was completed when a new entry arrives.

- No payload writes the log (hold, asked by the save door of every caller): an entry is never
  added or edited by anyone. A person whose role edits the leaf clears entries by saving the log
  without them; that is their statement that the data is fixed. An agent login clears nothing,
  whatever its role data, the role it acts as or its superuser flag.

If the entry cannot be written the save fails with it: a cost set by an agent that no one is told
of is what the ruling forbids.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from apps.core.services import access

#: The mark on the standing Action (refs.cost_log).
REFS_KEY = 'cost_log'
#: Where the log is kept on each model that holds one: (JSON field, leaf). branch.leaf cost.log
#: where the record has a cost branch; a BOM's cost is a column and a serial's is config.cost, a
#: number, so theirs is config.cost_log.
LOG_AT = {'item': ('cost', 'log'), 'inventory_layer': ('cost', 'log'), 'workorder': ('cost', 'log'),
          'bill_of_material': ('config', 'cost_log'), 'serial': ('config', 'cost_log')}
WHY = 'set by an agent'
#: The most entries a log holds; older ones fold into one (about 10 KB at most, under what one
#: save may send for a field, so a form that sends the cost back whole is not refused either).
MOST_ENTRIES = 50
PRIORITY = 3            # high (1 low … 4 critical)


def _is_agent_login(actor) -> bool:
    """A login whose contact is an agent, whatever role it acts as and whatever flags it carries:
    the alert is about who set the figure, not about what the access check let through. An agent
    login that is also ticked superuser (an older install, S2-017) reads as role superuser to the
    access check and is still an agent here."""
    return (getattr(actor, 'kind', None) in ('user', 'staff')
            and getattr(getattr(actor, 'user', None), 'role', None) == 'agent')


#: A leaf under one of these is a record of past changes, not a figure (cost.history, the log).
NOT_FIGURES = frozenset({'history', 'log', 'cost_log'})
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

    def log_changes(self, obj) -> int:
        """Log what the save changed of cost, on the record. Returns how many figures."""
        changes = _set_by_sender(self.sent, self.before, _cost_leaves(self.key, _values(obj), self.heads))
        changes += self._line_changes(obj)
        return _log(self.actor, self.key, obj, changes) if changes else 0


def watch(actor, model_key: str, obj, data: dict, snapshot: Dict[str, Any]) -> Optional[Watch]:
    """A Watch when an agent login saves a record that holds a log; None for anyone else and
    anywhere else (a line is saved in its document; a Pending is written by the stock services)."""
    key = access.model_key(model_key) or model_key
    if key not in LOG_AT or not _is_agent_login(actor):
        return None
    return Watch(actor, model_key, obj, data, snapshot)


def logged(actor, model_key: str, obj, changes: list) -> int:
    """For a command that sets a cost itself (serial~stock): the same log, when the caller is an
    agent login and a cost changed. ``changes`` is [(path, old, new)]."""
    key = access.model_key(model_key) or model_key
    changes = [(path, old, new) for path, old, new in changes if not _same(old, new)]
    if key not in LOG_AT or not changes or not _is_agent_login(actor):
        return 0
    return _log(actor, key, obj, changes)


def log_of(key: str, values: Dict[str, Any]) -> list:
    """The record's uncleared entries, from its field values ({field: value})."""
    field, leaf = LOG_AT[key]
    held = values.get(field)
    entries = held.get(leaf) if isinstance(held, dict) else None
    return list(entries) if isinstance(entries, list) else []


def hold(actor, model_key: str, obj, snapshot: Dict[str, Any]) -> None:
    """The save door's rule for the log, asked once the payload is on the record and before
    anything is stored, whatever shape the payload took (the field whole, a dotted path, a
    delete): against what was stored, the log may only have lost entries, and only to a person.
    An emptied log leaves no key, so the list filter on the leaf stays true."""
    from apps.core.services.door import Refused
    key = access.model_key(model_key) or model_key
    if key not in LOG_AT:
        return
    field, leaf = LOG_AT[key]
    held = getattr(obj, field, None)
    was, now = log_of(key, snapshot), log_of(key, {field: held})
    if actor.is_guarded and now != was:
        if any(entry not in was for entry in now):
            raise Refused(403, 'cost_log_is_the_servers',
                          f'{field}.{leaf} is the log of the costs an agent set. The server writes its '
                          f'entries; no one adds or edits one. To clear entries you have checked, save '
                          f'the log without them (an empty list clears it).', {'field': f'{field}.{leaf}'})
        if _is_agent_login(actor):
            raise Refused(403, 'cost_log_cleared_by_people',
                          f'{field}.{leaf} is cleared by the people who own the data, once they have '
                          f'checked the cost: an agent login does not clear it. Send your change without '
                          f'{field}.{leaf}, or with it as it is stored.', {'field': f'{field}.{leaf}'})
    if isinstance(held, dict) and leaf in held and not now:
        del held[leaf]


def _kept(value):
    """A figure as an entry keeps it: itself, or its first 40 characters."""
    return value if value is None or isinstance(value, (int, float, bool)) else str(value)[:40]


def _who(actor) -> str:
    user = actor.user
    name = ' '.join(p for p in (getattr(user, 'name_first', ''), getattr(user, 'name_last', '')) if p)
    return (name or getattr(user, 'email', '') or f'login #{user.pk}')[:60]


def _folded(entries: list) -> list:
    """At most MOST_ENTRIES: the oldest beyond that become one entry that counts them."""
    if len(entries) <= MOST_ENTRIES:
        return entries
    old, kept = entries[:len(entries) - MOST_ENTRIES + 1], entries[len(entries) - MOST_ENTRIES + 1:]
    return [{'dt': max(e.get('dt') or 0 for e in old), 'path': 'earlier', 'old': None, 'new': None,
             'by': old[-1].get('by'), 'by_name': old[-1].get('by_name'),
             'times': sum(int(e.get('times') or 1) for e in old),
             'why': 'earlier changes set by an agent, folded: the log holds its latest '
                    f'{MOST_ENTRIES - 1} figures'}] + kept


def _log(actor, key: str, obj, changes: list) -> int:
    """Write the changes into the record's log and see that the admins are told. The server's
    own stamp beside the save, in its transaction (as a comment's is, action_comment.add_public):
    no payload carries it and no size rule is asked of it."""
    import time
    field, leaf = LOG_AT[key]
    stored = type(obj).objects.filter(pk=obj.pk).values_list(field, flat=True).first()
    held = dict(stored) if isinstance(stored, dict) else {}
    entries = [e for e in (held.get(leaf) or []) if isinstance(e, dict)]
    now, by = int(time.time() * 1000), actor.user.pk
    for path, old, new in changes:
        earlier = next((e for e in entries if e.get('path') == path and e.get('by') == by), None)
        if earlier is not None:                      # the same figure, not yet cleared: one entry
            entries.remove(earlier)
            entry = {**earlier, 'dt': now, 'new': _kept(new), 'times': int(earlier.get('times') or 1) + 1}
        else:
            entry = {'dt': now, 'path': path, 'old': _kept(old), 'new': _kept(new), 'by': by,
                     'by_name': _who(actor), 'times': 1, 'why': WHY}
            if getattr(actor, 'acting_as', None):
                entry['acting_as'] = str(actor.acting_as)[:40]
        entries.append(entry)
    held[leaf] = _folded(entries)
    type(obj).objects.filter(pk=obj.pk).update(**{field: held})
    setattr(obj, field, held)
    _tell_admins()
    return len(changes)


def how_to_list() -> str:
    """The list filters that show the records with uncleared entries, one per model."""
    return '; '.join(f'/wcapi/{key}/?{field}__{leaf}__isnull=false' for key, (field, leaf) in sorted(LOG_AT.items()))


def _tell_admins() -> None:
    """The one standing Action: open while any entry may be uncleared. Nothing is added to it, so
    a thousand entries raise one; completed, the next entry raises it again."""
    from apps.core.models import Action
    from apps.core.services import verbs
    if Action.objects.filter(refs__has_key=REFS_KEY, is_active=True).exclude(kanban_column='Complete').exists():
        return
    verbs.open_admin_action(
        source='cost-log',
        title='Check the costs an agent set (cost.log)',
        description=('An agent may set cost in operations (Q656). Each cost one sets is written to the '
                     "record's cost.log: the figure, old and new value, who and when. Entries are waiting "
                     f'to be checked. List the records that have them: {how_to_list()}. On each, check '
                     'the figure against your own records, correct the cost if it is wrong, and clear the '
                     'entries you have dealt with (save the log without them). Complete this action when '
                     'none are left; it is raised again when an agent next sets a cost.'),
        priority=PRIORITY,
        refs={REFS_KEY: {'standing': True}})


#: The one thing the login an alert reports may do to it: say something (action~comment only adds).
MAY_SAY = frozenset({'comment'})


def _mark(refs) -> dict:
    mark = refs.get(REFS_KEY) if isinstance(refs, dict) else None
    return mark if isinstance(mark, dict) else {}


def keep(ctx) -> None:
    """The action door's rule for the standing Action, asked before every verb on an action
    (save, delete, each command: ActionBehaviour.hook), by what the action is: it is not changed,
    closed, unassigned, deactivated or deleted by a login whose cost is logged
    (_is_agent_login, the one test of that). Such a login may add a comment, which only adds.
    Everyone else works it as any action.

    The mark itself (refs.cost_log) is no leaf of the action, so no role's edit list holds it
    and the save door drops it from any payload: only the server writes it
    (tests/test_agent_cost_log.py holds that)."""
    from apps.core.services.door import Refused
    actor = ctx.actor
    if not actor.is_guarded or ctx.verb in MAY_SAY:
        return
    stored = ctx.was.get('refs') if ctx.verb == 'save' else getattr(ctx.obj, 'refs', None)
    if _mark(stored) and _is_agent_login(actor):
        raise Refused(403, 'cost_log_action_is_the_admins',
                      'This action tells the admins that costs set by an agent login are waiting in '
                      'cost.log. It is theirs to work and complete. You may add a comment to it '
                      '(action~comment) to say why a cost was set.',
                      {'action_id': getattr(ctx.obj, 'pk', None), 'may': sorted(MAY_SAY)})
