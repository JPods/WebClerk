"""Alice Sweep — copied values kept in step with their originals (Bill, 2026-11-28).

"Managing denormalized values is something Alice will have to get good at. Users will not pay
attention. If they change a .refs.links.... value (always edit the original record), then Alice needs
to update the changed values in other .refs.links...." And: "Does it make sense for Alice to keep a
stack of records that have changed that have .refs.links... In times of low load, check for cleanup
and remove items from the stack as resources permit."

What is a copy. A refs.links.<bucket> element is {id, <the bucket's fields>}, built by one writer,
common/denorm_registry.link_entry: the fields are get_denorm_fields(bucket) — DENORM_FIELDS on
Contact and OrgBase, else DENORM_REGISTRY. Those declared fields, where an element carries them, are
the copy, repaired from the original. Any other key is not a copy: the link's own data (purpose,
role, model) or a legacy shape (an org's quote link holding the quote's old ida as 'name'). Legacy
keys are left alone and counted (LEGACY_KEYS); nothing is normalized or dropped without Bill's word.
A declared field an element does not carry is not added.

Kept at save, not here: refs.links.action (the action summaries, action_summary.py), an org following
its primary contact (orgs contact_linking.follow_contact), attention on a phone, email, address,
domain or touch (communications attention.py), and a contact's own links to its communication
records (CommunicationBehaviour). Stored orgs.refs.links.contact is a dead copy (the org's GET serves
its own, contact_linking.served_contact_links): left, and counted by the audit (DEAD_COPIES).

The stack: a Pending, purpose links_refresh, naming the ORIGINAL (model_name, record_id) and the
declared fields that changed (changes.fields). One open entry per record (core 0082); a second change
merges into it. The save door puts it there (enqueue). Pending.save never applies it inline.

The worker (sweep): oldest first, when load is low (load.py), bounded by SWEEP_LIMIT entries and
SWEEP_BUDGET_S seconds. Each entry: refresh_copies rewrites the declared fields of every element
naming the original, then the entry is deleted. A failure keeps the entry with attempts + 1 and the
error; after MAX_ATTEMPTS it is no longer tried and is reported. The sweep writes holders with an
update, not a save, so nothing it writes puts an entry back on the stack. One Log row per run.

The audit (audit): every copy against its original, for what saves never announce (imports, SQL).
Report only unless apply. A field that drifts again after a repair names a writer outside the door.
"""
from __future__ import annotations

import logging
import time
from collections import Counter
from typing import Iterable, Optional

from django.db import IntegrityError, connection, transaction
from django.db.models import F, Q

logger = logging.getLogger(__name__)

# ── the rulings, one line each (the lead's defaults, 2026-11-28; Bill to confirm) ──
#: (a) keys outside a bucket's declared fields: 'report' (left alone, counted).
LEGACY_KEYS = 'report'
#: (b) the nightly audit reports; --apply stays a person's choice.
AUDIT_APPLIES_NIGHTLY = False
#: (d) copies the server no longer serves: counted by the audit, never rewritten.
DEAD_COPIES = frozenset({('orgbase', 'contact')})

SWEEP_LIMIT = 200
SWEEP_BUDGET_S = 20.0
MAX_ATTEMPTS = 5
#: Buckets kept at save by their own writer (action_summary): never swept or audited here.
SYNCED_ELSEWHERE = frozenset({'action'})
#: Keys a link element carries that belong to the link, not to the original.
LINK_OWN_KEYS = frozenset({'id', 'purpose', 'role', 'model', 'sequence', 'dt', 'note'})
#: Fields a save changes that no copy shows.
NOT_SHOWN = frozenset({'version', 'dt_modified', 'refs', 'metadata', 'keywords', 'times_used',
                       'dt_last_used', 'health_rating', 'config', 'comments', 'prefs', 'actions'})
#: An advisory lock: one sweep at a time, across processes.
LOCK_KEY = 0x5EE9_0001


def _now_ms() -> int:
    return int(time.time() * 1000)


# ── originals and buckets ─────────────────────────────────────────────

def concrete_models_with(field: str) -> list:
    """The commerce database's models that have `field`: concrete, a table here, not a proxy."""
    from django.apps import apps
    from django.db import DEFAULT_DB_ALIAS, router
    tables = set(connection.introspection.table_names())
    return [m for m in apps.get_models()
            if not m._meta.abstract and not m._meta.proxy and router.db_for_read(m) in (None, DEFAULT_DB_ALIAS)
            and m._meta.db_table in tables and any(f.name == field for f in m._meta.concrete_fields)]


def models_with_refs() -> list:
    return concrete_models_with('refs')


