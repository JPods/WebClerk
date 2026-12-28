"""What named a record merged away names the one kept, or the merge is refused whole (L1-038).

A merge deletes its losers, so whatever names a loser is given the winner first. Where a record can
name an organization or a contact is answered by one registry, ``bundle_references.references``: it reads
every column and every JSON value of a row by the rules of our names (customer_id, reps[].rep_id,
applies_to.customers, refs.links.<kind>, a record_id beside its model_name), so a new pointer under a
known kind of name is followed without a line here, and one under an unknown name fails a test
(tests/test_merge_moves_every_pointer.py).

record_dedup calls, all in one transaction:

    mergeable(model)                 the kinds that merge at all; the duplicate search asks it too
    found = refuse(losers)           what may not be moved stops the merge, before anything is written
    reached = follow(found, ...)     each row that names the loser names the winner
    delete_record(loser)
    take_reached, take_links         a person's own email, phone, address and domain records, after the
                                     delete, because an address belongs to one contact at a time
    settle_refresh                   the loser's place on the links-refresh stack
    refuse_if_still_named            nothing names a loser now, or none of it happened

Every table but the log is read once, for all the losers together, and in it only the columns where the
registry places an organization or a person (_columns). The last check reads again only the rows written
since the first (their xmin), so it costs next to nothing and still sees every write, whoever made it.
Reading grows with the database: record_dedup.merge_or_queue gives a long one to celery.

What may not be moved:
  - a name on a posted document or its lines, or on a ledger row or journal batch: those are locked
    and are not rewritten. For an organization this is the delete guard's rule and words (Bill, Q558).
    For a contact it is an open question for Bill, so it is refused.
  - a name on a signed checklist: what was signed is kept with its hash.
  - a record that another must have (a person's hours, their AI conversations: on_delete PROTECT).

A merge says two records were one all along; it changes no price and no address on a document. JSON
is updated in place, not saved through the door, which would price and address the row again; and the
name kept beside an id in a document (company.name, reps[].name) stays as it was written.
"""
from __future__ import annotations

from typing import Dict, Iterator, List, Optional, Tuple

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, models, transaction
from django.db.models import F, Q
from django.db.models.expressions import RawSQL

from apps.core.services.bundle_references import _CONTACT, _ORG, Reference, kind, references
from apps.core.services.door import Refused, resolve_model

#: The kinds of record a merge may delete, and so the kinds the duplicate search looks at. Two entries for
#: one organization or one person are a slip of typing. Everything else is refused: a document, a line, a
#: payment and a ledger row are each money or goods that moved, and a payment outlives its document (Bill);
#: an item is stock; a Setting or an account is chosen by its name.
MERGEABLE = ('customer', 'vendor', 'manufacturer', 'rep', 'employee', 'other_org', 'contact')

#: Never rewritten, nor do they hold a merge. What happened stays as it was written; a token is a
#: sign-in of the login that is gone.
LEFT = frozenset({'log', 'gljournal', 'outstandingtoken', 'stagingrow', 'sourcefile', 'columnmap'})
#: Another system's own words: an id in them is that system's.
OUTSIDE = frozenset({('bundle', 'payload'), ('bundle', 'response'), ('bundle', 'maps'), ('cash', 'gateway_response'),
                     ('audit', 'changes'), ('audit', 'conflicts')})
#: What an earlier merge deleted, kept as it was.
MERGED = 'config.merged_records'
#: A person's own records of how to reach them.
REACHED_BY = ('email', 'phone', 'address', 'domain')
#: Lists of who is on something: one place each. A list of stamps (updated_by) keeps every entry.
ROSTERS = ('assigned_to', 'put_to')
#: JSON columns that name neither an organization nor a person: figures. (commission names reps, count its counter.)
FIGURES_ONLY = frozenset({'totals', 'cost', 'price', 'quantity', 'physical', 'tax', 'metrics', 'financial', 'finance',
                          'stats', 'relationship_stats', 'measure', 'costs'})
#: Who made, changed or remarked on a row: people, never an organization. A Report's metadata lists what used it.
PEOPLE_ONLY = frozenset({'metadata', 'comments', 'updated_by', 'created_by'})

Found = List[Tuple[type, int]]


