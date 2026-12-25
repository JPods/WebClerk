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
records (Contact.rebuild_communication_cache, the one writer; L1-001). Stored orgs.refs.links.contact is a dead copy (the org's GET serves
its own, contact_linking.served_contact_links): left, and counted by the audit (DEAD_COPIES).

The stack: a Pending, purpose links-refresh, naming the ORIGINAL (model_name, record_id) and the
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
#: (a) keys outside a bucket's declared fields (Bill, 2026-11-29: "yes"): 'normalize' — an element
#: carrying one is fixed to the declared shape by the audit's apply, and a legacy key goes only when
#: its value is recoverable from the original; one that is not is kept and reported. 'report' leaves
#: them all.
LEGACY_KEYS = 'normalize'
#: (b) the nightly audit reports; --apply stays a person's choice.
AUDIT_APPLIES_NIGHTLY = False
#: (d) copies the server no longer serves (an org's GET serves its own contacts): never rewritten
#: by the sweep; the audit's apply clears them (Bill, 2026-11-29). No writer stores them any more.
DEAD_COPIES = frozenset({('orgbase', 'contact')})
#: (e) keys in a bucket that declares no copy which the audit's apply clears, keeping {id}: the
#: stale document names and idas no writer keeps (Bill, 2026-11-29). Any other such key is reported.
CLEARED_UNDECLARED = frozenset({'name', 'ida'})
#: Links to a record that no longer exists (Bill, 2026-11-29: "Remove: 439 links point at records
#: that no longer exist"): 'remove' — the audit's apply takes the element off and logs which holder
#: lost which ids. Gone means no row at all (the model's base manager, no role, no filter); a bucket
#: whose model cannot be resolved, or an id that is not a number, is reported and never pruned.
#: 'report' leaves them.
MISSING_ORIGINALS = 'remove'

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

def _elements(value) -> list:
    """A bucket's elements: a list of {id, …}, or one {id, …} held as a dict (a document's org
    snapshot, denormalize_org_links)."""
    if isinstance(value, list):
        return [e for e in value if isinstance(e, dict)]
    if isinstance(value, dict) and 'id' in value:
        return [value]
    return []


def _map_bucket(refs: dict, bucket: str, fn) -> tuple[dict, bool]:
    """refs with fn(element) applied to each element of the bucket, in the bucket's own shape;
    fn returns the element itself when it leaves it unchanged."""
    links = refs.get('links') if isinstance(refs.get('links'), dict) else {}
    current = links.get(bucket)
    if isinstance(current, dict):
        new = fn(current) if 'id' in current else current
        changed, value = new is not current, new
    elif isinstance(current, list):
        value = [fn(e) if isinstance(e, dict) else e for e in current]
        changed = any(a is not b for a, b in zip(value, current))
    else:
        return refs, False
    if not changed:
        return refs, False
    return {**refs, 'links': {**links, bucket: value}}, True


def _repair(refs: dict, bucket: str, fresh: dict, fields: list) -> tuple[dict, list]:
    """refs with the declared fields of `bucket` elements whose id has an entry in `fresh`
    ({id: link_entry}) set from it; returns (new refs, [field changed, …])."""
    changed: list = []

    def fix(element):
        source = fresh.get(str(element.get('id')))
        if source is None:
            return element
        moved = [f for f in fields if f in element and element[f] != source.get(f)]
        if not moved:
            return element
        changed.extend(moved)
        return {**element, **{f: source.get(f) for f in moved}}
    refs, _ = _map_bucket(refs, bucket, fix)
    return refs, changed


def _write(holder, pk, change) -> object:
    """change(refs) -> (new refs, result) under the holder's row lock; written, version bumped (a
    form holding it reloads first, as a link side is, reciprocal_links), only when refs changed.
    An update, not a save: nothing it writes goes on the stack."""
    with transaction.atomic():
        row = holder.objects.select_for_update().filter(pk=pk).values('refs').first()
        if row is None or not isinstance(row['refs'], dict):
            return None
        refs, result = change(row['refs'])
        if refs is not row['refs']:
            update = {'refs': refs}
            if any(f.name == 'version' for f in holder._meta.concrete_fields):
                update['version'] = F('version') + 1
            holder.objects.filter(pk=pk).update(**update)
    return result


