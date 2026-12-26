"""Import on one route (plan §17; Bill, 2026-09-26, §17.12–13).

    POST /wcapi/bundle/<id>/preview/   Alice's pre-import: a real run through the door, rolled back
    POST /wcapi/bundle/<id>/approve/   Alice, then Athena — each pinned to the content hash
    POST /wcapi/bundle/<id>/import/    a superuser applies every row through the door, all or nothing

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

#: Fields a row may not carry unless a superuser means it (Athena checks them).
AUTHORITY_FIELDS = ('role', 'is_staff', 'is_superuser', 'security_level', 'user_permissions', 'groups')
#: Where a look-alike is sought, per model: the fields that make two records "the same thing".
LOOK_ALIKE_FIELDS = {
    'item': ('sku', 'name'),
    'contact': ('email',),
    'orgbase': ('company', 'email'), 'customer': ('company', 'email'), 'vendor': ('company', 'email'),
    'manufacturer': ('company',), 'rep': ('company',), 'employee': ('company',),
    'email': ('email',), 'phone': ('number',), 'warehouse': ('code', 'name'),
}
AGENTS = {'alice': 'ALICE_WC_EMAIL', 'athena': 'ATHENA_WC_EMAIL'}
#: A row's pointers to other records, by uuid (see the module docstring).
POINTERS = '_points_to'


def _now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _records(bundle) -> List[Dict[str, Any]]:
    payload = bundle.get_payload() if hasattr(bundle, 'get_payload') else None
    if payload is None:
        from apps.sync.services.bundle_storage import load_payload_by_path
        payload = load_payload_by_path((bundle.config or {}).get('payload_path') or '')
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


def content_hash(bundle, rows: List[Dict[str, Any]]) -> str:
    """SHA-256 of the canonical rows plus the connection: any change voids an approval."""
    canon = json.dumps({'connection': bundle.connection_id, 'records': rows},
                       sort_keys=True, separators=(',', ':'), default=str)
    return hashlib.sha256(canon.encode()).hexdigest()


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


def _row_for_door(row: Dict[str, Any]) -> Dict[str, Any]:
    """The row as the door takes it: named by uuid, never by id; an exported version dropped
    (it would read as a stale edit), and the source's system stamps dropped: the door refuses
    them (Bill, 2026-09-28), and an imported record is created, modified and journalized here,
    by its own events. The bundle keeps the source's stamps."""
    from apps.core.services.dt_fields import SYSTEM_DT_FIELDS
    out = {k: v for k, v in row.items()
           if k not in ('id', 'version', POINTERS) and k not in SYSTEM_DT_FIELDS}
    for name, target in (row.get(POINTERS) or {}).items():
        _point(out, row['model_name'], name, target)
    if isinstance(out.get('lines'), list):
        out['lines'] = [_line_for_door(line) for line in out['lines']]
    return out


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
    field = next((f for f in model_cls._meta.concrete_fields
                  if f.is_relation and name in (f.name, f.attname)), None)
    try:
        named_cls, link_key, _ = resolve_model(name)
    except Refused:
        named_cls = None
    names = {f.name for f in model_cls._meta.concrete_fields}
    if field is not None:
        target_cls, key = field.related_model, field.attname
    elif named_cls is not None and f'{name}_id' in names:
        # A plain id column named for its model (action.project_id): a pointer all the same.
        field, target_cls, key = True, named_cls, f'{name}_id'
    else:
        target_cls = named_cls
        has_refs = 'refs' in names
        if target_cls is None or not has_refs:
            raise Refused(400, 'pointer_unknown', f'{POINTERS}.{name}: {model_name} has no pointer field '
                          f'"{name}", and "{name}" is not a model it can link to.', {'pointer': name})
    if not any(f.name == 'uuid' for f in target_cls._meta.concrete_fields):
        raise Refused(400, 'pointer_unknown', f'{POINTERS}.{name}: {target_cls.__name__} records carry '
                      f'no uuid to point at.', {'pointer': name})
    pk = target_cls.objects.filter(uuid=_uuid.UUID(str(target))).values_list('pk', flat=True).first()
    if pk is None:
        raise Refused(400, 'pointer_not_found', f'{POINTERS}.{name}: no {target_cls.__name__} carries uuid '
                      f'{target}. A row is applied in bundle order: what it points to comes before it, '
                      f'or is already here.', {'pointer': name, 'uuid': str(target)})
    if field is not None:
        out[key] = pk
        return
    refs = dict(out.get('refs') or {})
    links = dict(refs.get('links') or {})
    rows = [r for r in (links.get(link_key) or []) if not (isinstance(r, dict) and r.get('id') == pk)]
    links[link_key] = rows + [{'id': pk}]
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


