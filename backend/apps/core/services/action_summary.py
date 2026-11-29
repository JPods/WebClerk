"""The next action, shown without loading the Action (Bill, 2026-11-27).

A record that links an action lists it in ``refs.links.action[]`` as a display summary:
"{id, action[1], assigned_to[1], dt_deadline}. The action should not load unless it is being
changed in a dialog. It is for display only in the .refs."

- ``action``: the action's first text (``en`` when present, else the first value).
- ``assigned_to``: the first assignee's attention, '' when none.
- ``dt_deadline``: as stored (epoch ms), 0 when none.
- ``status``: the action's status (Bill, 2026-11-27: "Add status").

The list is ordered so entry [0] is the next action: actions not closed first, by deadline
(none last), then the closed ones the same way. ``entry`` is the one builder of an entry
(a key added to the shape is added there); ``entries`` the one builder of the list.

Written when a link is made (reciprocal_links._set_side, and the linking record's own save) and
refreshed on every linked record when the action's text, assignee, deadline or status changes
(the save door, same unit of work). Display only: the Action row is the truth.
"""
from __future__ import annotations

import logging
from typing import Iterable, List

from django.db.models import F

logger = logging.getLogger('console')

KEY = 'action'
# The Action fields an entry is made from; status also orders the list.
SHOWN_FIELDS = ('action', 'assigned_to', 'dt_deadline', 'status')


def _closed() -> tuple:
    from apps.core.services.access import PORTAL_CLOSED_ACTION_STATUSES
    return PORTAL_CLOSED_ACTION_STATUSES


def _first_text(value) -> str:
    if isinstance(value, dict):
        if value.get('en'):
            return str(value['en'])
        for v in value.values():
            if v:
                return str(v)
        return ''
    return str(value or '')


def _first_attention(assigned) -> str:
    if isinstance(assigned, list) and assigned and isinstance(assigned[0], dict):
        return str(assigned[0].get('attention') or '')
    return ''


def entry(row: dict) -> dict:
    """The display summary of one action, from its values (id, action, assigned_to, dt_deadline, status)."""
    return {
        'id': row['id'],
        'action': _first_text(row.get('action')),
        'assigned_to': _first_attention(row.get('assigned_to')),
        'dt_deadline': int(row.get('dt_deadline') or 0),
        'status': str(row.get('status') or ''),
    }


def _order(row: dict):
    deadline = int(row.get('dt_deadline') or 0)
    return (str(row.get('status') or '') in _closed(), deadline == 0, deadline, row['id'])


def entries(ids: Iterable) -> List[dict]:
    """The ordered summaries of these actions: one query. An id with no Action is kept as
    {id} at the end and logged — a link is not dropped by a display refresh."""
    from apps.core.models import Action
    wanted: List[int] = []
    for raw in ids:
        try:
            pk = int(raw)
        except (TypeError, ValueError):
            continue
        if pk not in wanted:
            wanted.append(pk)
    if not wanted:
        return []
    rows = list(Action.objects.filter(pk__in=wanted).values('id', *SHOWN_FIELDS))
    found = {r['id'] for r in rows}
    missing = [pk for pk in wanted if pk not in found]
    if missing:
        logger.warning("[ACTION_LINKS] refs.links.action names actions that do not exist: %s", missing)
    return [entry(r) for r in sorted(rows, key=_order)] + [{'id': pk} for pk in missing]


def _ids_of(rows) -> List:
    if not isinstance(rows, list):
        return []
    return [r.get('id') if isinstance(r, dict) else r for r in rows]


def filled(refs):
    """``refs`` with its refs.links.action list rebuilt; the same object when there is none."""
    links = refs.get('links') if isinstance(refs, dict) else None
    current = links.get(KEY) if isinstance(links, dict) else None
    if not isinstance(current, list):
        return refs
    return {**refs, 'links': {**links, KEY: entries(_ids_of(current))}}


def rewrite(model_cls, pk: int) -> bool:
    """Rebuild that record's refs.links.action, version bumped, when it differs; True if written."""
    row = model_cls.objects.filter(pk=pk).values('refs').first()
    if row is None:
        return False
    refs = row['refs'] if isinstance(row['refs'], dict) else {}
    new = filled(refs)
    if new is refs or new == refs:
        return False
    update = {'refs': new}
    if any(f.name == 'version' for f in model_cls._meta.concrete_fields):
        update['version'] = F('version') + 1
    model_cls.objects.filter(pk=pk).update(**update)
    return True


def _listed(refs) -> list:
    links = refs.get('links') if isinstance(refs, dict) else None
    rows = links.get(KEY) if isinstance(links, dict) else None
    return rows if isinstance(rows, list) else []


def fill_own(obj, before_refs) -> None:
    """Before ``obj`` saves: when its own refs.links.action changed, the list it saves is the
    ordered summaries (a client sends {id}; a stale summary is rebuilt)."""
    refs = getattr(obj, 'refs', None)
    if not isinstance(refs, dict) or _listed(refs) == _listed(before_refs):
        return
    obj.refs = filled(refs)


def refresh_linked(action) -> int:
    """The action changed what it shows: rewrite the summary on every record it links."""
    from apps.core.services.reciprocal_links import _ids, _keys, _linkable
    refs = getattr(action, 'refs', None)
    written = 0
    for key in _keys(refs):
        model_cls = _linkable(key)
        if model_cls is None:
            continue
        for pk in _ids(refs, key):
            written += rewrite(model_cls, pk)
    return written