def bucket_origins() -> dict:
    """{bucket: the origin key whose records it copies}."""
    from common.denorm_registry import DENORM_REGISTRY, ORG_ROLE_KEYS
    out = {k: k for k in DENORM_REGISTRY}
    out.update({b: 'orgbase' for b in ORG_ROLE_KEYS})
    out['contact'] = 'contact'
    return {b: o for b, o in out.items() if b not in SYNCED_ELSEWHERE}


def buckets_for(origin: str) -> list:
    return sorted(b for b, o in bucket_origins().items() if o == origin)


def origin_key(model_cls) -> Optional[str]:
    """The origin key of a record of this model, or None when nothing copies it."""
    from apps.orgs.models import OrgBase
    if issubclass(model_cls, OrgBase):
        return 'orgbase'
    key = model_cls._meta.model_name
    return key if key in set(bucket_origins().values()) else None


def origin_model(origin: str):
    from django.apps import apps
    if origin == 'orgbase':
        from apps.orgs.models import OrgBase
        return OrgBase
    for m in apps.get_models():
        if not m._meta.proxy and m._meta.model_name == origin:
            return m
    return None


def declared(origin: str) -> list:
    """The fields a link to this origin copies (link_entry's), without id."""
    from common.denorm_registry import get_denorm_fields
    bucket = 'orgbase' if origin == 'orgbase' else origin
    return [f.strip() for f in get_denorm_fields(bucket) if f.strip() != 'id']


# ── the stack ─────────────────────────────────────────────────────────

def changed_copied_fields(obj, changed: Iterable[str]) -> list:
    """The declared fields a save changed. A declared field that is computed (a contact's
    display_name, phone) counts whenever the save changed anything a copy could show."""
    origin = origin_key(type(obj))
    if origin is None:
        return []
    changed = set(changed)
    concrete = {f.name for f in type(obj)._meta.concrete_fields}
    fields = declared(origin)
    hit = [f for f in fields if f in changed]
    if changed - NOT_SHOWN:
        hit += [f for f in fields if f not in concrete and f not in hit]
    return hit


def enqueue(obj, changed: Iterable[str]) -> Optional[int]:
    """Put the original on the stack, or merge its fields into its open entry. Returns the
    Pending id, or None when nothing a copy shows changed."""
    from apps.core.models.pending import LINKS_REFRESH_PURPOSE, Pending
    fields = changed_copied_fields(obj, changed)
    if not fields or not getattr(obj, 'pk', None):
        return None
    origin, record_id, now = origin_key(type(obj)), str(obj.pk), _now_ms()
    for _ in range(2):
        open_entry = (Pending.objects.filter(purpose=LINKS_REFRESH_PURPOSE, model_name=origin,
                                             record_id=record_id, dt_processed=0).first())
        if open_entry is not None:
            held = open_entry.changes or {}
            merged = sorted(set(held.get('fields') or []) | set(fields))
            Pending.objects.filter(pk=open_entry.pk).update(
                changes={**held, 'fields': merged, 'dt_last': now})
            return open_entry.pk
        try:
            with transaction.atomic():
                entry = Pending(purpose=LINKS_REFRESH_PURPOSE, model_name=origin, record_id=record_id,
                                name=f'{origin} #{record_id}',
                                changes={'fields': sorted(fields), 'dt_first': now, 'dt_last': now})
                entry.save()
                return entry.pk
        except IntegrityError:
            continue                           # another save made it a moment ago: merge into it
    return None


# ── the one rewriter ──────────────────────────────────────────────────

def _repair(refs: dict, bucket: str, fresh: dict, fields: list) -> tuple[dict, list]:
    """refs with the declared fields of `bucket` elements whose id has an entry in `fresh`
    ({id: link_entry}) set from it; returns (new refs, [field changed, …])."""
    links = refs.get('links') if isinstance(refs.get('links'), dict) else {}
    current = links.get(bucket)
    if not isinstance(current, list):
        return refs, []
    changed, out = [], []
    for element in current:
        source = fresh.get(str(element.get('id'))) if isinstance(element, dict) else None
        if source is None:
            out.append(element)
            continue
        element = dict(element)
        for f in fields:
            if f in element and element[f] != source.get(f):
                element[f] = source.get(f)
                changed.append(f)
        out.append(element)
    if not changed:
        return refs, []
    return {**refs, 'links': {**links, bucket: out}}, changed