def _write_holder(holder, pk, bucket: str, fresh: dict, fields: list) -> list:
    """Repair one holder's elements of `bucket` (_repair)."""
    return _write(holder, pk, lambda refs: _repair(refs, bucket, fresh, fields)) or []


def _recoverable(key: str, value, original, current: dict) -> bool:
    """Whether a legacy key's value can be read again from the original: empty; or the original's
    field of that name, or what its link now gives, holds it; or another of its fields holds it,
    when the value is long enough (3+) not to match by chance (an address's 'name' is its
    address_type, an item link's 'code' its ida)."""
    if value in (None, '', [], {}):
        return True
    text = str(value)
    if str(getattr(original, key, object())) == text or text in {str(v) for v in current.values()}:
        return True
    if len(text) < 3:
        return False
    return any(str(getattr(original, f.attname, None)) == text for f in type(original)._meta.concrete_fields)


def _normalized(element: dict, current: dict, original, fields: list) -> tuple[dict, list, list]:
    """The element in its declared shape: {id, the link's own keys, every declared field from the
    original}, a legacy key kept only when its value is not recoverable. (element, dropped, kept)."""
    out = {'id': element['id']}
    dropped, kept = [], []
    for key, value in element.items():
        if key in LINK_OWN_KEYS:
            out[key] = value
        elif key not in fields:
            (dropped if _recoverable(key, value, original, current) else kept).append(key)
            if key in kept:
                out[key] = value
    out.update({f: current.get(f) for f in fields})
    return out, dropped, kept


#: A contact's computed fields read its own refs.links cache of these (Contact._primary_value).
CACHED_KINDS = ('phone', 'address', 'domain')


def fresh_entry(obj, bucket: str) -> dict:
    """The link element an original gives now (link_entry), read from its sources. A contact's
    phone, address_full and domain come from its own refs.links cache, itself a copy: a cache that
    went stale outside the door would hide drift one level down (a report counted 3 where the repair
    then found 4, 2026-11-29). The primary Phone, Address and Domain records are overlaid on a copy
    of the contact first, built by the contact's own cache builder; the stored contact is untouched."""
    import copy
    from apps.core.models import Contact
    from common.denorm_registry import link_entry
    if not isinstance(obj, Contact):
        return link_entry(obj, bucket)
    kinds = Contact._communication_kinds()
    current = copy.copy(obj)
    refs = copy.deepcopy(obj.refs) if isinstance(obj.refs, dict) else {}
    links = refs.setdefault('links', {}) if isinstance(refs.get('links', {}), dict) else {}
    for kind in CACHED_KINDS:
        model_cls, pointer, build = kinds[kind]
        target = getattr(obj, pointer, None)
        record = model_cls.objects.filter(pk=target).first() if target else None
        if record is None:
            continue
        rows = [r for r in (links.get(kind) or []) if not (isinstance(r, dict) and r.get('id') == target)]
        links[kind] = [build(record)] + rows
    refs['links'] = links
    current.refs = refs
    return link_entry(current, bucket)


class OriginalGone(Exception):
    pass