def mergeable(model_name: str) -> Tuple[type, str]:
    """(the model, its name), or Refused for a kind of record that is not merged."""
    Model, name, _norm = resolve_model(model_name or '')
    if Model not in {resolve_model(key)[0] for key in MERGEABLE}:
        from apps.core.services.field_leaves import canonical_key
        spelled = canonical_key(name) or name
        raise Refused(409, 'kind_not_merged',
                      f'{spelled} records are not merged. Only organizations and contacts are: '
                      f"{', '.join(MERGEABLE)}. A merge deletes records, and a document, payment, line, ledger row or "
                      f'item holds money or stock that would go with it. If this one was entered twice, open the '
                      f'extra one and correct it there: cancel the document, reverse or remove the payment, or make '
                      f'the record inactive (is_active off).',
                      {'model_name': spelled, 'mergeable': list(MERGEABLE)})
    return Model, name


def _label(obj) -> str:
    return obj._meta.concrete_model._meta.label


def _is_contact(obj) -> bool:
    return _label(obj) == _CONTACT


def _columns(model, label: str) -> List[str]:
    """The JSON columns of ``model`` that may name an organization, or a contact (``label``).
    tests/test_merge_moves_every_pointer.py holds this to every place the registry finds."""
    name = model._meta.model_name
    skipped = FIGURES_ONLY if label == _CONTACT or name == 'report' else FIGURES_ONLY | PEOPLE_ONLY
    return [f.name for f in model._meta.concrete_fields
            if isinstance(f, models.JSONField) and (name, f.name) not in OUTSIDE and f.name not in skipped]


def _may_name(model, label: str, pks: List[int]) -> Optional[Q]:
    """The rows worth reading: a column that could hold one of these ids does, or a JSON value is one."""
    q = Q()
    for f in model._meta.concrete_fields:
        if f.primary_key:
            continue
        if f.is_relation:
            if f.related_model._meta.concrete_model._meta.label == label and f.target_field.primary_key:
                q |= Q(**{f'{f.attname}__in': pks})
        elif isinstance(f, models.IntegerField) and (f.name.endswith(('_id', '_by')) or kind(f.name)):
            q |= Q(**{f'{f.name}__in': pks})
        elif isinstance(f, (models.CharField, models.TextField)) and f.name.endswith('_id'):
            q |= Q(**{f'{f.name}__in': [str(pk) for pk in pks]})
    held = [f'"{model._meta.db_table}"."{model._meta.get_field(name).column}"' for name in _columns(model, label)]
    if held:
        # The digits are sought in the columns' text first, which is quicker than walking the JSON; CASE keeps the order.
        texts = f"concat_ws(' ', {', '.join(held)})"
        path = '$.** ? (' + ' || '.join(f'@ == {pk} || @ == "{pk}"' for pk in pks) + ')'
        q |= Q(RawSQL(f"CASE WHEN {' OR '.join([f'strpos({texts}, %s) > 0'] * len(pks))} "
                      f"THEN {' OR '.join([f'jsonb_path_exists({c}, %s::jsonpath)' for c in held])} ELSE false END",
                      [*(str(pk) for pk in pks), *[path] * len(held)], output_field=models.BooleanField()))
    return q or None


def rows_to_read() -> int:
    """About how many rows ``refuse`` reads, by PostgreSQL's own count."""
    from apps.core.services.links_sync import concrete_models_with
    tables = [m._meta.db_table for m in concrete_models_with('id') if m._meta.model_name not in LEFT]
    with connection.cursor() as cursor:
        cursor.execute('SELECT coalesce(sum(greatest(reltuples, 0)), 0)::bigint FROM pg_class '
                       'WHERE oid = ANY(SELECT to_regclass(quote_ident(t)) FROM unnest(%s::text[]) t)', [tables])
        return cursor.fetchone()[0]


def pointers(model, row: dict, label: str, pk: int) -> List[Reference]:
    """Each place in ``row`` that names this organization or contact."""
    name, out = model._meta.model_name, []
    for ref in references(model._meta.label, row):
        column, value = ref.path.split('.')[0], ref.value
        if (ref.label != label or ref.by_uuid or not ref.sure or (name, column) in OUTSIDE
                or ref.path.startswith(MERGED)):
            continue
        if type(value) is int:
            if value != pk:
                continue
        elif not isinstance(value, str) or value != str(pk) or name == 'connection':
            continue                              # a Connection's own texts are account numbers elsewhere
        out.append(ref)
    return out