def _write_holder(holder, pk, bucket: str, fresh: dict, fields: list) -> list:
    """Repair one holder's elements under its row lock; the version is bumped (a form holding it
    reloads first), as a link side is (reciprocal_links). An update, not a save: no stack entry."""
    with transaction.atomic():
        row = holder.objects.select_for_update().filter(pk=pk).values('refs').first()
        if row is None or not isinstance(row['refs'], dict):
            return []
        refs, changed = _repair(row['refs'], bucket, fresh, fields)
        if changed:
            update = {'refs': refs}
            if any(f.name == 'version' for f in holder._meta.concrete_fields):
                update['version'] = F('version') + 1
            holder.objects.filter(pk=pk).update(**update)
    return changed


class OriginalGone(Exception):
    pass


def refresh_copies(origin: str, pk: int) -> Counter:
    """Every copy of this original made current: {'<holder>.<bucket>.<field>': elements repaired}."""
    from common.denorm_registry import link_entry
    model = origin_model(origin)
    obj = model.objects.filter(pk=pk).first() if model is not None else None
    if obj is None:
        raise OriginalGone(f'{origin} #{pk} no longer exists')
    fields, out = declared(origin), Counter()
    for bucket in buckets_for(origin):
        fresh = {str(pk): link_entry(obj, bucket)}
        naming = Q(**{f'refs__links__{bucket}__contains': [{'id': pk}]}) | \
            Q(**{f'refs__links__{bucket}__contains': [{'id': str(pk)}]})
        for holder in models_with_refs():
            name = holder._meta.model_name
            if (name, bucket) in DEAD_COPIES:
                continue
            for hid in holder.objects.filter(naming).values_list('pk', flat=True):
                for f in _write_holder(holder, hid, bucket, fresh, fields):
                    out[f'{name}.{bucket}.{f}'] += 1
    return out


# ── the worker ────────────────────────────────────────────────────────

def _log(action: str, details: dict) -> None:
    from apps.core.models.log import Log
    Log.write('alice', action, name=action, details=details)


def sweep(*, limit: int = SWEEP_LIMIT, budget_s: float = SWEEP_BUDGET_S, force: bool = False,
          why: str = '') -> dict:
    """Take entries oldest first and refresh their copies. Not forced, it runs only when load is
    low. Returns the run's counts, which its Log row holds."""
    from apps.core.models.pending import LINKS_REFRESH_PURPOSE, Pending
    from apps.core.services import load
    queue = Pending.objects.filter(purpose=LINKS_REFRESH_PURPOSE, dt_processed=0)
    if not force:
        low, reason = load.is_low()
        if not low:
            result = {'skipped': reason, 'queued': queue.count()}
            _log('links_sweep', result)
            return result
        why = why or reason
    with connection.cursor() as cur:
        cur.execute('SELECT pg_try_advisory_lock(%s)', [LOCK_KEY])
        if not cur.fetchone()[0]:
            result = {'skipped': 'another sweep is running', 'queued': queue.count()}
            _log('links_sweep', result)
            return result
    started, repaired, failed, done, gone = time.monotonic(), Counter(), [], 0, 0
    try:
        entries = list(queue.filter(attempts__lt=MAX_ATTEMPTS).order_by('dt_created', 'id')[:limit])
        for entry in entries:
            if time.monotonic() - started > budget_s:
                break
            try:
                with transaction.atomic():
                    repaired.update(refresh_copies(entry.model_name, int(entry.record_id)))
                    Pending.objects.filter(pk=entry.pk).delete()
                done += 1
            except OriginalGone:
                Pending.objects.filter(pk=entry.pk).delete()      # nothing left to copy from
                gone += 1
            except Exception as exc:  # noqa: BLE001 — kept and reported, never dropped
                error = f'{type(exc).__name__}: {exc}'[:500]
                Pending.objects.filter(pk=entry.pk).update(
                    attempts=F('attempts') + 1,
                    metadata={**(entry.metadata or {}), 'last_error': error, 'dt_last_try': _now_ms()})
                failed.append({'pending_id': entry.pk, 'model_name': entry.model_name,
                               'record_id': entry.record_id, 'error': error})
                logger.error('links_sweep: %s #%s failed: %s', entry.model_name, entry.record_id, error)
    finally:
        with connection.cursor() as cur:
            cur.execute('SELECT pg_advisory_unlock(%s)', [LOCK_KEY])
    stuck = list(queue.filter(attempts__gte=MAX_ATTEMPTS).values('id', 'model_name', 'record_id', 'attempts'))
    result = {'why': why or ('forced' if force else ''), 'taken': len(entries), 'done': done,
              'original_gone': gone, 'repaired': dict(sorted(repaired.items())),
              'repaired_total': sum(repaired.values()), 'failed': failed, 'stuck': stuck,
              'queued': queue.count(), 'seconds': round(time.monotonic() - started, 2)}
    _log('links_sweep', result)
    return result