def refresh_copies(origin: str, pk: int) -> Counter:
    """Every copy of this original made current: {'<holder>.<bucket>.<field>': elements repaired}."""
    model = origin_model(origin)
    obj = model.objects.filter(pk=pk).first() if model is not None else None
    if obj is None:
        raise OriginalGone(f'{origin} #{pk} no longer exists')
    fields, out = declared(origin), Counter()
    for bucket in buckets_for(origin):
        fresh = {str(pk): fresh_entry(obj, bucket)}
        naming = (Q(**{f'refs__links__{bucket}__contains': [{'id': pk}]})
                  | Q(**{f'refs__links__{bucket}__contains': [{'id': str(pk)}]})
                  | Q(**{f'refs__links__{bucket}__id': pk})           # one snapshot held as a dict
                  | Q(**{f'refs__links__{bucket}__id': str(pk)}))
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
    drifted declared fields (refresh's own writer); with LEGACY_KEYS 'normalize' it fixes an element
    carrying a legacy key to the declared shape (a key that is not recoverable is kept and reported);
    it clears DEAD_COPIES and the CLEARED_UNDECLARED keys of buckets that declare no copy."""
    origins = bucket_origins()
    checked, drifted, repaired = Counter(), Counter(), Counter()
    missing, legacy, dead, undeclared = Counter(), Counter(), Counter(), Counter()
    dropped, kept, cleared, normalized = Counter(), Counter(), Counter(), Counter()
    removed, unresolved, odd_ids = Counter(), Counter(), Counter()
    pruned_trace: dict = {}
    again_watch = _previous_repairs()
    normalize = apply and LEGACY_KEYS == 'normalize'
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
            for bucket, value in links.items():
                elements = _elements(value)
                if not elements or bucket in SYNCED_ELSEWHERE:
                    continue
                if bucket in origins:
                    by_bucket.setdefault(bucket, []).append((row['pk'], elements))
                    continue
                # A bucket with no declared fields copies nothing; a key beyond the link's own is a
                # value no writer keeps (an org's quote link holding an old ida as name).
                found = [k for e in elements for k in e if k not in LINK_OWN_KEYS]
                for key in found:
                    undeclared[f'{name}.{bucket}.{key}'] += 1
                if apply and any(k in CLEARED_UNDECLARED for k in found):
                    def clear(refs, bucket=bucket):
                        gone = []

                        def strip(element):
                            drop = [k for k in element if k in CLEARED_UNDECLARED]
                            if not drop:
                                return element
                            gone.extend(drop)
                            return {k: v for k, v in element.items() if k not in CLEARED_UNDECLARED}
                        return _map_bucket(refs, bucket, strip)[0], gone
                    for key in _write(model, row['pk'], clear) or []:
                        cleared[f'{name}.{bucket}.{key}'] += 1
        for bucket, held in by_bucket.items():
            if (name, bucket) in DEAD_COPIES:
                dead[f'{name}.{bucket}'] += sum(len(e) for _, e in held)
                if apply:
                    def drop_bucket(refs, bucket=bucket):
                        links = {k: v for k, v in (refs.get('links') or {}).items() if k != bucket}
                        return {**refs, 'links': links}, True
                    for pk, elements in held:
                        if _write(model, pk, drop_bucket):
                            cleared[f'{name}.{bucket}'] += len(elements)
                continue
            origin = origins[bucket]
            fields, source = declared(origin), origin_model(origin)
            if source is None:                 # cannot say what is gone: reported, never pruned
                unresolved[f'{name}.{bucket}'] += sum(len(e) for _, e in held)
                continue
            ids = {str(e.get('id')) for _, els in held for e in els if e.get('id') is not None}
            numeric = [int(i) for i in ids if i.isdigit()]
            # Every row, whatever a role sees or a manager filters: gone means no row.
            objects = {str(o.pk): o for o in source._base_manager.filter(pk__in=numeric)}
            fresh = {k: fresh_entry(o, bucket) for k, o in objects.items()}
            for pk, elements in held:
                row_fresh, row_legacy, row_gone = {}, False, set()
                for element in elements:
                    if element.get('id') is None:
                        continue
                    key = str(element.get('id'))
                    if not key.isdigit():
                        odd_ids[f'{name}.{bucket}'] += 1
                        continue
                    current = fresh.get(key)
                    if current is None:
                        missing[f'{name}.{bucket}'] += 1
                        row_gone.add(key)
                        continue
                    for key in element:
                        if key not in fields and key not in LINK_OWN_KEYS:
                            legacy[f'{name}.{bucket}.{key}'] += 1
                            row_legacy = True
                    for f in fields:
                        if f in element:
                            checked[f'{name}.{bucket}.{f}'] += 1
                            if element[f] != current.get(f):
                                drifted[f'{name}.{bucket}.{f}'] += 1
                                row_fresh[str(element['id'])] = current
                if not apply:
                    continue
                if row_gone and MISSING_ORIGINALS == 'remove':
                    def prune(refs, bucket=bucket, row_gone=row_gone):
                        taken = []

                        def keep(element):
                            return not (isinstance(element, dict) and str(element.get('id')) in row_gone)
                        links = refs.get('links') if isinstance(refs.get('links'), dict) else {}
                        value = links.get(bucket)
                        if isinstance(value, dict):
                            if keep(value):
                                return refs, taken
                            taken.append(value.get('id'))
                            return {**refs, 'links': {k: v for k, v in links.items() if k != bucket}}, taken
                        if not isinstance(value, list):
                            return refs, taken
                        left = [e for e in value if keep(e)]
                        taken = [e.get('id') for e in value if not keep(e)]
                        if not taken:
                            return refs, taken
                        return {**refs, 'links': {**links, bucket: left}}, taken
                    taken = _write(model, pk, prune) or []
                    if taken:
                        removed[f'{name}.{bucket}'] += len(taken)
                        pruned_trace.setdefault((name, bucket), {})[str(pk)] = taken
                if row_fresh:                     # drift first, so the counts say what was stale
                    for f in _write_holder(model, pk, bucket, row_fresh, fields):
                        repaired[f'{name}.{bucket}.{f}'] += 1
                if normalize and row_legacy:
                    def shape(refs, bucket=bucket, fields=fields):
                        notes = {'dropped': [], 'kept': [], 'n': 0}

                        def fix(element):
                            key = str(element.get('id'))
                            if key not in fresh or all(k in fields or k in LINK_OWN_KEYS for k in element):
                                return element
                            out, gone, stay = _normalized(element, fresh[key], objects[key], fields)
                            notes['dropped'] += gone
                            notes['kept'] += stay
                            if out == element:
                                return element
                            notes['n'] += 1
                            return out
                        return _map_bucket(refs, bucket, fix)[0], notes
                    notes = _write(model, pk, shape) or {'dropped': [], 'kept': [], 'n': 0}
                    for key in notes['dropped']:
                        dropped[f'{name}.{bucket}.{key}'] += 1
                    for key in notes['kept']:
                        kept[f'{name}.{bucket}.{key}'] += 1
                    normalized[f'{name}.{bucket}'] += notes['n']
    if pruned_trace:
        from apps.core.models.log import Log
        for (holder_name, bucket), records in sorted(pruned_trace.items()):
            Log.write('audit', 'links_pruned', model_name=holder_name, name=f'refs.links.{bucket}',
                      changes={f'refs.links.{bucket}': {'removed': records}},
                      details={'why': 'the linked record no longer exists', 'records': len(records),
                               'links': sum(len(v) for v in records.values())})
    result = {
        'applied': apply,
        'checked': dict(sorted(checked.items())), 'drifted': dict(sorted(drifted.items())),
        'repaired': dict(sorted(repaired.items())),
        'original_missing': dict(sorted(missing.items())), 'missing_policy': MISSING_ORIGINALS,
        'removed': dict(sorted(removed.items())),
        'unresolved_buckets': dict(sorted(unresolved.items())),
        'ids_not_numbers': dict(sorted(odd_ids.items())),
        'legacy_keys': dict(sorted(legacy.items())), 'legacy_policy': LEGACY_KEYS,
        'normalized': dict(sorted((k, v) for k, v in normalized.items() if v)),
        'legacy_dropped': dict(sorted(dropped.items())),
        'legacy_kept_unrecoverable': dict(sorted(kept.items())),
        'dead_copies': dict(sorted(dead.items())),
        'undeclared': dict(sorted(undeclared.items())),
        'cleared': dict(sorted(cleared.items())),
        'drifting_again': sorted(k for k in drifted if k in again_watch),
        'totals': {'checked': sum(checked.values()), 'drifted': sum(drifted.values()),
                   'repaired': sum(repaired.values()), 'original_missing': sum(missing.values()),
                   'legacy_keys': sum(legacy.values()), 'legacy_dropped': sum(dropped.values()),
                   'legacy_kept_unrecoverable': sum(kept.values()), 'dead_copies': sum(dead.values()),
                   'undeclared': sum(undeclared.values()), 'cleared': sum(cleared.values()),
                   'removed': sum(removed.values()), 'unresolved_buckets': sum(unresolved.values()),
                   'ids_not_numbers': sum(odd_ids.values())},
    }
    _log('links_audit', result)
    return result
