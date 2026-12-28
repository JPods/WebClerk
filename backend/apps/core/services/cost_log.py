"""cost.log: the running log of the costs an agent set, which the users clear (Q656, Q664, Q666).

Bill, 2026-12-25: "yes Alice can set costs, but should alert the user when she must. Users need
to fix their data." Who is told (Q664): the admins, "and there should be a cost.log anomolies".
One action per record or per day (Q666): "I think a running log the users clear."

An agent login may view and set cost in operations (access.AGENT_COST_MODELS). Each cost it sets
is an anomaly until a person has looked at it, and is written by the server to the log on the
record whose cost changed (LOG_AT): the figure, its old and new value, who, when (UTC, epoch ms
as every dt here), and why it is here. A work order line's cost is logged on its work order.

- What is logged is what the stored figures became: every cost figure on the record and its
  lines is read before the verb and compared after it, at verbs.before and verbs.after, which
  every save and every command passes. The payload's shape is not read. A figure the server
  works out itself (totals, a new line filled at its item's cost) is not the agent's, and a list
  kept under cost (cost.history, the log itself) is no figure.
- The log is bounded, so it never refuses a save, and nothing an agent does later drops or
  hides an uncleared entry: a further change to the same figure by the same login updates its
  entry (``old`` stays what it was before the first of them, ``new`` and ``dt`` are the latest,
  ``times`` counts them, ``low`` and ``high`` keep the least and most it was set to), and when
  MOST_ENTRIES figures are held they stay and further figures are counted in one 'more' entry.
- An empty log is no key at all, so the records with uncleared entries are an ordinary list
  filter on the leaf: ?cost__log__isnull=false (config__cost_log on a BOM and a serial).
- The admins are told by ONE standing Action (verbs.open_admin_action, the mechanism a failing
  after hook uses): opened when an entry is written and none is open, so a bulk load raises one,
  and raised again after it was completed or canceled when a new entry arrives.

- Whichever record the agent saved (final review 3): a cost on an item, a stock layer, a work
  order, a BOM or a serial that changes because of an agent login's act is logged on the record
  that holds it, from what was stored before against what is stored after. An agent's receipt
  line values a layer and moves the item's average through the Pending applier; an agent's
  order line cost is copied into a work order it spawns. Neither names a record that holds a
  log, so ``Act`` reads each such record when it is first written during the act (pre_save, and
  recalc_average_cost's update) and ``settle`` compares at the end of the outermost verb. A
  record made in the act is measured against the figure it would hold had nobody set one (a
  new line: filled_cost; a layer or a serial: the item's cost; a BOM line: its component's), and
  an item is logged when the act valued its stock at another figure. A sale by an agent, which
  moves the average by using layers up, sets no cost and logs nothing.

- No payload writes the log (hold, asked by the save door of every caller): an entry is never
  added or edited by anyone. A person whose role edits the leaf clears entries by saving the log
  without them; that is their statement that the data is fixed. An agent login clears nothing,
  whatever its role data, the role it acts as or its superuser flag; nor does a Connection or
  any other caller that is not a person.

If the entry cannot be written the save fails with it: a cost set by an agent that no one is told
of is what the ruling forbids.
"""
from __future__ import annotations

import contextvars
import functools
from contextlib import contextmanager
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
#: The most figures a log holds; further ones are counted in one 'more' entry (about 12 KB at
#: most, under what one save may send for a field, so a form that sends the cost back whole is
#: not refused either).
MOST_ENTRIES = 50
PRIORITY = 3            # high (1 low … 4 critical)


def _is_agent_login(actor) -> bool:
    """A login whose contact is an agent, whatever role it acts as and whatever flags it carries:
    the alert is about who set the figure, not about what the access check let through. An agent
    login that is also ticked superuser (an older install, S2-017) reads as role superuser to the
    access check and is still an agent here."""
    return (getattr(actor, 'kind', None) in ('user', 'staff')
            and getattr(getattr(actor, 'user', None), 'role', None) == 'agent')


def _is_person(actor) -> bool:
    """A signed-in login that is not an agent's: who clears the log (Q666: "the users clear"). A
    Connection, a visitor or an agent login is not one, whatever its role data lets it edit."""
    return getattr(actor, 'kind', None) in ('user', 'staff') and not _is_agent_login(actor)