def _naming(objs, since: Optional[str] = None, again: Found = ()) -> Iterator[Tuple[type, dict, Dict[int, List[Reference]]]]:
    """(model, row, {pk: where}) for every row that names one of ``objs``, records of one kind, but
    their own. ``since`` (now): only rows written after it, and those of ``again``."""
    from apps.core.services.links_sync import concrete_models_with
    label, pks = _label(objs[0]), sorted(int(obj.pk) for obj in objs)
    for model in concrete_models_with('id'):
        may = None if model._meta.model_name in LEFT else _may_name(model, label, pks)
        if may is None:
            continue
        rows = model._base_manager.filter(may)
        if since is not None:
            rows = model._base_manager.filter(pk__in={*_written(model, since), *(pk for m, pk in again if m is model)}).filter(may)
        # The ids first and at once: a server-side cursor would keep PostgreSQL from reading in parallel.
        ids = sorted(rows.values_list('pk', flat=True))
        for at in range(0, len(ids), 500):
            for row in model._base_manager.filter(pk__in=ids[at:at + 500]).order_by('pk').values():
                found = {pk: refs for pk in pks if not (model._meta.label == label and row['id'] == pk)
                         and (refs := pointers(model, row, label, pk))}
                if found:
                    yield model, row, found


def now() -> str:
    """The oldest transaction still open, ours among them: a row it or a later one wrote is new."""
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_snapshot_xmin(pg_current_snapshot())::xid::text')
        return cursor.fetchone()[0]


def _written(model, since: str) -> List[int]:
    """The ids of the rows of ``model`` written since: read from the rows' heads, no JSON opened."""
    with connection.cursor() as cursor:
        cursor.execute(f'SELECT id FROM "{model._meta.db_table}" WHERE age(xmin) <= age(%s::xid)', [since])
        return [pk for (pk,) in cursor.fetchall()]


def _header_of(model) -> Optional[models.Field]:
    """A document line's link to its document."""
    from apps.transactions.models.base_line_model import BaseLineCore
    if not issubclass(model, BaseLineCore):
        return None
    return next((f for f in model._meta.concrete_fields if f.is_relation and f.remote_field.on_delete is models.CASCADE
                 and any(g.name == 'dt_journaled' for g in f.related_model._meta.concrete_fields)), None)


def _locked(model, row: dict) -> str:
    """What the row is when it may not be rewritten ('posted invoices'), or ''."""
    name, plural = model._meta.model_name, str(model._meta.verbose_name_plural)
    if name in ('ledger', 'journalbatch'):
        return plural
    if row.get('dt_journaled'):
        return f'posted {plural}'
    header = _header_of(model)
    if header is not None and header.related_model._base_manager.filter(
            pk=row[header.attname], dt_journaled__gt=0).exists():
        return f'{plural} of posted documents'
    if name == 'questionanswer':
        from apps.docs.services.checklists import is_signed
        if is_signed(model(**row)):
            return 'signed checklist entries'
    return ''


def _must_have(model, found: List[Reference]) -> bool:
    fields = {f.attname: f for f in model._meta.concrete_fields if f.is_relation}
    return any(ref.path in fields and fields[ref.path].remote_field.on_delete is models.PROTECT for ref in found)


