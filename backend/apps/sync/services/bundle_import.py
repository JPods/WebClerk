"""Import on one route (plan §17; Bill, 2026-09-26, §17.12–13).

    POST /wcapi/bundle/<id>/preview/   Alice's pre-import: a real run through the door, rolled back
    POST /wcapi/bundle/<id>/approve/   Alice, then Athena — each pinned to the content hash
    POST /wcapi/bundle/<id>/import/    a superuser applies every row through the door, all or nothing;
                                       a received bundle's rows are saved as its Connection's role

The data is cleaned outside WebClerk (with AI, DynamicCatalogs, other services); WebClerk parses
no file. A bundle's payload is ``{"records": [{"model_name": "...", "uuid": "...", ...fields,
"lines": [...]}, ...]}``. Every row carries a uuid: one WebClerk knows is an update; an unknown
one is a new record that keeps it, with id and ida assigned (save_record, _by_uuid). Nothing is
ever matched on name or SKU at load — the pre-import shows look-alikes (with their id, ida and
uuid) so the person cleans the data up first.

A row exported from WebClerk carries the version its record had then. If that record has
changed since, the row is not applied over the change (readme 103: the base moved): the
pre-import names it, and Alice's approval and the import refuse until a person settles it.

A row may point at another record by its uuid (Bill, 2026-12-13: converted data arrives related,
and a new record has no id until it is saved): ``"_points_to": {"customer": "<uuid>"}``. The
name is a pointer field of the row's model (``customer``, ``project``, ``parent``) or, where the
model has no such field, the model the row links to in ``refs.links``. The uuid is looked up when
the row is applied, so it may name a record already here or an earlier row of the same bundle; a
row that comes before what it points to is refused. A document's line points at its item the same
way: ``"_points_to": {"item": "<uuid>"}`` on the line. ``_points_to`` is a signal of this route,
not a field: the door never sees it.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import uuid as _uuid
from datetime import datetime, timezone
from typing import Any, Dict, List

from django.conf import settings
from django.db import transaction

from apps.core.services.door import Refused

#: Fields no row may carry: authority is given in WebClerk by a person, never by a file. Read when
#: a bundle is read, so the preview, both approvals and the import refuse alike.
AUTHORITY_FIELDS = ('role', 'is_staff', 'is_superuser', 'security_level', 'user_permissions', 'groups')
#: And on a contact, what makes or moves a login: a person gets one by invitation.
LOGIN_FIELDS = ('password', 'is_active')
#: Where a look-alike is sought, per model: the fields that make two records "the same thing".
LOOK_ALIKE_FIELDS = {
    'item': ('sku', 'name'),
    'contact': ('email',),
    'orgbase': ('company', 'email'), 'customer': ('company', 'email'), 'vendor': ('company', 'email'),
    'manufacturer': ('company',), 'rep': ('company',), 'employee': ('company',),
    'email': ('email',), 'phone': ('number',), 'warehouse': ('code', 'name'),
}
#: Whose two approvals an import needs, in this order (core/services/agent_logins.py says which logins they are).
APPROVERS = ('alice', 'athena')
#: The models a row of a bundle may be of: the one list, read when a bundle is read (preview,
#: approval and import all refuse any other) and by the commands' registration. A model is added
#: here before a bundle of it is imported. Never on it: what carries authority or the books' own
#: rows (NEVER_IMPORTED), which no file brings. Vendor and manufacturer: Bill, 2026-12-26, Q689.
#: A workorder comes in only as an open inventory adjustment (Q847; _refuse_other_workorders).
IMPORTABLE = ('action', 'bill_of_material', 'contact', 'customer', 'item', 'manufacturer', 'order', 'project', 'vendor', 'workorder')
NEVER_IMPORTED = ('connection', 'bundle', 'setting', 'report', 'document', 'log', 'audit', 'pending', 'ledger',
                  'gl_journal', 'gl_account', 'journal_batch', 'inventory_layer')
#: A row's pointers to other records, by uuid (see the module docstring).
POINTERS = '_points_to'
#: The keys of a row that are this route's own, not columns.
ROUTE_KEYS = ('model_name', 'uuid', 'version', 'lines')
#: Texts by which the door finds a real record and copies from it (behaviours: an action's bill-to
#: order by its ida, its project by its name): {model: ((path in the row, model named, its field), …)}.
#: Judged like a pointer in a received bundle (outside_connection). A text added to the door's
#: look-ups is added here.
TEXT_POINTERS = {'action': (('config.billable.ida', 'order', 'ida'), ('project_name', 'project', 'name'))}
#: The underscore keys a row and a line may carry: the ones this importer settles or hands to the
#: line door itself (review of fix/w13, M2). Every other underscore key is a signal that tells the
#: door to do something (_party_from, _attachments, _unlock); a file does not, so it is refused by
#: name, and a signal invented later is refused until it is added here.
ROW_SIGNALS = (POINTERS,)
LINE_SIGNALS = (POINTERS, '_dirty', '_delete')


def _now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _records(bundle) -> List[Dict[str, Any]]:
    """The bundle's rows, read and judged: every caller (preview, approve, import) gets rows that
    may be imported, or the refusal that says which may not and why. Every refusal here is of the
    whole bundle: what no file brings, whoever sends it. What only this Connection's role or scope
    does not allow is left out instead, and told: bundle_left_out.split, asked after this."""
    rows = _read(bundle)
    _refuse_unlisted(rows)
    rows = settled(rows)                # once: every check below, and the write, read these rows
    _refuse_ways_in(rows)
    _refuse_what_no_file_brings(rows)
    _refuse_other_workorders(rows)
    if bundle.direction == 'pull':
        _refuse_unfit_connection(bundle)
    return rows


def _refuse_unlisted(rows: List[Dict[str, Any]]) -> None:
    """Only the listed models come in by a bundle (bundle door review B2: any registered model
    was taken, a Connection and a Setting among them)."""
    from apps.core.services.door import resolve_model
    wrong: Dict[str, List[int]] = {}
    for i, row in enumerate(rows):
        try:
            key = resolve_model(str(row['model_name']))[2]      # the registry's key
        except Refused:
            key = str(row['model_name'])[:60]
        if key not in IMPORTABLE:
            wrong.setdefault(key, []).append(i)
    if wrong:
        named = '; '.join(f'{key} (row {", ".join(map(str, at[:10]))}{", ..." if len(at) > 10 else ""})'
                          for key, at in sorted(wrong.items()))
        raise Refused(409, 'model_not_importable',
                      f'A bundle brings in only {", ".join(IMPORTABLE)}. This one also carries: {named}. '
                      f'Take those rows out; such a record is made in WebClerk by a person whose role allows it.',
                      {'models': sorted(wrong), 'rows': sorted(i for at in wrong.values() for i in at)})


#: An adjustment is still open at one of these: nobody has held, locked, completed or ended it.
OPEN_ADJUSTMENT = ('', 'new', 'planned')


def _not_open(here) -> str:
    """What an adjustment that is here already is, when a file may no longer change it; '' while it is still open.
    What was done decides before the status does: a journal entry or a line that moved stock is there whatever
    word the status holds now."""
    from apps.transactions.services.validate_status import word
    if here.dt_journaled:
        return 'journalized'
    if any(here.lines.values_list('events', flat=True)):
        return 'complete'
    said = word(here.status)
    return '' if said in OPEN_ADJUSTMENT else said


def _refuse_other_workorders(rows: List[Dict[str, Any]]) -> None:
    """A workorder row is an inventory adjustment that is still open: kind count, and every line a restate line, which moves
    nothing until a person completes it (transactions/services/inventory_adjustment.py). A count or adjust line would move
    stock as it is imported, and a build is made here.

    A row makes an adjustment, or changes one that is here and still open (_not_open). Of a workorder that is here, what
    is stored decides what it is: a row does not change its kind, and does not set one that was held, completed or ended
    back to planned."""
    from apps.core.services.door import resolve_model
    shape: List[str] = []
    other: List[str] = []
    closed: List[str] = []
    for i, row in enumerate(rows):
        model_cls, _, key = resolve_model(row['model_name'])
        if key != 'workorder':
            continue
        here = model_cls.objects.filter(uuid=row['uuid']).first()
        named = f'Row {i} (workorder {row["uuid"]})'
        if here is not None:
            if here.kind != 'count' or set(here.lines.values_list('line_type', flat=True)) - {'restate'}:
                other.append(f'{named} is {here.ida or here.pk} here')
                continue
            state = _not_open(here)
            if state:
                closed.append(f'{named} is {here.ida or here.pk} here, and it is {state}')
                continue
        lines = row.get('lines') if isinstance(row.get('lines'), list) else []
        types = {l.get('line_type') for l in lines if isinstance(l, dict)}
        if (row.get('kind', here.kind if here else None) != 'count' or types - {'restate'} or not (lines or here)
                or str(row.get('status') or 'planned').lower() != 'planned'):
            shape.append(named)
    told = []
    if shape:
        told.append(f'{", ".join(shape[:20])}: a bundle brings a workorder in only as an open inventory adjustment: "kind": "count", '
                    '"status" left out or "planned", and lines whose "line_type" is "restate". A person previews and '
                    'completes it in WebClerk.')
    if other:
        told.append(f'{", ".join(other[:20])}: that workorder is not an inventory adjustment (a count workorder of restate lines), '
                    'and a row does not make it one. Take the row out and change the workorder in WebClerk; for an adjustment, '
                    'give the row a uuid of its own.')
    if closed:
        told.append(f'{", ".join(closed[:20])}. A bundle changes an adjustment only while it is still open (planned, and not '
                    'yet completed). To adjust the items again, send the row with a new uuid, for the record and for each line: '
                    'that makes another adjustment. To change this one, a person sets it back to planned in WebClerk first, '
                    'which a completed or journalized one does not allow.')
    if told:
        code = 'workorder_not_an_adjustment' if shape or other else 'adjustment_not_open'
        raise Refused(409, code, ' '.join(told), {'rows': len(shape) + len(other) + len(closed)})


def _refuse_ways_in(rows: List[Dict[str, Any]]) -> None:
    """No row gives authority or a login (bundle door review B1: an imported contact row set a
    superuser's password, and nobody in the chain was told). Judged by the root of each key, as the
    door's contact guard judges, on every row whoever imports it."""
    from apps.core.models import Contact
    from apps.core.services.door import resolve_model
    from apps.core.views import save_view
    from apps.core.views.save_view import _CONTACT_AUTHORITY_FIELDS, _key_root
    wrong: List[str] = []
    for i, row in enumerate(rows):
        key = resolve_model(row['model_name'])[2]
        roots = {_key_root(k) for k in row}
        refused = set(AUTHORITY_FIELDS) & roots
        if key == 'contact':
            refused |= (set(_CONTACT_AUTHORITY_FIELDS) | set(LOGIN_FIELDS)) & roots
            if 'email' in roots:
                here = Contact.objects.filter(uuid=row['uuid']).first()
                moved = here is not None and str(row.get('email') or '').strip().lower() != (here.email or '').strip().lower()
                # The one rule for a login address, asked as for a login from outside the company
                # (a_file) for every address a row would add, change or remove on a contact here.
                if moved and save_view.login_address_denial(None, here, a_file=True):
                    wrong.append(f'Row {i} (contact {row["uuid"]}): email is the address this person signs in '
                                 f'with, or would be invited at; it is changed in WebClerk by the company\'s own '
                                 f'staff, never by a file.')
        if refused:
            wrong.append(f'Row {i} ({key} {row["uuid"]}): {", ".join(sorted(refused))} '
                         f'{"is" if len(refused) == 1 else "are"} set in WebClerk by a person, never by a file. '
                         f'A person is given a login by invitation.')
    if wrong:
        shown = ' '.join(wrong[:20]) + (f' (and {len(wrong) - 20} more)' if len(wrong) > 20 else '')
        raise Refused(409, 'authority_fields', f'{shown} Take these fields out of the rows.',
                      {'rows': len(wrong)})


def importable_labels() -> List[str]:
    """IMPORTABLE as the shared check names models ('core.Contact'), each with its lines' model."""
    from apps.core.constants.model_registry import MODEL_REGISTRY
    from apps.core.services.door import resolve_model
    keys = [k for key in IMPORTABLE for k in (key, f'{key}_line') if k in MODEL_REGISTRY]
    return [resolve_model(key)[0]._meta.label for key in keys]


def settled(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each row as {column: the value to store}, settled once (review of fix/w13, M1: a row that
    named one column twice, ``customer`` and ``customer_id``, was judged by one name and saved by
    the other). Every check and the save read what this returns and nothing else.

    A field is named by its column (customer -> customer_id), and a row that names one column by
    two names is refused. A value sent as the screen sends an edit, {"mode": "update", "value": x},
    is x; any other edit form is refused, since a file carries values. What means nothing here is
    dropped: the sender's ``id`` (a record is named by its uuid, a line too) and the system's own
    stamps, which the door sets by its own events. This route's keys stay as they are: model_name,
    uuid, version, lines (each settled the same way against the line's model) and the underscore
    keys on ROW_SIGNALS and LINE_SIGNALS; any other underscore key is refused by name.
    A key that is no column (a dotted path, a mistyped name) stays too, and is refused by name by
    the shared check (_refuse_what_no_file_brings)."""
    from apps.core.constants.model_registry import MODEL_REGISTRY
    from apps.core.services.door import resolve_model
    from apps.core.services.dt_fields import SYSTEM_DT_FIELDS
    wrong: List[str] = []
    signals: List[str] = []

    def one(model_cls, holder, name, allowed):
        columns = {n: f.attname for f in model_cls._meta.concrete_fields for n in (f.name, f.attname)}
        out: Dict[str, Any] = {}
        named: Dict[str, str] = {}
        for key, value in holder.items():
            if key == 'id' or key in SYSTEM_DT_FIELDS:
                continue
            if key.startswith('_') and key not in allowed:
                signals.append(f'{name}: {key[:60]}.')
                continue
            if key in ROUTE_KEYS or key.startswith('_'):
                out[key] = value
                continue
            column = columns.get(key, key)
            if column in named:
                wrong.append(f'{name}: {named[column]} and {key} are one column, {column}. Name it once.')
                continue
            named[column] = key
            if isinstance(value, dict) and ('mode' in value or 'task' in value):
                mode = value.get('mode') or value.get('task')
                value = value.get('value')
                if mode != 'update' or (isinstance(value, dict) and ('mode' in value or 'task' in value)):
                    wrong.append(f'{name}: {key} is sent as an edit ("mode": {str(mode)[:20]!r}). A row '
                                 f'carries the value itself.')
                    continue
            out[column] = value
        return out

    rows_out = []
    for i, row in enumerate(rows):
        model_cls, _, key = resolve_model(row['model_name'])
        name = f'Row {i} ({key} {row["uuid"]})'
        mine = one(model_cls, row, name, ROW_SIGNALS)
        if isinstance(row.get('lines'), list) and f'{key}_line' in MODEL_REGISTRY:
            line_cls = resolve_model(f'{key}_line')[0]
            mine['lines'] = [one(line_cls, line, f'{name} line {n}', LINE_SIGNALS) if isinstance(line, dict) else line
                             for n, line in enumerate(row['lines'])]
        rows_out.append(mine)
    if signals:
        shown = ' '.join(signals[:20]) + (f' (and {len(signals) - 20} more)' if len(signals) > 20 else '')
        raise Refused(409, 'signal_refused',
                      f'{shown} A key that begins with an underscore tells the door to do something, and a file '
                      f'does not. A row may carry {", ".join(ROW_SIGNALS)}; a line {", ".join(LINE_SIGNALS)}. '
                      f'Take the others out and send the bundle again.', {'rows': len(signals)})
    if wrong:
        shown = ' '.join(wrong[:20]) + (f' (and {len(wrong) - 20} more)' if len(wrong) > 20 else '')
        raise Refused(409, 'row_not_settled', f'{shown} Correct these rows and send the bundle again.',
                      {'rows': len(wrong)})
    return rows_out


def as_stored(rows: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """The settled rows as the shared check takes them: {model label: [{column: value}]}, a
    document's lines under their own model. What is this route's own and never stored is left out:
    model_name, the exported version, and _points_to, which names a record by uuid and is judged
    where pointers are (outside_connection). Any id a row still carries (customer_id: 12) is one
    the shared check refuses as outside the file."""
    from apps.core.constants.model_registry import MODEL_REGISTRY
    from apps.core.services.door import resolve_model
    from apps.core.services.save import DEFAULT_LANGUAGE, _wrap_i18n
    out: Dict[str, List[Dict[str, Any]]] = {}

    def columns(model_cls, row):
        # A bare string for a translated field is that field in a language, as the door stores it.
        return {key: value for key, value in _wrap_i18n(model_cls, row, DEFAULT_LANGUAGE).items()
                if key not in ('model_name', 'version', 'lines') and not (isinstance(key, str) and key.startswith('_'))}

    for row in rows:
        model_cls, _, key = resolve_model(row['model_name'])
        if isinstance(row.get('lines'), list) and f'{key}_line' in MODEL_REGISTRY:
            line_cls = resolve_model(f'{key}_line')[0]
            out.setdefault(line_cls._meta.label, []).extend(
                columns(line_cls, line) for line in row['lines'] if isinstance(line, dict))
        out.setdefault(model_cls._meta.label, []).append(columns(model_cls, row))
    return out


def _refuse_what_no_file_brings(rows: List[Dict[str, Any]]) -> None:
    """The one check every importer makes (apps.core.services.row_refusals.refuse_rows, shared with
    the demo and init loader): no secret column, no staff role or tick-box, no model outside the
    list, no Connection, no work-to-do Pending, no journal that would not post, and no id of a
    record the file does not hold. Called in the command's transaction, as it asks."""
    from apps.core.services.row_refusals import RowsRefused, refuse_rows
    try:
        # keeps_ids=False: the door gives every imported record this database's own id.
        refuse_rows(as_stored(rows), importable_labels(), keeps_ids=False)
    except RowsRefused as refused:
        raise Refused(409, 'rows_refused',
                      f'This bundle is not imported. {refused}. Correct these rows and send the bundle again; '
                      f'a row names another record by its uuid ({POINTERS}), never by an id.',
                      {'rows': len(refused.wrong)})


def _refuse_unfit_connection(bundle) -> None:
    """Nothing is taken in over a Connection that is not active, is another database's, or holds
    no role (bundle door review B6). Of one that is fit, each row is held to its role and scope
    (bundle_left_out.split)."""
    from apps.core.services.door import Actor
    from apps.sync.services.connections import ConnectionNotOwned, require_own
    conn = bundle.connection
    why = ''
    if conn is None:
        why = ('it came over no Connection. It is the record of a file this installation loaded itself; '
               'manage.py import_bundle --rerun loads it again.')
    elif not conn.is_active or conn.status != 'active':
        why = f'Connection {conn.pk} ({conn.name}) is not active, so nothing it sent is taken in.'
    else:
        try:
            require_own(conn)
        except ConnectionNotOwned as e:
            why = f'{e}.'
        if not why and not Actor.for_connection(conn).role:
            why = (f'Connection {conn.pk} ({conn.name}) holds no role, so its rows reach no record. '
                   f'Give it the role and scope of who sends over it.')
    if why:
        raise Refused(409, 'outside_connection', f'Bundle {bundle.pk} is not imported: {why}', {})


def _line_target(name: str):
    from apps.products.models import Item
    return Item if name == 'item' else None


def _pointer_target(model_cls, name: str):
    """The model a row's pointer names, as _point reads it; None when it names none."""
    from apps.core.services.door import resolve_model
    field = next((f for f in model_cls._meta.concrete_fields
                  if f.is_relation and name in (f.name, f.attname)), None)
    try:
        named = resolve_model(name)[0]
    except Refused:
        named = None
    if field is None:
        return named
    # order.customer is kept as an org: the customer it names is judged as a customer.
    return named if named is not None and issubclass(named, field.related_model) else field.related_model


def _refuse_another_route(bundle, payload) -> None:
    """The route a bundle is imported by is fixed when it is stored (Bundle.route): rows, which
    need a superuser and both approvals, or a type a person takes in with their own role. A stored
    bundle whose payload now names another type is refused by name, on every route: a payload
    rewritten to name a type would otherwise leave the route with two approvals for one with none."""
    said = str(payload.get('type') or '') if isinstance(payload, dict) else ''
    kept = bundle.route
    if said != kept and (_typed(said) is not None or _typed(kept) is not None):
        raise Refused(409, 'route_changed',
                      f'Bundle {bundle.pk} was stored as {kept or "rows"} and its payload now says '
                      f'{said or "rows"}. How a bundle is imported is fixed when it is stored and is not '
                      f'changed afterwards. Receive or make a new bundle of the type meant.',
                      {'stored': kept, 'payload': said})


def _read(bundle) -> List[Dict[str, Any]]:
    payload = bundle.get_payload() if hasattr(bundle, 'get_payload') else None
    if payload is None:
        from apps.sync.services.bundle_storage import load_payload_by_path
        payload = load_payload_by_path((bundle.config or {}).get('payload_path') or '')
    _refuse_another_route(bundle, payload)
    rows = payload.get('records') if isinstance(payload, dict) else payload
    if not isinstance(rows, list) or not rows:
        raise Refused(400, 'no_records', f'Bundle {bundle.pk} carries no records: '
                      f'{{"records": [{{"model_name": ..., "uuid": ..., ...}}]}}.', {})
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or not row.get('model_name') or not row.get('uuid'):
            raise Refused(400, 'row_incomplete', f'Row {i}: every row names its model_name and carries a '
                          f'uuid (Bill: a uuid that matches updates; one that does not is new).',
                          {'row': i})
        try:
            _uuid.UUID(str(row['uuid']))
        except ValueError:
            raise Refused(400, 'bad_uuid', f'Row {i}: "{row["uuid"]}" is not a uuid.', {'row': i})
        lines = row.get('lines') if isinstance(row.get('lines'), list) else []
        for holder in [row] + [l for l in lines if isinstance(l, dict)]:
            points = holder.get(POINTERS)
            if points is None:
                continue
            if not isinstance(points, dict):
                raise Refused(400, 'bad_pointers', f'Row {i}: {POINTERS} is a map of name to uuid, '
                              f'such as {{"customer": "<uuid>"}}.', {'row': i})
            for name, target in points.items():
                try:
                    _uuid.UUID(str(target))
                except ValueError:
                    raise Refused(400, 'bad_uuid', f'Row {i}: {POINTERS}.{name} "{target}" is not a uuid.',
                                  {'row': i})
    return rows


def pinned(bundle, rows: List[Dict[str, Any]], left_out: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What a preview and each approval are of: the one rule (review of fix/w13, P3). The rows as
    read from wherever the bundle keeps them (so its payload and payload_path), which way the
    bundle went, the route it was stored for (Bundle.route; a payload that says another is
    refused by _refuse_another_route), the Connection it went over with the role and scope
    that Connection has, and what of the rows is left out because of them (bundle_left_out). A
    change to any of these is a change of content_hash: the approvals no longer count and the
    import is refused until the bundle is previewed and approved as it then stands. The approvals
    themselves are signed with the run (_sign), and what the rows would change in the database is
    pinned beside this (standing_hash)."""
    connection = bundle.connection
    return {'connection': bundle.connection_id, 'direction': bundle.direction, 'route': bundle.route,
            'role': connection.role, 'scope': connection.scope, 'records': rows,
            'left_out': left_out}


def content_hash(bundle, rows: List[Dict[str, Any]], left_out: List[Dict[str, Any]]) -> str:
    """SHA-256 of what is pinned: any change voids an approval."""
    canon = json.dumps(pinned(bundle, rows, left_out), sort_keys=True, separators=(',', ':'), default=str)
    return hashlib.sha256(canon.encode()).hexdigest()


def standing_hash(rows: List[Dict[str, Any]]) -> str:
    """SHA-256 of what the rows meet in the database (review of fix/w13, P1): per row, the record
    its uuid names here and that record's version, and the record each pointer resolves to. A row
    previewed as new whose record was made since, a record edited since, a pointer that now finds
    another record: each changes this, and what was approved is no longer what would be imported."""
    from apps.core.services.door import resolve_model
    met = []
    for row in rows:
        model_cls, _, _ = resolve_model(row['model_name'])
        here = model_cls.objects.filter(uuid=row['uuid']).first()
        lines = [l for l in row['lines'] if isinstance(l, dict)] if isinstance(row.get('lines'), list) else []
        points = [(name, _found(_pointer_target(model_cls, name), target)) for name, target in sorted((row.get(POINTERS) or {}).items())]
        points += [(f'line.{name}', _found(_line_target(name), target))
                   for line in lines for name, target in sorted((line.get(POINTERS) or {}).items())]
        met.append([getattr(here, 'pk', None), getattr(here, 'version', None), points])
    return hashlib.sha256(json.dumps(met, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()


def _found(target_cls, target):
    if target_cls is None or not any(f.name == 'uuid' for f in target_cls._meta.concrete_fields):
        return None
    return target_cls.objects.filter(uuid=_uuid.UUID(str(target))).values_list('pk', flat=True).first()


def _refuse_moved_since_preview(run: Dict[str, Any], rows: List[Dict[str, Any]]) -> None:
    if run.get('standing_hash') != standing_hash(rows):
        raise Refused(409, 'changed_since_preview',
                      'A record this bundle would change, make or point to has changed in WebClerk since the '
                      'pre-import, so what was previewed is not what would be imported. Run the pre-import again '
                      '(POST /wcapi/bundle/<id>/preview/); it is approved as it then stands.', {})


def _split_as_previewed(bundle, run: Dict[str, Any], rows: List[Dict[str, Any]]):
    """(what is written per row, what is left out) as the preview of this run showed it. Split
    again now, and refused when it differs: a role's lists or a Connection's scope changed since
    would import what nobody was shown, or leave out what nobody was told. What only the trial
    save of the preview could tell is read from the run, which is signed."""
    from apps.sync.services import bundle_left_out
    writes, left = bundle_left_out.split(bundle, rows)
    shown = run.get('left_out') or []
    if run.get('preview') and [e for e in shown if not e.get('by_trial')] != left:
        raise Refused(409, 'changed_since_preview',
                      'What this Connection\'s role and scope allow of this bundle has changed since the pre-import, '
                      'so what was previewed is not what would be imported. Run the pre-import again '
                      '(POST /wcapi/bundle/<id>/preview/); it is approved as it then stands.', {})
    for e in shown:
        if e['whole']:
            writes[e['row']] = None
    return writes, shown


def _sign(bundle, run: Dict[str, Any]) -> str:
    """The run is kept in bundle.config, which admins and agents can PUT; only a run this module
    signed counts (Fable: a hand-written approval would otherwise import unseen content)."""
    body = json.dumps({'bundle': bundle.pk, 'run': {k: v for k, v in run.items() if k != 'sig'}},
                      sort_keys=True, separators=(',', ':'), default=str)
    return hmac.new(settings.SECRET_KEY.encode(), body.encode(), hashlib.sha256).hexdigest()


def _run(bundle) -> Dict[str, Any]:
    run = dict((bundle.config or {}).get('import_run') or {})
    if run and not hmac.compare_digest(str(run.get('sig', '')), _sign(bundle, run)):
        run = {}                                # written by hand, not by the route: nothing stands
    run.setdefault('approvals', {})
    return run


def _store_run(bundle, run: Dict[str, Any]) -> None:
    run['sig'] = _sign(bundle, run)
    config = dict(bundle.config or {})
    config['import_run'] = run
    type(bundle).objects.filter(pk=bundle.pk).update(config=config)
    bundle.config = config


def _require_superuser(actor) -> None:
    user = getattr(actor, 'user', None)
    if not (user and getattr(user, 'is_superuser', False)):
        raise Refused(403, 'superuser_required', 'Importing is managed by a superuser (Bill, 2026-09-26). '
                      'An automatic import needs a signed-off Connection with a token.', {})


def writer(actor, bundle):
    """Who a bundle's rows are saved as (review of fix/w13, M3). A received bundle: the Connection
    it came over, so the door's own authority holds each row to that Connection's role (its create
    right, its edit list, its scope, the field behaviours, hooks, and the prices and totals the
    server computes), exactly as for a save over the Connection. The superuser decides that the
    bundle is imported; they do not lend it their rights. A bundle made here is the company's own
    file and is saved as the person importing it."""
    if bundle.direction != 'pull':
        return actor
    from apps.core.services.door import Actor
    return Actor.for_connection(bundle.connection)


def _save_row(actor, row: Dict[str, Any]):
    """One row, as the split left it, through the door as ``actor``. The door leaves out a field
    a person may not edit and says so on their screen; a file has nobody to tell. What the role
    does not allow is out of the row already and told (bundle_left_out), so a field a Connection's
    save still drops (one the server keeps for itself, for anybody) is a fault in the row."""
    from apps.core.services import unit_of_work
    from apps.core.services.save import save_record
    sent = _row_for_door(row)
    asked = set(sent)                   # before the save: the door adds what the server sets
    result = save_record(actor, sent)
    # Of what the row itself asked for. Not the row's uuid, which names the record and is kept by
    # the door's own rule, nor what the server set on the way (a customer's order is stamped with
    # its customer), which the row never carried.
    dropped = [name for name in (getattr(result.obj, '_not_saved', None) or [])
               if name.split('.')[0] in asked and name not in ROUTE_KEYS] if actor.kind == 'sync' else []
    if dropped:
        # The save stood until now and marked work for later (a document's links and totals); it
        # is done here, inside what the refusal rolls back, not afterwards on a record that is gone.
        unit_of_work.flush()
        raise Refused(403, 'server_kept',
                      f'{", ".join(dropped)}: WebClerk keeps {"this" if len(dropped) == 1 else "these"} itself and '
                      f'no file sets {"it" if len(dropped) == 1 else "them"}. Take '
                      f'{"it" if len(dropped) == 1 else "them"} out of the row.', {'fields': dropped})
    return result


def _row_for_door(row: Dict[str, Any]) -> Dict[str, Any]:
    """The settled row as the door takes it: its exported version dropped (it would read as a
    stale edit) and each pointer put where the door reads it. The sender's id and the source's
    system stamps are gone already (settled): an imported record is created, modified and
    journalized here, by its own events. The bundle keeps the source's stamps."""
    import copy
    # A copy all the way down: the door fills values in as it saves (an action's config.billable),
    # and the rows the approvals are pinned to stay as they were read (review of fix/w13, P4).
    out = copy.deepcopy({k: v for k, v in row.items() if k not in ('version', POINTERS)})
    for name, target in (row.get(POINTERS) or {}).items():
        _point(out, row['model_name'], name, target)
    if isinstance(out.get('lines'), list):
        from apps.sync.services.bundle_left_out import LEFT_OUT_LINE
        out['lines'] = [_line_for_door(line) for line in out['lines'] if line != LEFT_OUT_LINE]
    return out


def pointer_place(model_cls, name: str):
    """Where a pointer's id goes on the row, as _point puts it: ('column', the field's column) or
    ('link', the bucket of refs.links); None when the model has no such pointer."""
    from apps.core.services.door import resolve_model
    field = next((f for f in model_cls._meta.concrete_fields
                  if f.is_relation and name in (f.name, f.attname)), None)
    if field is not None:
        return 'column', field.attname
    try:
        link_key = resolve_model(name)[1]
    except Refused:
        return None
    names = {f.name for f in model_cls._meta.concrete_fields}
    if f'{name}_id' in names:
        return 'column', f'{name}_id'       # a plain id column named for its model (action.project_id)
    return ('link', link_key) if 'refs' in names else None


def _line_for_door(line):
    """A line points at its item by uuid (Alice, 2026-12-13: a line that names its item only by
    uuid_item and ida_item is not linked to it). The item's id goes where the door reads it."""
    if not isinstance(line, dict) or POINTERS not in line:
        return line
    out = {k: v for k, v in line.items() if k != POINTERS}
    for name, target in (line.get(POINTERS) or {}).items():
        if name != 'item':
            raise Refused(400, 'pointer_unknown', f'{POINTERS}.{name}: a line points at its item; '
                          f'"{name}" is not a pointer a line carries.', {'pointer': name})
        from apps.products.models import Item
        pk = Item.objects.filter(uuid=_uuid.UUID(str(target))).values_list('pk', flat=True).first()
        if pk is None:
            raise Refused(400, 'pointer_not_found', f'{POINTERS}.item: no Item carries uuid {target}. A row '
                          f'is applied in bundle order: the item comes before the document, or is already '
                          f'here.', {'pointer': 'item', 'uuid': str(target)})
        out['item'] = dict(out.get('item') or {}, item_id=pk)
    return out


def _point(out: Dict[str, Any], model_name: str, name: str, target) -> None:
    """Put one pointer on the row as the door takes it: the id of the record carrying that uuid,
    in the model's own pointer field (a foreign key, or a plain ``<model>_id`` column), or in
    refs.links where the model has no such field."""
    from apps.core.services.door import resolve_model
    model_cls, _, _ = resolve_model(model_name)
    place = pointer_place(model_cls, name)
    if place is None:
        raise Refused(400, 'pointer_unknown', f'{POINTERS}.{name}: {model_name} has no pointer field '
                      f'"{name}", and "{name}" is not a model it can link to.', {'pointer': name})
    kind, key = place
    field = next((f for f in model_cls._meta.concrete_fields if f.is_relation and f.attname == key), None)
    target_cls = field.related_model if kind == 'column' and field is not None else resolve_model(name)[0]
    if not any(f.name == 'uuid' for f in target_cls._meta.concrete_fields):
        raise Refused(400, 'pointer_unknown', f'{POINTERS}.{name}: {target_cls.__name__} records carry '
                      f'no uuid to point at.', {'pointer': name})
    pk = target_cls.objects.filter(uuid=_uuid.UUID(str(target))).values_list('pk', flat=True).first()
    if pk is None:
        raise Refused(400, 'pointer_not_found', f'{POINTERS}.{name}: no {target_cls.__name__} carries uuid '
                      f'{target}. A row is applied in bundle order: what it points to comes before it, '
                      f'or is already here.', {'pointer': name, 'uuid': str(target)})
    if kind == 'column':
        out[key] = pk
        return
    refs = dict(out.get('refs') or {})
    links = dict(refs.get('links') or {})
    rows = [r for r in (links.get(key) or []) if not (isinstance(r, dict) and r.get('id') == pk)]
    links[key] = rows + [{'id': pk}]
    refs['links'] = links
    out['refs'] = refs


def _look_alikes(model_key: str, row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Existing records that look like this new row, with their id, ida and uuid, so the person
    can put the right uuid on the row before import (Bill: Alice shows the overlap)."""
    from apps.core.services.door import resolve_model
    fields = LOOK_ALIKE_FIELDS.get(model_key)
    if not fields:
        return []
    model_cls, _, _ = resolve_model(model_key)
    names = {f.name for f in model_cls._meta.concrete_fields}
    found: Dict[int, Dict[str, Any]] = {}
    for field in fields:
        value = row.get(field)
        if field not in names or not isinstance(value, str) or not value.strip():
            continue
        for rec in model_cls.objects.filter(**{f'{field}__iexact': value.strip()}).exclude(uuid=row.get('uuid'))[:5]:
            found.setdefault(rec.pk, {'id': rec.pk, 'ida': getattr(rec, 'ida', None), 'uuid': str(rec.uuid),
                                      'matched_on': field})
    return list(found.values())


def _changed_since_export(rows: List[Dict[str, Any]], writes: List[Any]) -> Dict[int, Dict[str, Any]]:
    """Rows exported at a version their record has since moved past: {row: {exported, current}}.
    A row with no version was not exported from here and is not compared, nor is a row that is
    left out (None in ``writes``): it writes over nothing."""
    from apps.core.services.door import resolve_model
    moved: Dict[int, Dict[str, Any]] = {}
    for i, row in enumerate(rows):
        if row.get('version') in (None, '') or writes[i] is None:
            continue
        model_cls, _, _ = resolve_model(row['model_name'])
        current = model_cls.objects.filter(uuid=row['uuid']).values_list('version', flat=True).first()
        if current is not None and str(current) != str(row['version']):
            moved[i] = {'exported': row['version'], 'current': current}
    return moved


def _refuse_changed(moved: Dict[int, Dict[str, Any]]) -> None:
    if moved:
        raise Refused(409, 'changed_since_export', f'{len(moved)} record(s) changed in WebClerk after this '
                      f'bundle was exported; importing would overwrite those changes. Settle each by hand '
                      f'and export again, or drop the row.', {'rows': sorted(moved)})


def _leaves(value, at: str = '') -> List[str]:
    """The dotted names of what a row carries: a JSON branch by its leaves, a list as one."""
    if isinstance(value, dict) and value:
        return [name for k, v in value.items() for name in _leaves(v, f'{at}.{k}' if at else str(k))]
    return [at]


def _at(obj, path: str):
    value = getattr(obj, path.split('.')[0], None)
    for part in path.split('.')[1:]:
        value = value.get(part) if isinstance(value, dict) else None
    return value


def fields_of(row: Dict[str, Any], existing=None) -> List[str]:
    """The names of every field a row would write: on a new record all it carries; on a record
    already here, those whose value differs from what is stored. Names only, never values: the
    preview is kept on the bundle and read by everyone who approves. A document's lines are
    named whole (lines[n].leaf): they are matched when the row is applied, not here."""
    names: List[str] = []
    for key, value in row.items():
        if key in ('model_name', 'uuid', 'id', 'version', 'lines'):
            continue
        if key == POINTERS:
            names += [f'{POINTERS}.{name}' for name in (value or {})]
            continue
        for leaf in _leaves(value, key):
            if existing is None or not _same(_at(existing, leaf), _at_row(row, leaf)):
                names.append(leaf)
    from apps.sync.services.bundle_left_out import LEFT_OUT_LINE
    for n, line in enumerate(row.get('lines') if isinstance(row.get('lines'), list) else []):
        if isinstance(line, dict) and line != LEFT_OUT_LINE:
            names += [f'lines[{n}].{leaf}' for key, value in line.items() for leaf in _leaves(value, key)]
    return sorted(names)


def _at_row(row: Dict[str, Any], path: str):
    value: Any = row
    for part in path.split('.'):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def _same(stored, sent) -> bool:
    if stored == sent:
        return True
    if stored in (None, '', {}, []) and sent in (None, '', {}, []):
        return True
    return not isinstance(sent, (dict, list)) and str(stored) == str(sent)


def preview(ctx) -> Dict[str, Any]:
    """Alice's pre-import: every row through the real door as whoever will save it (writer),
    then all of it rolled back. Of a received bundle, what its Connection's role or scope does not
    allow is left out here as it will be by the import, and named: per row and in the answer's
    ``left_out`` (bundle_left_out)."""
    from django.db import IntegrityError
    from apps.core.models.pending import Pending
    from apps.core.services.door import resolve_model
    from apps.core.services import unit_of_work
    from apps.sync.services import bundle_left_out
    _require_superuser(ctx.actor)
    bundle = ctx.obj
    rows = _records(bundle)
    writes, left = bundle_left_out.split(bundle, rows)
    left = list(left)
    saver = writer(ctx.actor, bundle)
    results, services = [], {}
    # Look-alikes against the data as it stands, before any row of this bundle changes it.
    known_by_row, alikes_by_row, fields_by_row = {}, {}, {}
    for i, row in enumerate(rows):
        model_cls, model_key, _ = resolve_model(row['model_name'])
        existing = model_cls.objects.filter(uuid=row['uuid']).first()
        known_by_row[i] = existing is not None
        fields_by_row[i] = fields_of(writes[i], existing) if writes[i] is not None else []
        if not known_by_row[i] and writes[i] is not None:
            alikes_by_row[i] = _look_alikes(model_key, row)
    moved = _changed_since_export(rows, writes)

    def leave_out(i, which, why):
        # Found by the trial save alone; approve and import read it from the signed run.
        writes[i] = None
        left.append({**bundle_left_out.entry(i, rows[i], saver.role, whole=True, which=which, why=why), 'by_trial': True})

    def left_out_entry(entry):
        why = next(e for e in left if e['row'] == entry['row'] and e['whole'])
        return {**{k: v for k, v in entry.items() if k in ('row', 'model', 'uuid')}, 'action': 'left_out', 'fields': [],
                'reason': why['why'], 'widen': why['list'], 'role': why['role']}

    from django.db import connection
    told_later = len(connection.run_on_commit)
    sid = transaction.savepoint()
    try:
        for i, row in enumerate(rows):
            model_cls, model_key, _ = resolve_model(row['model_name'])
            known = known_by_row[i]
            # Per row: the model, whether it makes a record or changes one, and every field it
            # would write (bundle door review B1: "update" and a count said nothing of a password).
            entry: Dict[str, Any] = {'row': i, 'model': model_key, 'uuid': str(row['uuid']),
                                     'action': 'update' if known else 'new', 'fields': fields_by_row[i]}
            if known and row.get('version') in (None, ''):
                # Not exported from here, so nothing tells whether the record has moved since.
                entry['overwrites'] = True
            if alikes_by_row.get(i):
                entry['look_alikes'] = alikes_by_row[i]
            if i in moved:
                entry['changed_since_export'] = moved[i]
            if writes[i] is not None:
                # It may point to a row the trial has left out since the split was made.
                outside = bundle_left_out.points_at_left_out(row, rows[:i], writes[:i])
                if outside:
                    leave_out(i, *outside)
            if writes[i] is None:
                results.append(left_out_entry(entry))
                continue
            lost = [name for e in left if e['row'] == i for name in e['fields']]
            before = Pending.objects.order_by('-pk').values_list('pk', flat=True).first() or 0
            try:
                with transaction.atomic():
                    result = _save_row(saver, writes[i])
                    # What the row's save marked for later (a document's links and totals) is
                    # done here, inside what is rolled back: left marked, it ran after the
                    # rollback, against a record that was no longer there.
                    unit_of_work.flush()
                if known:                       # a new row's previewed id is not the id it will get
                    entry['id'] = result.obj_id
                if result.messages:
                    entry['messages'] = list(result.messages)
            except Refused as e:
                outside = bundle_left_out.by_the_door(e, lost) if saver.kind == 'sync' else None
                if outside:
                    leave_out(i, *outside)
                    results.append(left_out_entry(entry))
                    continue
                entry.update({'action': 'refused', 'code': e.code, 'reason': e.message})
            except IntegrityError:
                if not lost:
                    raise
                leave_out(i, 'edit', f'it cannot be saved without {", ".join(lost)}, which the role may not edit')
                results.append(left_out_entry(entry))
                continue
            written = (Pending.objects.filter(pk__gt=before).values_list('purpose', flat=True))
            for purpose in written:
                entry.setdefault('services', {}).setdefault(purpose or 'pending', 0)
                entry['services'][purpose or 'pending'] += 1
                services[purpose or 'pending'] = services.get(purpose or 'pending', 0) + 1
            named = [{k: e[k] for k in ('fields', 'list', 'role', 'why')} for e in left if e['row'] == i]
            if named:
                entry['left_out'] = named
            results.append(entry)
    finally:
        transaction.savepoint_rollback(sid)     # nothing the preview did stays
        # Nor what it meant to tell anyone after the commit: an email or an agent event for a
        # record that was rolled back (a hand-made savepoint does not take these with it).
        del connection.run_on_commit[told_later:]
    summary = {'rows': len(rows),
               'new': sum(1 for r in results if r['action'] == 'new'),
               'update': sum(1 for r in results if r['action'] == 'update'),
               'refused': sum(1 for r in results if r['action'] == 'refused'),
               'look_alike_rows': sum(1 for r in results if r.get('look_alikes')),
               'changed_since_export': len(moved),
               'overwrites': sum(1 for r in results if r.get('overwrites')),
               **bundle_left_out.counts(left),
               'services': services}
    run = _run(bundle)
    run.update({'content_hash': content_hash(bundle, rows, left), 'left_out': left, 'standing_hash': standing_hash(rows), 'approvals': {},
                'preview': {'dt': _now(), 'summary': summary, 'rows': results}})
    _store_run(bundle, run)
    return {'summary': summary, 'rows': results, 'left_out': bundle_left_out.lines_of(left),
            'content_hash': run['content_hash']}


def approve(ctx) -> Dict[str, Any]:
    """Alice or Athena signs the content the preview saw — identified by their login, never by
    a field in the request."""
    bundle = ctx.obj
    user = getattr(ctx.actor, 'user', None)
    email = (getattr(user, 'email', '') or '').lower()
    who = _approver(ctx.actor)
    if who is None:
        raise Refused(403, 'approver_required', 'An import is approved by Alice and by Athena, each from '
                      'their own login.', {})
    rows = _records(bundle)
    run = _run(bundle)
    writes, left = _split_as_previewed(bundle, run, rows)
    current = content_hash(bundle, rows, left)
    if not run.get('preview') or run.get('content_hash') != current:
        raise Refused(409, 'preview_required', 'Run the pre-import on this content first '
                      '(POST /wcapi/bundle/<id>/preview/).', {})
    summary = (run['preview'] or {}).get('summary') or {}
    notes: List[str] = []
    if summary.get('refused'):
        raise Refused(409, 'preview_refusals', f'{summary["refused"]} row(s) were refused in the pre-import; '
                      f'clean them up first.', {'refused': summary['refused']})
    if all(row is None for row in writes):
        raise Refused(409, 'nothing_to_import', 'Every row of this bundle is left out: the role and scope of its '
                      'Connection allow none of them (the preview says why for each). Widen them if they should, and '
                      'run the pre-import again.', {'left_out_rows': len(writes)})
    _refuse_changed(_changed_since_export(rows, writes))
    _refuse_moved_since_preview(run, rows)
    if who == 'alice' and summary.get('look_alike_rows'):
        raise Refused(409, 'look_alikes', f'{summary["look_alike_rows"]} new row(s) look like existing '
                      f'records; put the existing uuid on each row, or confirm they are new, and preview '
                      f'again.', {'look_alike_rows': summary['look_alike_rows']})
    if left:
        notes.append(f"left out: {summary.get('left_out_rows')} row(s), {summary.get('left_out_fields')} field(s)")
    if who == 'athena':
        notes.append(f"services: {summary.get('services') or {}}")
    run['approvals'][who] = {'by': email, 'by_id': getattr(user, 'pk', None), 'dt': _now(),
                             'content_hash': current, 'notes': notes}
    _store_run(bundle, run)
    return {'approved_by': who, 'content_hash': current,
            'waiting_for': [n for n in APPROVERS if n not in run['approvals']]}


def _orders(actor, bundle, payload) -> Dict[str, Any]:
    from apps.sync.services.bundle_to_order import import_order
    return import_order(actor, bundle, payload)


def _episodes(actor, bundle, payload) -> Dict[str, Any]:
    from apps.sync.services.episode_bundle import ingest_episodes
    return ingest_episodes(payload.get('episodes') or [], review_status='raw')


def _feedback(actor, bundle, payload) -> Dict[str, Any]:
    from apps.ai_assistant.services.support_feed import submit_coaching_feedback
    return submit_coaching_feedback(payload.get('feedback') or [])


def _typed(kind: str):
    """(importer, roles) for a bundle whose payload names its type, or None. An order goes through
    the door as the person importing it. Episodes and coaching feedback are not records the door
    knows, so only admin takes them in."""
    from apps.core.services.access import CONNECTION_SEND_ROLES
    from apps.sync.services.bundle_to_order import ORDER_ROLES
    return {'po_to_so': (_orders, ORDER_ROLES),
            'episode': (_episodes, CONNECTION_SEND_ROLES),
            'coaching_feedback': (_feedback, CONNECTION_SEND_ROLES)}.get(kind)


def waiting(bundle) -> bool:
    """A received bundle of a type a person imports, not imported yet, and not a test."""
    return (bundle.direction == 'pull' and not bundle.status
            and not (bundle.response or {}).get('test')
            and _typed((bundle.config or {}).get('type') or '') is not None)


def _import_typed(ctx, payload: Dict[str, Any]) -> Dict[str, Any]:
    """A person takes in one received bundle, with their own role (Bill, 2026-12-18, Q354)."""
    from apps.core.services import access
    bundle, kind = ctx.obj, payload['type']
    importer, roles = _typed(kind)
    user = getattr(ctx.actor, 'user', None)
    if getattr(ctx.actor, 'acting_as', None) or access.own_role(user) not in roles:
        raise Refused(403, 'role_required', f'A {kind} bundle is imported by {" or ".join(roles)}, '
                      'from their own login.', {'roles': list(roles)})
    if not waiting(bundle):
        raise Refused(409, 'not_waiting', f'Bundle {bundle.pk} is not waiting to be imported: it was '
                      'imported already, or it is a test or one this server sent.',
                      {'status': bundle.status})
    result = importer(ctx.actor, bundle, payload)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    name = ' '.join(filter(None, [user.name_first, user.name_last])) or user.email or ''
    bundle.status, bundle.dt_processed = 'success', now_ms
    bundle.response = {**(bundle.response or {}), **result}
    bundle.config = {**(bundle.config or {}),
                     'acted_by': {'id': user.pk, 'verb': 'imported', 'dt': now_ms, 'name': name}}
    bundle.save(update_fields=['status', 'dt_processed', 'response', 'config', 'dt_modified', 'version'])
    return result


def _may_ask_import(actor) -> bool:
    """A bundle is staff-only; an order's importers reach it for this one command. Which bundles
    they may import, _import_typed and _require_superuser decide."""
    from apps.core.services import access
    from apps.sync.services.bundle_to_order import ORDER_ROLES
    return not getattr(actor, 'acting_as', None) and access.own_role(getattr(actor, 'user', None)) in ORDER_ROLES


def run_import(ctx) -> Dict[str, Any]:
    """A superuser has every row applied through the door, all or nothing, once Alice and Athena
    have approved exactly this content, less what the preview showed as left out because the
    Connection's role or scope does not allow it, which the admins are then told: a received bundle's rows as its Connection (writer), a
    bundle made here as the superuser. A received bundle that names its type (an order, episodes,
    coaching feedback) is taken in by a person instead (_import_typed)."""
    from apps.core.services.caused_by import an_import
    from apps.sync.services import bundle_left_out
    payload = ctx.obj.get_payload()
    _refuse_another_route(ctx.obj, payload)
    if isinstance(payload, dict) and _typed(str(payload.get('type') or '')):
        return _import_typed(ctx, payload)
    _require_superuser(ctx.actor)
    bundle = ctx.obj
    rows = _records(bundle)
    run = _run(bundle)
    current = content_hash(bundle, rows, run.get('left_out') or [])
    done = run.get('imported') or {}
    if done.get('content_hash') == current:
        # Imported once (bundle door review B5): a second run would put the bundle's values back
        # over whatever has been changed here since, on approvals given for the first.
        raise Refused(409, 'already_imported', f'Bundle {bundle.pk} was imported on {done.get("dt")} by '
                      f'{done.get("by") or "a superuser"}; it is not imported twice. To bring these records in again, '
                      f'send a new bundle: it is previewed and approved as it then stands.', {'imported': done.get('dt')})
    writes, left = _split_as_previewed(bundle, run, rows)
    missing = [n for n in APPROVERS if (run['approvals'].get(n) or {}).get('content_hash') != current]
    if missing:
        raise Refused(409, 'approval_required', f'Waiting for {" and ".join(missing)} to approve this content '
                      f'(an approval of different content does not count).', {'waiting_for': missing})
    _refuse_changed(_changed_since_export(rows, writes))    # a record may have moved since approval
    _refuse_moved_since_preview(run, rows)
    created = updated = 0
    saver = writer(ctx.actor, bundle)
    for i, row in enumerate(writes):
        if row is None:
            continue                            # left out, as previewed and approved
        try:
            with an_import():
                result = _save_row(saver, row)
        except Refused as e:                    # all or nothing: the command's transaction unwinds
            raise Refused(e.status, e.code, f'Row {i} ({row["model_name"]} {row["uuid"]}): {e.message} '
                          f'Nothing was imported.', {'row': i, 'details': e.details})
        created += 1 if result.created else 0
        updated += 0 if result.created else 1
    run['imported'] = {'dt': _now(), 'by': getattr(getattr(ctx.actor, 'user', None), 'email', ''),
                       'created': created, 'updated': updated, 'content_hash': current}
    _store_run(bundle, run)
    type(bundle).objects.filter(pk=bundle.pk).update(status='success')
    told = bundle_left_out.counts(left)
    return {'created': created, 'updated': updated, **told,
            'left_out_action_id': bundle_left_out.tell(bundle, left, getattr(ctx.actor, 'user', None)),
            'process_note': f'bundle~import: {created} made, {updated} changed, {told["left_out_rows"]} row(s) and '
                            f'{told["left_out_fields"]} field(s) left out'}


def write_digest(day: str | None = None) -> Dict[str, Any]:
    """Nightly: the day's imports (hash, approvals, who imported) written outside the database,
    one JSON line per bundle, to the work folder imports/digest, whose manifest backup rule is
    offsite (Allie's plan, Bill 2026-09-26; review 2027-02). Rewriting a day's file is harmless —
    it is rebuilt from the bundles."""
    from datetime import timedelta
    from common.work_folders import work_folder
    from apps.sync.models import Bundle
    day = day or (datetime.now(timezone.utc) - timedelta(days=1)).strftime('%Y-%m-%d')
    lines = []
    for b in (Bundle.objects.filter(config__import_run__imported__dt__startswith=day)
              .order_by('pk').only('pk', 'connection_id', 'config')):
        run = _run(b)
        if not run.get('imported'):             # unsigned or hand-edited: not an import
            continue
        lines.append(json.dumps({
            'bundle': b.pk, 'connection': b.connection_id, 'content_hash': run.get('content_hash'),
            'approvals': {n: {k: a.get(k) for k in ('by', 'dt', 'content_hash')}
                          for n, a in (run.get('approvals') or {}).items()},
            'imported': run['imported'], 'sig': run.get('sig')}, sort_keys=True))
    if not lines:
        return {'day': day, 'imports': 0}
    out = work_folder('imports/digest')
    (out / f'{day}.jsonl').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return {'day': day, 'imports': len(lines), 'path': str(out / f'{day}.jsonl')}


def _approver(actor):
    """'alice' or 'athena' when this is her own login, not acting as anyone; else None."""
    from apps.core.services.agent_logins import is_agent_login
    if getattr(actor, 'acting_as', None) or getattr(actor, 'kind', '') == 'sync':
        return None
    user = getattr(actor, 'user', None)
    return next((name for name in APPROVERS if is_agent_login(user, name)), None)


def is_approver(actor) -> bool:
    """Alice's or Athena's own login."""
    return _approver(actor) is not None


def register() -> None:
    from apps.core.services.verbs import CONTACT_POSTS, NEW_DOCUMENT_POSTS, Holds, register_command
    # What the bundles we take in hold (IMPORTABLE, held when a bundle is read), and what the door
    # posts when each is saved.
    # The first org or document saved on an installation with no account defaults brings the shipped ones
    # (installation_init.ensure_defined): the chart, and the WC_HQ Connection that bundle is kept on.
    FIRST_USE = ('connection', 'gl_account')
    TAKEN_IN = tuple(dict.fromkeys((*IMPORTABLE, *CONTACT_POSTS, *NEW_DOCUMENT_POSTS, *FIRST_USE, 'order_line', 'workorder_line',
                                    'ai_assistant.episode')))
    register_command('bundle', 'preview', preview, says=('content_hash',),
                     shows={'summary': 'payload', 'rows': 'payload', 'left_out': 'payload'},
                     posts=TAKEN_IN)
    # The approvers reach the staff-only bundle for this one command, and only this one.
    register_command('bundle', 'approve', approve, admit=is_approver,
                     unseen='a bundle is staff-only, and Alice and Athena each approve it from their own login',
                     says=('approved_by', 'content_hash', 'waiting_for'))
    register_command('bundle', 'import', run_import, admit=_may_ask_import,
                     unseen='a bundle is staff-only, and an order that came in one is taken in by whoever takes orders', posts=TAKEN_IN,
                     refused=Holds('bundle', tells=('details',)),      # why the door refused one of its rows
                     says=('created', 'updated', 'skipped', 'recorded', 'order_id', 'order_ida', 'lines_created', 'dt_unpacked',
                           'left_out_rows', 'left_out_fields', 'left_out_action_id'))