#: A leaf under one of these is a record of past changes, not a figure (cost.history, the log).
NOT_FIGURES = frozenset({'history', 'log', 'cost_log'})
EMPTY = (None, '', {}, [])


#: Figures the server works out and writes itself, in a save and in a command alike: a document's
#: and a line's totals (the totals engine), what a stock event recorded, the tax worked from a
#: rate, a header's sums of its lines, a line's unit in the base currency. No payload sets these
#: (save._results_are_computed; the engines overwrite them), so a change in one is not the
#: agent's figure; the figure it was worked from is logged.
SERVERS_HEADS = frozenset({'totals', 'events'})
SERVERS_LEAVES = frozenset({'cost.total', 'cost.tax', 'cost.unit_base', 'cost.amount', 'tax.cost'})
#: Leaves under a cost branch that say how a figure is kept or taxed and are no amount.
NOT_AMOUNTS = frozenset({'precision', 'is_fixed', 'currency', 'basis', 'tax_code', 'tax_code_id', 'tax_lookup_id'})
#: In a command, also what the stock services keep on an item: a command carries no item cost.
SERVERS_IN_A_COMMAND = {'item': frozenset({'cost.avg', 'cost.last', 'cost.landed'})}
#: Verbs that set no cost of the caller's: a new record is the server's defaults, a deleted one is gone.
NOT_WATCHED = frozenset({'new', 'delete', 'get'})


def _servers(path: str, key: str, verb: str) -> bool:
    return (path.split('.', 1)[0] in SERVERS_HEADS or path in SERVERS_LEAVES
            or path.rsplit('.', 1)[-1].startswith('line_sum') or path.rsplit('.', 1)[-1] in NOT_AMOUNTS
            or (verb != 'save' and path in SERVERS_IN_A_COMMAND.get(key, ())))


def _figures(key: str, values: Dict[str, Any], verb: str = 'save') -> Dict[str, Any]:
    """{dotted path: value} for every cost figure a record holds, from its stored field values:
    single values only (a list, cost.history or the log itself, is a record of changes and not a
    figure), less what the server works out itself."""
    out: Dict[str, Any] = {}

    def walk(path: str, value) -> None:
        if isinstance(value, dict):
            for name, inner in value.items():
                if name not in NOT_FIGURES:
                    walk(f'{path}.{name}', inner)
        elif (not isinstance(value, list) and access.figure_kind(path, key) in ('cost', 'freight')
              and not _servers(path, key, verb)):
            out[path] = value

    for name, value in values.items():
        if name not in NOT_FIGURES:
            walk(name, value)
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


def _changed(old: Dict[str, Any], new: Dict[str, Any]) -> list:
    """[(path, old, new)] for each figure whose stored value differs, one that is gone included."""
    return [(path, old.get(path), new.get(path)) for path in sorted({*old, *new})
            if not _same(old.get(path), new.get(path))]


def _values(obj) -> Dict[str, Any]:
    import copy
    return {f.name: copy.deepcopy(getattr(obj, f.attname, None)) for f in obj._meta.concrete_fields}


def _line_model(model_key: str):
    from apps.core.constants.model_registry import get_model
    from apps.core.services.save_line_processing import HEADER_MODELS, LINE_MODEL_MAP, _normalize_model_key
    norm = _normalize_model_key(model_key)
    if norm not in HEADER_MODELS or f'{norm}_line' not in access.AGENT_COST_MODELS:
        return None, None, None
    name, fk = LINE_MODEL_MAP[norm]
    return get_model(name.lower()), f'{fk}_id', f'{norm}_line'


def _filled(line) -> Dict[str, Any]:
    """What a new line holds of cost when nobody set one: the figure the save fills
    (save_line_processing.filled_cost, the one function). A new line at that figure, typed or
    filled, is no anomaly; one at another figure is."""
    from apps.core.services.save_line_processing import filled_cost
    return {f'cost.{key}': figure for key, figure in (filled_cost(line) or {}).items()}