def refuse(losers) -> Dict[int, Found]:
    """Refused, with nothing written, when what names a loser may not be moved to another; else, for
    each loser, the rows that name it."""
    key = losers[0]._meta.model_name
    if not _is_contact(losers[0]):
        from apps.transactions.services import org_delete_guard
        for loser in losers:
            try:
                org_delete_guard.refuse_delete_with_business(type(loser), loser)
            except org_delete_guard.OrgHasPostedBusiness as e:
                raise Refused(409, 'merge_refused', str(e), {'model_name': key, 'id': loser.pk}) from e
            except org_delete_guard.OrgHasOpenBusiness:
                pass                              # open business moves to the winner, still open
    out: Dict[int, Found] = {loser.pk: [] for loser in losers}
    held: Dict[int, Dict[str, List[str]]] = {}
    for model, row, found in _naming(losers):
        locked = _locked(model, row)
        for pk, refs in found.items():
            why = locked or (str(model._meta.verbose_name_plural) if _must_have(model, refs) else '')
            if why:
                held.setdefault(pk, {}).setdefault(why, []).append(f"{row.get('ida') or '#%s' % row['id']} {refs[0].path}")
            out[pk].append((model, row['id']))
    for pk, whys in held.items():
        listed = '; '.join(f"{len(rows)} {why} ({', '.join(rows[:5])}{', …' if len(rows) > 5 else ''})"
                           for why, rows in sorted(whys.items()))
        person = (' Whether a person named on a posted record may be merged is not decided yet, so it is refused.'
                  if _is_contact(losers[0]) and any('posted' in why for why in whys) else '')
        raise Refused(409, 'merge_refused',
                      f'{key} #{pk} is named on {listed}, which a merge does not rewrite. Nothing was merged.{person} '
                      f'Keep this one and merge the other into it, or make it inactive (is_active off).',
                      {'model_name': key, 'id': pk})
    return out


def refuse_if_still_named(losers, since: str, found: Dict[int, Found]) -> None:
    """The merge's own check of its work: a name it left would be a pointer to nothing. It reads
    the rows ``refuse`` found, and every row written since; the others were read already, as they are."""
    key, left = losers[0]._meta.model_name, {}
    for model, row, found in _naming(losers, since, [row for rows in found.values() for row in rows]):
        for pk, refs in found.items():
            left.setdefault(pk, []).extend(f"{model._meta.model_name} #{row['id']} {ref.path}" for ref in refs)
    for pk, places in left.items():
        raise Refused(409, 'merge_incomplete',
                      f"{key} #{pk} is still named on {', '.join(places[:5])}"
                      f"{', …' if len(places) > 5 else ''}. Nothing was merged. Correct those records, then merge again.",
                      {'model_name': key, 'id': pk, 'named_on': places[:50]})


def follow(found: Found, loser, winner) -> Dict[str, List[int]]:
    """Each row found names ``winner``. Returns the ids of a contact's own email, phone, address and
    domain records, for ``take_reached`` once the loser is gone."""
    reached: Dict[str, List[int]] = {}
    for model, pk in found:
        try:
            with transaction.atomic():
                _move(model, pk, loser, winner, reached)
        except IntegrityError as e:
            raise _both_have(model, pk, loser, winner) from e
        except (ValidationError, ValueError) as e:
            why = '; '.join(e.messages) if isinstance(e, ValidationError) else str(e)
            raise Refused(409, 'merge_refused', f'{model._meta.model_name} #{pk} names {loser._meta.model_name} #{loser.pk} '
                          f'and could not take #{winner.pk} in its place: {why} Nothing was merged.',
                          {'model_name': model._meta.model_name, 'id': pk}) from e
    return reached


def _both_have(model, pk, loser, winner, twin=None) -> Refused:
    name = model._meta.model_name
    return Refused(409, 'merge_both_have',
                   f'#{winner.pk} already has the {name} that #{loser.pk} has (#{pk}{f", like #{twin}" if twin else ""}), and '
                   f'only one may be kept. Nothing was merged. Change or delete one of the two, then merge again.',
                   {'model_name': name, 'id': pk})


def _move(model, pk, loser, winner, reached) -> None:
    name = model._meta.model_name
    row = model._base_manager.select_for_update(of=('self',)).filter(pk=pk).values().first()
    found = pointers(model, row, _label(loser), loser.pk) if row else []
    own = model._meta.label == _label(winner) and pk == winner.pk
    columns, changed = {}, set()
    for ref in found:
        column, value = ref.path.split('.')[0], str(winner.pk) if isinstance(ref.value, str) else winner.pk
        if not isinstance(model._meta.get_field(column), models.JSONField):
            columns[column] = None if own else value        # the winner is not its own rep
            continue
        changed.add(column)
        if _is_link(ref):
            continue                                        # rebuilt below, with what it copies
        if own and column == 'relations':
            ref.leave_out()                                 # nor its own parent
        elif ref.among is not None and _once(ref) and any(_id_of(e) == str(winner.pk) for e in ref.among):
            ref.leave_out()
        else:
            ref.put(value)
    if any(_is_link(ref) for ref in found):
        row['refs'] = _links_renamed(row['refs'], {ref.path.split('.')[2] for ref in found if _is_link(ref)}, loser, winner, own)
    _write(model, pk, {c: row[c] for c in changed}, columns, loser, winner, reached)