def _changed_since_export(rows: List[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
    """Rows exported at a version their record has since moved past: {row: {exported, current}}.
    A row with no version was not exported from here and is not compared."""
    from apps.core.services.door import resolve_model
    moved: Dict[int, Dict[str, Any]] = {}
    for i, row in enumerate(rows):
        if row.get('version') in (None, ''):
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


def preview(ctx) -> Dict[str, Any]:
    """Alice's pre-import: every row through the real door, then all of it rolled back."""
    from apps.core.models.pending import Pending
    from apps.core.services.door import resolve_model
    from apps.core.services import unit_of_work
    from apps.core.services.save import save_record
    _require_superuser(ctx.actor)
    bundle = ctx.obj
    rows = _records(bundle)
    results, services = [], {}
    # Look-alikes against the data as it stands, before any row of this bundle changes it.
    known_by_row, alikes_by_row = {}, {}
    for i, row in enumerate(rows):
        model_cls, model_key, _ = resolve_model(row['model_name'])
        known_by_row[i] = model_cls.objects.filter(uuid=row['uuid']).exists()
        if not known_by_row[i]:
            alikes_by_row[i] = _look_alikes(model_key, row)
    moved = _changed_since_export(rows)
    from django.db import connection
    told_later = len(connection.run_on_commit)
    sid = transaction.savepoint()
    try:
        for i, row in enumerate(rows):
            model_cls, model_key, _ = resolve_model(row['model_name'])
            known = known_by_row[i]
            entry: Dict[str, Any] = {'row': i, 'model': model_key, 'uuid': str(row['uuid']),
                                     'action': 'update' if known else 'new'}
            if alikes_by_row.get(i):
                entry['look_alikes'] = alikes_by_row[i]
            if i in moved:
                entry['changed_since_export'] = moved[i]
            before = Pending.objects.order_by('-pk').values_list('pk', flat=True).first() or 0
            try:
                with transaction.atomic():
                    result = save_record(ctx.actor, _row_for_door(row))
                    # What the row's save marked for later (a document's links and totals) is
                    # done here, inside what is rolled back: left marked, it ran after the
                    # rollback, against a record that was no longer there.
                    unit_of_work.flush()
                if known:                       # a new row's previewed id is not the id it will get
                    entry['id'] = result.obj_id
                if result.messages:
                    entry['messages'] = list(result.messages)
            except Refused as e:
                entry.update({'action': 'refused', 'code': e.code, 'reason': e.message})
            written = (Pending.objects.filter(pk__gt=before).values_list('purpose', flat=True))
            for purpose in written:
                entry.setdefault('services', {}).setdefault(purpose or 'pending', 0)
                entry['services'][purpose or 'pending'] += 1
                services[purpose or 'pending'] = services.get(purpose or 'pending', 0) + 1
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
               'services': services}
    run = _run(bundle)
    run.update({'content_hash': content_hash(bundle, rows), 'approvals': {},
                'preview': {'dt': _now(), 'summary': summary, 'rows': results}})
    _store_run(bundle, run)
    return {'summary': summary, 'rows': results, 'content_hash': run['content_hash']}


def approve(ctx) -> Dict[str, Any]:
    """Alice or Athena signs the content the preview saw — identified by their login, never by
    a field in the request."""
    bundle = ctx.obj
    user = getattr(ctx.actor, 'user', None)
    email = (getattr(user, 'email', '') or '').lower()
    who = next((name for name, key in AGENTS.items()
                if getattr(settings, key, '') and email == getattr(settings, key, '').lower()), None)
    if who is None or not is_approver(ctx.actor):
        raise Refused(403, 'approver_required', 'An import is approved by Alice and by Athena, each from '
                      'their own login.', {})
    rows = _records(bundle)
    run = _run(bundle)
    current = content_hash(bundle, rows)
    if not run.get('preview') or run.get('content_hash') != current:
        raise Refused(409, 'preview_required', 'Run the pre-import on this content first '
                      '(POST /wcapi/bundle/<id>/preview/).', {})
    summary = (run['preview'] or {}).get('summary') or {}
    notes: List[str] = []
    if summary.get('refused'):
        raise Refused(409, 'preview_refusals', f'{summary["refused"]} row(s) were refused in the pre-import; '
                      f'clean them up first.', {'refused': summary['refused']})
    _refuse_changed(_changed_since_export(rows))
    if who == 'alice' and summary.get('look_alike_rows'):
        raise Refused(409, 'look_alikes', f'{summary["look_alike_rows"]} new row(s) look like existing '
                      f'records; put the existing uuid on each row, or confirm they are new, and preview '
                      f'again.', {'look_alike_rows': summary['look_alike_rows']})
    if who == 'athena':
        carrying = sorted({f for row in rows for f in AUTHORITY_FIELDS if f in row})
        if carrying:
            raise Refused(409, 'authority_fields', f'Rows carry authority fields ({", ".join(carrying)}); '
                          f'these are set by a person in WebClerk, never by an import.', {'fields': carrying})
        notes.append(f"services: {summary.get('services') or {}}")
    run['approvals'][who] = {'by': email, 'by_id': getattr(user, 'pk', None), 'dt': _now(),
                             'content_hash': current, 'notes': notes}
    _store_run(bundle, run)
    return {'approved_by': who, 'content_hash': current,
            'waiting_for': [n for n in AGENTS if n not in run['approvals']]}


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
    """A superuser applies every row through the door, all or nothing, once Alice and Athena
    have approved exactly this content. A received bundle that names its type (an order, episodes,
    coaching feedback) is taken in by a person instead (_import_typed)."""
    from apps.core.services.caused_by import an_import
    from apps.core.services.save import save_record
    payload = ctx.obj.get_payload()
    if isinstance(payload, dict) and _typed(str(payload.get('type') or '')):
        return _import_typed(ctx, payload)
    _require_superuser(ctx.actor)
    bundle = ctx.obj
    rows = _records(bundle)
    run = _run(bundle)
    current = content_hash(bundle, rows)
    missing = [n for n in AGENTS if (run['approvals'].get(n) or {}).get('content_hash') != current]
    if missing:
        raise Refused(409, 'approval_required', f'Waiting for {" and ".join(missing)} to approve this content '
                      f'(an approval of different content does not count).', {'waiting_for': missing})
    _refuse_changed(_changed_since_export(rows))            # a record may have moved since approval
    created = updated = 0
    for i, row in enumerate(rows):
        try:
            with an_import():
                result = save_record(ctx.actor, _row_for_door(row))
        except Refused as e:                    # all or nothing: the command's transaction unwinds
            raise Refused(e.status, e.code, f'Row {i} ({row["model_name"]} {row["uuid"]}): {e.message} '
                          f'Nothing was imported.', {'row': i, 'details': e.details})
        created += 1 if result.created else 0
        updated += 0 if result.created else 1
    run['imported'] = {'dt': _now(), 'by': getattr(getattr(ctx.actor, 'user', None), 'email', ''),
                       'created': created, 'updated': updated, 'content_hash': current}
    _store_run(bundle, run)
    type(bundle).objects.filter(pk=bundle.pk).update(status='success')
    return {'created': created, 'updated': updated}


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


def is_approver(actor) -> bool:
    """Alice's or Athena's own login (by the configured email), not acting as anyone."""
    user = getattr(actor, 'user', None)
    email = (getattr(user, 'email', '') or '').lower()
    # An agent login, not a person who set their email to the agent's (Fable).
    return (not getattr(actor, 'acting_as', None) and bool(email)
            and getattr(user, 'role', '') == 'agent' and getattr(user, 'is_active', False)
            and any(email == (getattr(settings, key, '') or '').lower() for key in AGENTS.values()))


def register() -> None:
    from apps.core.services.verbs import CONTACT_POSTS, NEW_DOCUMENT_POSTS, Holds, register_command
    # What the bundles we take in hold. A bundle of another model is declared here before it is imported.
    TAKEN_IN = (*CONTACT_POSTS, *NEW_DOCUMENT_POSTS, 'action', 'bill_of_material', 'order', 'order_line', 'project',
                'ai_assistant.episode')
    register_command('bundle', 'preview', preview, says=('content_hash',), shows={'summary': 'payload', 'rows': 'payload'},
                     posts=TAKEN_IN)
    # The approvers reach the staff-only bundle for this one command, and only this one.
    register_command('bundle', 'approve', approve, admit=is_approver,
                     says=('approved_by', 'content_hash', 'waiting_for'))
    register_command('bundle', 'import', run_import, admit=_may_ask_import, posts=TAKEN_IN,
                     refused=Holds('bundle', tells=('details',)),      # why the door refused one of its rows
                     says=('created', 'updated', 'skipped', 'recorded', 'order_id', 'order_ida', 'lines_created', 'dt_unpacked'))