class Watch:
    """Every cost figure stored on a record and its lines, read before a verb and compared with
    what is stored after it. The payload is not read: whatever form it took (the field whole, a
    dotted path, the door's operation form, a line named by id or uuid) and whatever the command,
    what counts is what the stored figures became."""

    def __init__(self, ctx):
        self.actor, self.verb = ctx.actor, ctx.verb
        self.key = access.model_key(ctx.model_key) or ctx.model_key
        obj = ctx.obj
        self.before = _figures(self.key, ctx.was if ctx.verb == 'save' else _values(obj), self.verb)
        self.line_model, self.line_fk, self.line_key = _line_model(self.key)
        self.lines_before: Dict[int, Dict[str, Any]] = {}
        if self.line_model and obj.pk:
            self.lines_before = {line.pk: _figures(self.line_key, _values(line), self.verb)
                                 for line in self.line_model.objects.filter(**{self.line_fk: obj.pk})}

    def _line_changes(self, obj) -> list:
        if not self.line_model:
            return []
        changes = []
        for line in self.line_model.objects.filter(**{self.line_fk: obj.pk}).order_by('line_number', 'pk'):
            was = self.lines_before.get(line.pk)
            found = _changed(_filled(line) if was is None else was,
                             _figures(self.line_key, _values(line), self.verb))
            if was is None:                                   # a new line had no figure before
                found = [(path, None, new) for path, _, new in found if not _empty(new) or path == 'cost.unit']
            label = f'line {line.line_number or line.pk}'
            changes += [(f'{label} {path}', old, new) for path, old, new in found]
        return changes

    def log_changes(self, obj) -> int:
        """Log what the verb changed of cost, on the record. Returns how many figures."""
        stored = type(obj).objects.filter(pk=obj.pk).first()
        if stored is None:
            return 0
        changes = _changed(self.before, _figures(self.key, _values(stored), self.verb))
        changes += self._line_changes(obj)
        return _log(self.actor, self.key, obj, changes) if changes else 0


def before(ctx) -> None:
    """Asked by verbs.before, which every save and every command passes: an agent login about to
    act on a record that holds a log has its cost figures read (a line is saved in its document;
    a Pending is written by the stock services)."""
    key = access.model_key(ctx.model_key) or ctx.model_key
    if (key in LOG_AT and ctx.obj is not None and ctx.verb not in NOT_WATCHED
            and not ctx.costs_are_servers and _is_agent_login(ctx.actor)):
        ctx.cost_watch = Watch(ctx)


def after(ctx) -> None:
    """Asked by verbs.after once the verb has stood: what it changed of cost is logged, on the
    record it named and on every other record that holds a log (settle). Not one of the after
    hooks, whose failure leaves the save standing: if the entry cannot be written the verb fails
    with it."""
    current = _ACT.get()
    if ctx.obj is not None and ctx.obj.pk is not None:
        key = access.model_key(ctx.model_key) or ctx.model_key
        if ctx.cost_watch is not None and ctx.cost_watch.log_changes(ctx.obj):
            ctx.messages.append("The cost you set is in this record's cost log for the admins to check.")
        if current is not None and key in LOG_AT and (ctx.cost_watch is not None or ctx.costs_are_servers):
            current.own[(key, ctx.obj.pk)] = ctx.verb       # its own Watch read it, or its costs are a copy
    told = settle()
    if told:
        ctx.messages.append(f"What this did set a cost on {', '.join(told)}: each is in that record's "
                            f"cost log for the admins to check.")


# ── an agent's act: the costs it changes on records it did not name ──────────

_ACT: contextvars.ContextVar = contextvars.ContextVar('wc_agent_cost_act', default=None)


class Born:
    """A record made in the act: nothing was stored before. ``expected`` is what it would hold of
    cost had nobody set one, read as it was made."""

    def __init__(self, expected: Dict[str, Any]):
        self.expected = expected


class Act:
    """One act of an agent login, from the outermost door entry to its end: every record that
    holds a log (and a work order's lines), read as stored when the act first writes it."""

    def __init__(self, actor):
        self.actor = actor
        self.depth = 0                      # door entries open, one inside another
        self.seen: Dict[tuple, tuple] = {}  # (key, pk) -> (model, figures stored before | Born)
        self.own: Dict[tuple, str] = {}     # (key, pk) -> verb: the record a verb named, logged by its Watch
        self.costed: set = set()            # items whose stock the act valued at a figure nobody expected
        self.settling = False