def _is_link(ref: Reference) -> bool:
    return ref.path.startswith('refs.links.') and ref.path.count('.') == 3 and ref.path.endswith('.id')


def _once(ref: Reference) -> bool:
    """Whether the list the id stands in has one place for each: bare ids, or a roster."""
    parts = ref.path.split('.')
    return parts[-1] not in ('id', 'pk') or parts[-2] in ROSTERS


def _id_of(entry) -> str:
    return str(entry.get('id')) if isinstance(entry, dict) else str(entry)


def _write(model, pk, envelopes: dict, columns: dict, loser, winner, reached) -> None:
    from apps.transactions.models.base_line_model import BaseLineCore
    name, mine = model._meta.model_name, model._base_manager.filter(pk=pk)
    if name == 'setting':                         # its own save checks it and clears what is cached of it
        setting = mine.get()
        for field, value in {**envelopes, **columns}.items():
            setattr(setting, field, value)
        if columns:
            twin = (model._base_manager.filter(purpose=setting.purpose, parent_model=setting.parent_model, name=setting.name,
                                               scope=setting.scope, is_active=True, **columns).exclude(pk=pk).first())
            if twin and setting.is_active:
                raise _both_have(model, pk, loser, winner, twin.pk)
        setting.save()
        return
    if envelopes:
        bump = {'version': F('version') + 1} if any(f.name == 'version' for f in model._meta.concrete_fields) else {}
        mine.update(**envelopes, **bump)          # a form holding the row reloads before it saves
    if name in REACHED_BY and _is_contact(loser) and 'contact_id' in columns:
        reached.setdefault(name, []).append(pk)
        columns = {c: v for c, v in columns.items() if c != 'contact_id'}
    if not columns:
        return
    if name == 'pending' and _is_refresh(mine.get()):
        return                                    # settle_refresh, once the loser is gone
    if name == 'pending' or issubclass(model, BaseLineCore):
        mine.update(**columns)                    # a line as its header does it (_cascade_parties_to_lines),
        return                                    # no figure worked again; a Pending not applied again
    row = mine.get()
    if name == 'lesson' and _lesson_joined(row, columns['contact_id']):
        return
    if name == 'linkageentry' and _linkage_joined(row, loser, winner):
        return
    for column, value in columns.items():
        setattr(row, column, value)
    _org_snapshot(row)
    row.save()


def _is_refresh(row) -> bool:
    from apps.core.models.pending import LINKS_REFRESH_PURPOSE
    return row.purpose == LINKS_REFRESH_PURPOSE and not row.dt_processed


def _lesson_joined(lesson, contact_id: int) -> bool:
    """Two lessons about one person and one subject are one: seen as often as both, with the newer's
    words, and the older's details where the newer has none."""
    twin = type(lesson)._base_manager.select_for_update().filter(
        agent=lesson.agent, contact_id=contact_id, subject_type=lesson.subject_type, subject_key=lesson.subject_key).first()
    if twin is None:
        return False
    old, new = sorted((twin, lesson), key=lambda x: x.dt_last_updated or 0)
    configs = [x.config if isinstance(x.config, dict) else {} for x in (old, new)]
    details = [c.get('details') if isinstance(c.get('details'), dict) else {} for c in configs]
    twin.config = {**configs[0], **configs[1], 'details': {**details[0], **details[1]}}
    twin.summary = new.summary or old.summary
    twin.observation_count = (old.observation_count or 0) + (new.observation_count or 0)
    twin.dt_last_interaction = max(old.dt_last_interaction or 0, new.dt_last_interaction or 0)
    twin.dt_last_updated = new.dt_last_updated
    lesson.delete()
    twin.save()
    return True


def _linkage_joined(entry, loser, winner) -> bool:
    """A record is in one linkage group: beside the winner in the same group the loser's entry is a
    repeat; in another, a person says which group it is."""
    twin = next((e for e in type(entry)._base_manager.filter(record_id=winner.pk).exclude(pk=entry.pk)
                 if kind(e.model_name) == _label(winner)), None)
    if twin is None:
        return False
    if twin.group_id != entry.group_id:
        raise _both_have(type(entry), entry.pk, loser, winner, twin.pk)
    entry.delete()
    return True