# ── the audit ─────────────────────────────────────────────────────────

def _previous_repairs() -> set:
    """The keys repaired since (and by) the last audit that applied repairs: a key that drifts
    again after them names a writer outside the door."""
    from apps.core.models.log import Log
    last_audit = Log.objects.filter(purpose='alice', action='links_audit').order_by('-id').first()
    keys = set()
    since = 0
    if last_audit is not None:
        details = (last_audit.config or {}).get('details') or {}
        if details.get('applied'):
            keys |= set(details.get('repaired') or {})
        since = last_audit.pk
    for row in Log.objects.filter(purpose='alice', action='links_sweep', pk__gt=since):
        keys |= set(((row.config or {}).get('details') or {}).get('repaired') or {})
    return keys


def audit(*, apply: bool = False, holder: Optional[str] = None) -> dict:
    """Every copy compared with its original, per '<holder>.<bucket>.<field>'. apply repairs the
    drifted declared fields (refresh's own writer); legacy keys and dead copies are only counted."""
    from common.denorm_registry import link_entry
    origins = bucket_origins()
    checked, drifted, repaired = Counter(), Counter(), Counter()
    missing, legacy, dead, undeclared = Counter(), Counter(), Counter(), Counter()
    again_watch = _previous_repairs()
    for model in models_with_refs():
        name = model._meta.model_name
        if holder and name != holder:
            continue
        rows = list(model.objects.filter(refs__has_key='links').values('pk', 'refs'))
        by_bucket: dict = {}
        for row in rows:
            links = (row['refs'] or {}).get('links') if isinstance(row['refs'], dict) else None
            if not isinstance(links, dict):
                continue
            for bucket, elements in links.items():
                if bucket in origins and isinstance(elements, list):
                    by_bucket.setdefault(bucket, []).append((row['pk'], elements))
                elif bucket not in SYNCED_ELSEWHERE and isinstance(elements, list):
                    # A bucket with no declared fields copies nothing; a key beyond the link's own
                    # is a value no writer keeps (an org's quote link holding an old ida as name).
                    for element in elements:
                        for key in (element if isinstance(element, dict) else ()):
                            if key not in LINK_OWN_KEYS:
                                undeclared[f'{name}.{bucket}.{key}'] += 1
        for bucket, held in by_bucket.items():
            if (name, bucket) in DEAD_COPIES:
                dead[f'{name}.{bucket}'] += sum(len(e) for _, e in held)
                continue
            origin = origins[bucket]
            fields, source = declared(origin), origin_model(origin)
            ids = {str(e.get('id')) for _, els in held for e in els if isinstance(e, dict) and e.get('id') is not None}
            numeric = [int(i) for i in ids if i.isdigit()]
            fresh = {str(o.pk): link_entry(o, bucket) for o in source.objects.filter(pk__in=numeric)} if source else {}
            for pk, elements in held:
                row_fresh = {}
                for element in elements:
                    if not isinstance(element, dict) or element.get('id') is None:
                        continue
                    current = fresh.get(str(element.get('id')))
                    if current is None:
                        missing[f'{name}.{bucket}'] += 1
                        continue
                    for key in element:
                        if key not in fields and key not in LINK_OWN_KEYS:
                            legacy[f'{name}.{bucket}.{key}'] += 1
                    for f in fields:
                        if f in element:
                            checked[f'{name}.{bucket}.{f}'] += 1
                            if element[f] != current.get(f):
                                drifted[f'{name}.{bucket}.{f}'] += 1
                                row_fresh[str(element['id'])] = current
                if apply and row_fresh:
                    for f in _write_holder(model, pk, bucket, row_fresh, fields):
                        repaired[f'{name}.{bucket}.{f}'] += 1
    result = {
        'applied': apply,
        'checked': dict(sorted(checked.items())), 'drifted': dict(sorted(drifted.items())),
        'repaired': dict(sorted(repaired.items())),
        'original_missing': dict(sorted(missing.items())),
        'legacy_keys': dict(sorted(legacy.items())), 'legacy_policy': LEGACY_KEYS,
        'dead_copies': dict(sorted(dead.items())),
        'undeclared': dict(sorted(undeclared.items())),
        'drifting_again': sorted(k for k in drifted if k in again_watch),
        'totals': {'checked': sum(checked.values()), 'drifted': sum(drifted.values()),
                   'repaired': sum(repaired.values()), 'original_missing': sum(missing.values()),
                   'legacy_keys': sum(legacy.values()), 'dead_copies': sum(dead.values()),
                   'undeclared': sum(undeclared.values())},
    }
    _log('links_audit', result)
    return result