@contextmanager
def act(actor):
    """Open an agent login's act, unless one is open (a save inside a command is the same act).
    Anyone else's act is not watched. Always closed on the way out, refused or not."""
    if _ACT.get() is not None or not _is_agent_login(actor):
        yield _ACT.get()
        return
    token = _ACT.set(Act(actor))
    try:
        yield _ACT.get()
    finally:
        _ACT.reset(token)


def in_act(fn):
    """A door entry ``fn(actor, …)`` (save_record, delete_record, run_command): the act is open
    while it runs, and knows how deep it is, so only the outermost verb settles."""
    @functools.wraps(fn)
    def run(actor, *args, **kwargs):
        with act(actor) as current:
            if current is None:
                return fn(actor, *args, **kwargs)
            current.depth += 1
            try:
                return fn(actor, *args, **kwargs)
            finally:
                current.depth -= 1
    return run


_KEYS: Dict[type, Optional[str]] = {}


def _lines_of() -> Dict[str, str]:
    """{line key: its document's key} for the documents that hold a log and whose lines carry cost."""
    return {line_key: key for key in LOG_AT for _model, _fk, line_key in [_line_model(key)] if line_key}


def _watched_key(model) -> Optional[str]:
    """The key of a model whose records an act reads: one that holds a log, or a line of one."""
    if model not in _KEYS:
        key = access.model_key(model._meta.model_name)
        _KEYS[model] = key if key in LOG_AT or key in _lines_of() else None
    return _KEYS[model]


def _expected_at_birth(key: str, obj) -> Dict[str, Any]:
    """What a record made in an act would hold of cost had nobody set one: a layer's unit and a
    serial's cost are the item's own (resolve_cost), a BOM line's snapshot its component's. A
    work order line is measured at settle (_filled); an item and a work order hold none."""
    from apps.products.services.price_resolver import resolve_cost
    if key in ('inventory_layer', 'serial') and obj.item_id:
        return {'cost.unit_po' if key == 'inventory_layer' else 'config.cost': float(resolve_cost(obj.item_id).unit)}
    if key == 'bill_of_material' and obj.child_item_id:
        from apps.products.models.bill_of_material import component_unit_cost
        unit = component_unit_cost(obj.child_item)
        return {'cost_snapshot': None if unit is None else float(unit)}
    return {}


def about_to_write(model, pk) -> None:
    """Asked before a record is written by anything inside an agent's act (pre_save; a queryset
    update that sets a cost calls it itself, inventory_layers.recalc_average_cost): the first
    time, its cost figures are read as stored."""
    current = _ACT.get()
    if current is None or pk is None:
        return
    key = _watched_key(model)
    if key is None or (key, pk) in current.seen:
        return
    stored = model.objects.filter(pk=pk).first()
    if stored is not None:
        current.seen[(key, pk)] = (model, _figures(key, _values(stored)))


def _on_pre_save(sender, instance, raw=False, **_kwargs) -> None:
    if not raw:
        about_to_write(sender, instance.pk)


def _on_post_save(sender, instance, created=False, raw=False, **_kwargs) -> None:
    current = _ACT.get()
    if current is None or raw or not created:
        return
    key = _watched_key(sender)
    if key is not None and (key, instance.pk) not in current.seen:
        current.seen[(key, instance.pk)] = (sender, Born(_expected_at_birth(key, instance)))


def _born_changes(key: str, born: Born, now: Dict[str, Any]) -> list:
    """What a record made in the act holds that nobody expected. A layer's unit counts at any
    figure, nothing included: stock valued at nothing is the worst of them. A serial or a BOM
    line with no cost has had none set. A layer is measured against its item's cost even when
    its receipt line names a purchase line at another price: who typed that price is not known
    (a purchase holds no log), and a receipt is where a cost becomes the value of stock."""
    return [(path, None, now.get(path)) for path, value in sorted(born.expected.items())
            if not _same(value, now.get(path)) and (key == 'inventory_layer' or not _empty(now.get(path)))]