def settle_refresh(loser, winner) -> None:
    """The loser's open links-refresh entry is the winner's: one entry a record, its fields joined."""
    from apps.core.models.pending import LINKS_REFRESH_PURPOSE, Pending
    from apps.core.services.links_sync import origin_key
    origin = origin_key(type(winner))
    mine = Pending.objects.filter(purpose=LINKS_REFRESH_PURPOSE, model_name=origin, dt_processed=0)
    entry = mine.filter(record_id=str(loser.pk)).first()
    if entry is None:
        return
    kept = mine.filter(record_id=str(winner.pk)).first()
    if kept is None:
        mine.filter(pk=entry.pk).update(record_id=str(winner.pk), name=f'{origin} #{winner.pk}')
        return
    fields = sorted({*((entry.changes or {}).get('fields') or []), *((kept.changes or {}).get('fields') or [])})
    mine.filter(pk=kept.pk).update(changes={**(kept.changes or {}), 'fields': fields})
    mine.filter(pk=entry.pk).delete()


def take_reached(reached: Dict[str, List[int]], winner) -> None:
    """Saved one by one: the communication signals judge the login address and refresh the contact."""
    from apps.communications.models import Address, Domain, Email, Phone
    for model in (Email, Phone, Address, Domain):
        for row in model.objects.filter(pk__in=reached.get(model._meta.model_name, ())).order_by('pk'):
            row.contact_id = winner.pk
            row.save()


def _org_snapshot(row) -> None:
    """A document's own copy of who its customer or vendor is (refs.links) is the winner's now."""
    from apps.transactions.models.base_transaction_model import TransactionBaseModel
    if isinstance(row, TransactionBaseModel):
        from apps.transactions.services.denormalize_org_links import denormalize_org_links
        denormalize_org_links(row, row._meta.model_name)


def _links_renamed(refs: dict, buckets, loser, winner, own: bool) -> dict:
    """``refs`` with the winner, once, where refs.links.<bucket> listed the loser: the bucket's copied
    fields are the winner's, and the link's own (purpose, role) stay. On the winner itself it is taken off."""
    from apps.core.services import links_sync
    copied, links = links_sync.buckets_for(links_sync.origin_key(type(winner))), dict(refs['links'])
    fresh = links_sync.fresh_entry(winner, 'contact' if _is_contact(winner) else 'customer')

    def renamed(entry: dict, bucket: str) -> dict:
        if bucket in copied:
            return {**{k: v for k, v in entry.items() if k in links_sync.LINK_OWN_KEYS}, **fresh, 'id': winner.pk}
        return {**{k: fresh.get(k, v) for k, v in entry.items()}, 'id': winner.pk}
    for bucket in buckets:
        held = links[bucket]
        if isinstance(held, dict):
            if own:
                del links[bucket]
            else:
                links[bucket] = renamed(held, bucket)
            continue
        listed, kept = own or any(_id_of(e) == str(winner.pk) for e in held), []
        for entry in held:
            if not isinstance(entry, dict) or _id_of(entry) != str(loser.pk):
                kept.append(entry)
            elif not listed:
                kept.append(renamed(entry, bucket))
                listed = True
        links[bucket] = kept
    return {**refs, 'links': links}


def take_links(loser, winner) -> None:
    """The winner's refs.links gain what the loser listed and it does not. Not saved here."""
    lost = loser.refs.get('links') if isinstance(getattr(loser, 'refs', None), dict) else None
    if not isinstance(lost, dict):
        return
    ours = winner.refs if isinstance(winner.refs, dict) else {}
    links = dict(ours['links']) if isinstance(ours.get('links'), dict) else {}
    for bucket, entries in lost.items():
        have = links.get(bucket, [])
        if not isinstance(entries, list) or not isinstance(have, list) or (_is_contact(loser) and bucket in REACHED_BY):
            continue                          # a contact's cache of its own records rebuilds itself
        known = {str(e.get('id')) for e in have if isinstance(e, dict)} | {str(winner.pk), str(loser.pk)}
        links[bucket] = [*have, *(e for e in entries if isinstance(e, dict) and e.get('id') and str(e['id']) not in known)]
    winner.refs = {**ours, 'links': links}