def _line_changes(line, was, now: Dict[str, Any]) -> list:
    """A line's changes as its document logs them: a new line is measured against what the save
    fills (the rule Watch._line_changes keeps for a document the agent named)."""
    if isinstance(was, Born):
        found = [(path, None, new) for path, _, new in _changed(_filled(line), now)
                 if not _empty(new) or path == 'cost.unit']
    else:
        found = _changed(was, now)
    label = f'line {line.line_number or line.pk}'
    return [(f'{label} {path}', old, new) for path, old, new in found]


def settle() -> list:
    """Log what the agent's act changed of cost on the records it did not name, from what was
    stored before against what is stored now; asked at the end of the outermost verb (after) and
    of a _manage action. Returns what was logged, as words ('item 12'). Layers and serials
    before items: an item's figures (its average, its last cost) are logged when the act valued
    its stock at a figure nobody expected, and not when the act only used stock up."""
    current = _ACT.get()
    if current is None or current.settling or current.depth > 1 or not current.seen:
        return []
    current.settling = True
    try:
        lines_of, told = _lines_of(), []
        for at in sorted(current.seen, key=lambda at: (at[0] == 'item', at)):
            key, pk = at
            if key == 'item' and pk not in current.costed:
                continue                                    # kept: a later layer in this act may cost it
            model, was = current.seen.pop(at)
            stored = model.objects.filter(pk=pk).first()
            if stored is None:
                continue
            now = _figures(key, _values(stored))
            target_key, target = key, stored
            if key in lines_of:
                target_key = lines_of[key]
                target = getattr(stored, _line_model(target_key)[1][:-len('_id')])
                if (target_key, target.pk) in current.own:
                    continue                                # its document's own Watch read its lines
                changes = _line_changes(stored, was, now)
            elif current.own.get(at) == 'save':
                continue                                    # the save named it: its Watch logged every figure
            elif isinstance(was, Born):
                changes = _born_changes(key, was, now)
            else:
                changes = _changed(was, now)
                if at in current.own:                       # a command named it: only what its Watch leaves to the server
                    changes = [c for c in changes if c[0] in SERVERS_IN_A_COMMAND.get(key, ())]
            if not changes:
                continue
            if getattr(stored, 'item_id', None) and key != 'item':
                current.costed.add(stored.item_id)
            _log(current.actor, target_key, target, changes)
            told.append(f'{target_key} {getattr(target, "ida", None) or target.pk}')
        return told
    finally:
        current.settling = False


def _connect() -> None:
    from django.db.models.signals import post_save, pre_save
    pre_save.connect(_on_pre_save, dispatch_uid='cost_log.about_to_write')
    post_save.connect(_on_post_save, dispatch_uid='cost_log.born')


_connect()


def leaf_of(model_name: str) -> tuple:
    """('cost.log',) for a model that holds a log, by any spelling of its name; () otherwise."""
    at = LOG_AT.get(access.model_key(model_name) or model_name)
    return ('.'.join(at),) if at else ()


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
        if not _is_person(actor):
            raise Refused(403, 'cost_log_cleared_by_people',
                          f'{field}.{leaf} is cleared by the people who own the data, once they have '
                          f'checked the cost: an agent login or a connection does not clear it. Send your '
                          f'change without {field}.{leaf}, or with it as it is stored.', {'field': f'{field}.{leaf}'})
    if isinstance(held, dict) and leaf in held and not now:
        del held[leaf]


def _kept(value):
    """A figure as an entry keeps it: itself, or its first 40 characters."""
    from decimal import Decimal
    if isinstance(value, Decimal):
        return float(value)
    return value if value is None or isinstance(value, (int, float, bool)) else str(value)[:40]


def _who(actor) -> str:
    user = actor.user
    name = ' '.join(p for p in (getattr(user, 'name_first', ''), getattr(user, 'name_last', '')) if p)
    return (name or getattr(user, 'email', '') or f'login #{user.pk}')[:60]


#: The path of the one entry that says the log is full and counts what it could not list.
MORE = 'more'
MOST_NAMED = 10


def _number(value):
    try:
        return None if value is None or isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        return None


def _log(actor, key: str, obj, changes: list) -> int:
    """Write the changes into the record's log and see that the admins are told. The server's
    own stamp beside the save, in its transaction (as a comment's is, action_comment.add_public):
    no payload carries it and no size rule is asked of it.

    Nothing an agent does later drops or hides an uncleared entry. A figure has one entry per
    login: its ``old`` stays what it was before the first change, ``new`` and ``dt`` are the
    latest, ``times`` counts them, and ``low`` and ``high`` are the least and most it was set to,
    so a cost set to 0.01 and back to 40 still shows the 0.01. When the log holds MOST_ENTRIES
    figures the oldest stay as they are and a further figure is counted in one last entry
    (path 'more') that names the first few: the record then needs every cost checked."""
    import time
    field, leaf = LOG_AT[key]
    stored = type(obj).objects.filter(pk=obj.pk).values_list(field, flat=True).first()
    held = dict(stored) if isinstance(stored, dict) else {}
    entries = [dict(e) for e in (held.get(leaf) or []) if isinstance(e, dict)]
    more = next((e for e in entries if e.get('path') == MORE), None)
    entries = [e for e in entries if e is not more]
    now, by = int(time.time() * 1000), actor.user.pk
    for path, old, new in changes:
        entry = next((e for e in entries if e.get('path') == path and e.get('by') == by), None)
        set_to = _number(new)
        if entry is not None:                        # the same figure, not yet cleared: its one entry
            entry.update(dt=now, new=_kept(new), times=int(entry.get('times') or 1) + 1)
            if set_to is not None:
                was = [v for v in (_number(entry.get('low')), _number(entry.get('high')), _number(entry.get('new'))) if v is not None]
                entry['low'], entry['high'] = min([*was, set_to]), max([*was, set_to])
        elif len(entries) < MOST_ENTRIES:
            entry = {'dt': now, 'path': path, 'old': _kept(old), 'new': _kept(new), 'by': by,
                     'by_name': _who(actor), 'times': 1, 'why': WHY}
            if set_to is not None:
                entry['low'] = entry['high'] = set_to
            if getattr(actor, 'acting_as', None):
                entry['acting_as'] = str(actor.acting_as)[:40]
            entries.append(entry)
        else:                                        # full: the entries held stay; this one is counted
            more = more or {'path': MORE, 'old': None, 'new': None, 'times': 0, 'figures': []}
            names = list(more.get('figures') or [])
            if path not in names and len(names) < MOST_NAMED:
                names.append(path)
            count = int(more.get('times') or 0) + 1
            more.update(dt=now, by=by, by_name=_who(actor), times=count, figures=names,
                        why=f'the log is full ({MOST_ENTRIES} figures): {count} more change(s) set by an agent '
                            f'are not listed. Check every cost on this record, then clear the log.')
    held[leaf] = entries + ([more] if more else [])
    type(obj).objects.filter(pk=obj.pk).update(**{field: held})
    setattr(obj, field, held)
    _tell_admins()
    return len(changes)


def how_to_list() -> str:
    """The list filters that show the records with uncleared entries, one per model."""
    return '; '.join(f'/wcapi/{key}/?{field}__{leaf}__isnull=false' for key, (field, leaf) in sorted(LOG_AT.items()))


def _tell_admins() -> None:
    """The one standing Action: open while any entry may be uncleared. Nothing is added to it, so
    a thousand entries raise one; completed or canceled (verbs.open_admin_actions says what open
    is), the next entry raises it again."""
    from apps.core.services import verbs
    if verbs.open_admin_actions(refs__has_key=REFS_KEY).exists():
        return
    verbs.open_admin_action(
        source='cost-log',
        title='Check the costs an agent set (cost.log)',
        description=('An agent may set cost in operations (Q656). Each cost one sets is written to the '
                     "record's cost.log: the figure, old and new value, who and when. Entries are waiting "
                     f'to be checked. List the records that have them: {how_to_list()}. On each, check '
                     'the figure against your own records, correct the cost if it is wrong, and clear the '
                     'entries you have dealt with (save the log without them). A log holds '
                     f"{MOST_ENTRIES} figures; an entry named 'more' on a record says further changes were "
                     'made there than are listed, so check every cost on it. Complete this action when '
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
