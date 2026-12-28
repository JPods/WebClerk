"""
core.services.record_dedup — duplicate detection and merge of organizations and contacts.

Usage via wcapi/manage/:
    POST /wcapi/manage/
    { "action": "find_duplicates", "model": "contact", "match_fields": ["name_first+name_last"] }
    { "action": "merge_records", "model": "contact", "winner_id": 123, "loser_ids": [456, 789] }

Match field syntax:
    "email"              — exact match on single field
    "name_first+name_last" — composite key (both must match)
    "phone:normalized"   — match with normalization (strips non-digits)

The kinds it searches and merges are merge_links.MERGEABLE; any other is refused, by both.
"""
import os
import re
import json
import logging
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from django.db.models import JSONField

from apps.core.services.door import Refused, acts, resolve_model

log = logging.getLogger(__name__)

from django.conf import settings

DEDUP_JOURNAL_DIR = Path(settings.DATA_DIR) / 'dedup_journal'
#: One search compares this many records at most; more is refused, never cut short without a word.
DEDUP_READ_LIMIT = 10000
#: A merge reads every table that may name the loser: 100,000 rows in about 3 s on a Mac, longer on a small
#: server. gunicorn ends a request at 60 s, so above this many rows celery does it.
MERGE_NOW_ROWS = 100_000


def _journal_record(model_name: str, record, action: str, context: str = ''):
    """Write a full record snapshot to the dedup journal before merge/delete."""
    try:
        DEDUP_JOURNAL_DIR.mkdir(parents=True, exist_ok=True)
        today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
        path = DEDUP_JOURNAL_DIR / f'{today}_{model_name}.jsonl'

        # Serialize the record
        if hasattr(record, '__dict__'):
            # Django model instance — serialize all fields
            data = {}
            for field in record._meta.get_fields():
                fname = getattr(field, 'attname', getattr(field, 'name', None))
                if not fname or not hasattr(record, fname):
                    continue
                val = getattr(record, fname, None)
                try:
                    json.dumps(val)  # test serializable
                    data[fname] = val
                except (TypeError, ValueError):
                    data[fname] = str(val)
        else:
            data = dict(record)

        entry = {
            'action': action,
            'model': model_name,
            'id': data.get('id'),
            'ida': data.get('ida', ''),
            'dt': datetime.now(timezone.utc).isoformat(),
            'context': context,
            'record': data,
        }

        with open(path, 'a') as f:
            f.write(json.dumps(entry, default=str) + '\n')

    except Exception as e:
        log.warning(f'Dedup journal write failed: {e}')


def normalize_phone(val):
    """Normalize phone for dedup matching using the canonical normalizer.

    Returns digits-only with country code (e.g. "14055551234").
    Single-arg wrapper so it fits in the NORMALIZERS dict.
    """
    from apps.core.services.format_phone import normalize_phone as _canonical
    return _canonical(str(val or ''), default_country="US")


def normalize_email(val):
    return (val or '').strip().lower()


NORMALIZERS = {
    'phone': normalize_phone,
    'email': normalize_email,
    'normalized': lambda v: re.sub(r'\s+', ' ', str(v or '')).strip().lower(),
}


def find_duplicates(actor, model_name, match_fields, limit=500):
    """
    Find duplicate groups in a model by match_fields, among the records ``actor`` sees. A field is
    compared, and shown, only when their role reads it (S2-106).

    Args:
        model_name: a kind that merges (merge_links.MERGEABLE)
        match_fields: List of field specs:
            "email" — single field exact match
            "name_first+name_last" — composite match
            "phone:normalized" — match with normalizer
        limit: max groups to return

    Returns:
        {
            "groups": [
                {
                    "match_key": "john|smith",
                    "match_fields": ["name_first", "name_last"],
                    "records": [
                        {"id": 1, "ida": "...", "fields": {...}, "score": 5},
                        {"id": 2, "ida": "...", "fields": {...}, "score": 3},
                    ],
                    "recommended_winner": 1,
                },
                ...
            ],
            "total_groups": N,
            "total_duplicates": N,
        }
    """
    from apps.core.services.record_serialize import visible_queryset
    from apps.core.services.merge_links import mergeable
    from apps.core.services.role_filter import get_allowed_fields
    Model, model_name = mergeable(model_name)
    qs = visible_queryset(model_name, actor=actor)[1]
    columns = {f.name for f in Model._meta.concrete_fields if not isinstance(f, JSONField)} - {'password'}
    shown = columns & (set(get_allowed_fields(actor, model_name, mode='view')) | {'id'})
    if 'is_active' in columns:
        qs = qs.filter(is_active=True)

    # Parse match fields
    parsed_fields = []
    for spec in match_fields:
        if ':' in spec:
            field_part, normalizer_name = spec.rsplit(':', 1)
            normalizer = NORMALIZERS.get(normalizer_name, lambda v: str(v or '').strip().lower())
        else:
            field_part = spec
            normalizer = lambda v: str(v or '').strip().lower()

        if '+' in field_part:
            fields = field_part.split('+')
        else:
            fields = [field_part]

        parsed_fields.append((fields, normalizer))

    # Build groups by composite key
    groups_map = defaultdict(list)

    # Determine which fields to fetch for display
    asked = {f for fields, _ in parsed_fields for f in fields}
    refused = sorted(asked - shown)
    if refused or not asked:
        raise Refused(400, 'match_field_not_yours',
                      f"Duplicates of {model_name} are found by fields it has and your role reads; not by: "
                      f"{', '.join(refused) or '(none named)'}.", {'match_fields': refused})
    # Always include useful display fields
    display_fields = asked | (shown & {'ida', 'email', 'phone', 'attention', 'name_first', 'name_last', 'company', 'title',
                                       'source_name', 'health_rating', 'department', 'description', 'name', 'display_name'})
    records = list(qs.order_by('id').values(*display_fields, 'id')[:DEDUP_READ_LIMIT + 1])
    if len(records) > DEDUP_READ_LIMIT:
        raise Refused(400, 'too_many_to_compare', f'There are more than {DEDUP_READ_LIMIT:,} {model_name} records, '
                      f'too many to compare at once. Nothing was compared.', {'limit': DEDUP_READ_LIMIT})

    for rec in records:
        # Build composite key
        key_parts = []
        skip = False
        for fields, normalizer in parsed_fields:
            vals = []
            for f in fields:
                v = normalizer(rec.get(f, ''))
                if not v:
                    skip = True
                    break
                vals.append(v)
            if skip:
                break
            key_parts.extend(vals)

        if skip or not key_parts:
            continue

        key = '|'.join(key_parts)
        groups_map[key].append(rec)

    # Filter to groups with duplicates
    dupe_groups = {k: v for k, v in groups_map.items() if len(v) > 1}

    # Score each record in each group (higher = better candidate to keep)
    def score_record(rec):
        s = 0
        email = str(rec.get('email', ''))
        if email and 'placeholder' not in email:
            s += 3
        if rec.get('phone'):
            s += 2
        if rec.get('company'):
            s += 1
        if rec.get('address_full'):
            s += 1
        if rec.get('title'):
            s += 1
        if rec.get('source_name') == 'meshmobility.com':
            s += 2  # real user signup
        if str(rec.get('ida', '')).startswith('wc2'):
            s -= 1  # legacy import
        # Lower ID = older = often the original
        s += 1  # base score for existing
        return s

    result_groups = []
    total_dupes = 0

    for key, recs in sorted(dupe_groups.items(), key=lambda x: -len(x[1]))[:limit]:
        scored = []
        for rec in recs:
            scored.append({
                'id': rec['id'],
                'ida': rec.get('ida', ''),
                'fields': {k: v for k, v in rec.items() if v and v != '' and k != 'id'},
                'score': score_record(rec),
            })
        scored.sort(key=lambda x: -x['score'])
        winner = scored[0]['id']

        field_names = []
        for fields, _ in parsed_fields:
            field_names.extend(fields)

        result_groups.append({
            'match_key': key,
            'match_fields': field_names,
            'records': scored,
            'recommended_winner': winner,
        })
        total_dupes += len(recs) - 1

    return {
        'groups': result_groups,
        'total_groups': len(result_groups),
        'total_duplicates': total_dupes,
    }


def journal_delete(model_name, record_ids):
    """Journal records before they are deleted via the dedup UI."""
    Model, model_name, _norm = resolve_model(model_name or '')
    records = list(Model.objects.filter(id__in=record_ids))
    for rec in records:
        _journal_record(model_name, rec, 'dedup_delete', f'deleted during dedup review')
    return {"journaled": len(records)}


def merge_or_queue(actor, model_name, winner_id, loser_ids, merge_strategy='fill_empty') -> dict:
    """The merge done now, with its answer; or, in a database too large to read within one request,
    given to celery: {"queued": true, "task_id": ...}, whose answer is ``merge_result``'s."""
    from apps.core.services import merge_links
    from apps.core.tasks import merge_records_task
    model_name = merge_links.mergeable(model_name)[1]
    if merge_links.rows_to_read() <= MERGE_NOW_ROWS:
        return merge_records(actor, model_name, winner_id, loser_ids, merge_strategy)
    try:
        task = merge_records_task.apply_async((actor.user.pk, model_name, winner_id, loser_ids, merge_strategy), retry=False)
    except Exception as e:
        log.exception('merge not queued')
        raise Refused(503, 'merge_not_queued', 'This merge is too long for one request and the task queue did not take it. '
                      'Nothing was merged. Ask whoever runs the server whether redis and celery are up.') from e
    return {'queued': True, 'task_id': task.id}


def merge_result(task_id) -> dict:
    """What became of a queued merge: {"state": "waiting" | "running"}, or its answer with state "done".
    A refusal is raised as the merge itself would have. An unknown id is waiting: celery cannot tell."""
    from celery.result import AsyncResult
    task = AsyncResult(str(task_id or ''))
    if task.state == 'FAILURE':
        raise Refused(500, 'merge_failed', f'The merge stopped: {task.result}. Nothing was merged.')
    if task.state != 'SUCCESS':
        return {'state': 'waiting' if task.state == 'PENDING' else 'running'}
    if 'refused' in task.result:
        raise Refused(*(task.result['refused'][k] for k in ('status', 'code', 'message', 'details')))
    return {'state': 'done', **task.result}


@acts
def merge_records(actor, model_name, winner_id, loser_ids, merge_strategy='fill_empty'):
    """Merge loser records into the winner, as ``actor``: all of it or none of it.

    The losers are deleted through the delete door, so a merge removes nothing its caller could
    not delete: a record's own guards answer, a superuser's contact goes by a superuser only, and
    the last superuser stays (review of fix/w9, change 3). A refusal undoes the whole merge and
    is the caller's answer (``Refused``)."""
    from django.db import transaction
    from apps.core.services.unit_of_work import unit_of_work
    try:
        with transaction.atomic(), unit_of_work():
            return _merge_into_winner(actor, model_name, winner_id, loser_ids, merge_strategy)
    except Refused as refused:
        # The journal written on the way says the losers were merged; say they were not.
        _journal_record(model_name, {'id': winner_id}, 'merge_refused',
                        f'nothing merged or deleted: {refused.message}')
        raise


#: What a record is, and its own history: never the other's, and nothing the answer reports.
_ITS_OWN = frozenset(('id', 'uuid', 'ida', 'dt_created', 'dt_modified', 'dt_joined', 'last_login', 'version', 'is_archived',
                      'created_by', 'updated_by', 'metadata', 'refs'))
#: The person's own notes and choices: kept in the journal file, not on the winner.
_NOT_JOINED = frozenset(('prefs', 'actions', 'comments', 'config'))


def _access(record) -> dict:
    """What this record says in each field that grants access (save_view.ACCESS_FIELDS), None where it
    says nothing. The password is not compared: two are never alike. is_active is not either: a
    duplicate made inactive is still one, and the winner keeps its own."""
    from apps.core.services.invitation import has_login
    from apps.core.views.save_view import ACCESS_FIELDS
    columns = {f.attname for f in record._meta.concrete_fields}
    said = {f: getattr(record, f) for f in ACCESS_FIELDS
            if f in columns and f not in ('password', 'is_active', 'metadata', 'refs')}
    if record._meta.model_name != 'contact':
        said.pop('email', None)                       # an organization does not sign in
        return {f: None if v == '' else v for f, v in said.items()}
    said['role'] = (said['role'] or '').strip().lower()
    if said['role'] == 'user':                        # not a role (services/access.py)
        said['role'] = None
    said['email'] = said['email'] or record.emails.values_list('email', flat=True).first()
    said['groups'] = sorted(record.groups.values_list('name', flat=True))
    said['user_permissions'] = sorted(record.user_permissions.values_list('codename', flat=True))
    said['_signs_in'] = has_login(record)
    return {f: None if v in ('', []) else v for f, v in said.items()}


def _refuse_other_access(model_name, winner, losers) -> None:
    """Refused when a loser's access is not the winner's: a person says which is right, never a merge.

    A field the loser leaves empty says nothing. A different address is a disagreement when the loser
    signs in with it, or when the winner has none and would sign in with it; otherwise it is one more
    way to reach the same person, and moves as the Email record it is."""
    ours, differ = _access(winner), {}
    if model_name == 'contact':
        from apps.core.views.save_view import keeps_its_address
        if keeps_its_address(winner):                 # another Email record of a login is not its sign-in (Q812)
            ours['email'] = winner.email or None
    orgs = {winner.pk, *(loser.pk for loser in losers)} if model_name != 'contact' else set()
    for loser in losers:
        theirs = _access(loser)
        signs_in = theirs.pop('_signs_in', None)
        for field, value in theirs.items():
            if value is None or value == ours.get(field) or (field == 'rep_id' and value in orgs):
                continue                              # an organization is not its own rep
            if field != 'email':
                differ.setdefault(field, f'{field} (#{winner.pk}: {_shown(ours.get(field))}, #{loser.pk}: {_shown(value)})')
            elif signs_in:
                differ.setdefault(field, f'email (#{loser.pk} signs in with its own address)')
            elif not ours.get(field):
                differ.setdefault(field, f'email (#{winner.pk} has none and would take the address of #{loser.pk})')
    if differ:
        how = (' For email, make the one with the address the winner, or delete the email record of the one that goes.'
               if 'email' in differ else '')
        raise Refused(409, 'merge_access_differs',
                      f'These records differ in who may sign in or what they may see: {"; ".join(differ.values())}. '
                      f'A merge does not choose between them. Nothing was merged. Open the records, make these fields the '
                      f'same, then merge again.{how}',
                      {'model_name': model_name, 'id': winner.pk, 'fields': sorted(differ)})


def _shown(value) -> str:
    return 'none' if value is None else ', '.join(value) if isinstance(value, list) else str(value)


def _not_carried(loser, winner) -> list:
    """The names of what the loser had and the winner has not: its sign-in, and each field in which the
    winner keeps its own."""
    from apps.core.services.invitation import has_login
    out = []
    for field in loser._meta.concrete_fields:
        name, value = field.attname, getattr(loser, field.attname, None)
        if name in _ITS_OWN or value in (None, '') or (name.endswith('_id') and name[:-3] in ('email', 'phone', 'address', 'domain')):
            continue                                  # the last are pointers to records that moved
        if name == 'password':
            if has_login(loser):
                out.append(name)
        elif value != getattr(winner, name, None) and value != field.get_default():
            out.append(name)
        elif name == 'is_active' and value != winner.is_active:
            out.append(name)
    return sorted(out)


def _merge_into_winner(actor, model_name, winner_id, loser_ids, merge_strategy):
    """
    Merge loser records into the winner and delete the losers. What named a loser names the
    winner (merge_links.py), or the merge is refused.

    merge_strategy:
        'fill_empty' — only fill fields on winner that are empty/null
        'overwrite' — loser values overwrite winner (use with caution)
        'collect' — collect all unique values into config.merged_values

    Returns:
        {"merged": N, "winner_id": winner_id, "fields_updated": [...],
         "not_carried": [{"id": loser id, "fields": [...]}]}     what each loser had and the winner has not
    """
    from apps.core.services import links_sync, merge_links
    from apps.core.services.delete import delete_record
    Model, model_name = merge_links.mergeable(model_name)
    held = {row.pk: row for row in Model.objects.select_for_update().filter(pk__in=[winner_id, *loser_ids]).order_by('pk')}
    winner = held.pop(int(winner_id), None)
    if winner is None:
        return {"error": f"Winner record {winner_id} not found"}
    if actor.is_guarded and model_name == 'contact':
        from apps.core.services.agent_logins import edit_denial      # the merge saves past the door
        why = edit_denial(actor, winner.pk)
        if why:
            raise Refused(403, 'agent_login', why, {'contact_id': winner.pk})
    if int(winner_id) in {int(pk) for pk in loser_ids}:
        return {"error": "The winner cannot also be a loser"}
    losers = list(held.values())
    if not losers:
        return {"error": "No loser records found"}

    _refuse_other_access(model_name, winner, losers)
    since = merge_links.now()
    named_on = merge_links.refuse(losers)

    # Journal: snapshot winner before update and all losers before delete
    _journal_record(model_name, winner, 'merge_winner_before', f'merging {len(losers)} losers into #{winner_id}')
    for loser in losers:
        _journal_record(model_name, loser, 'merge_loser_deleted', f'merged into winner #{winner_id}')

    fields_updated = []

    from apps.core.views.save_view import ACCESS_FIELDS
    # An organization's email is where it is written to; a contact's is its login.
    access = set(ACCESS_FIELDS) - ({'email'} if model_name != 'contact' else set())
    skip_fields = _ITS_OWN | _NOT_JOINED | access
    not_carried = []

    for loser in losers:
        reached = merge_links.follow(named_on[loser.pk], loser, winner)
        # The loser is gone: there is no soft delete (Bill, 2026-09-22). Its content is in
        # loser_snapshot below, and the winner's config carries the merge history. It goes
        # through the delete door, as the caller: no merge deletes what a delete would refuse.
        kept_pk = loser.pk
        if not delete_record(actor, model_name, kept_pk, visible_only=False).deleted:
            raise Refused(409, 'merge_loser_not_deleted',
                          f'{model_name} #{kept_pk} could not be deleted, so nothing was merged.',
                          {'model_name': model_name, 'id': kept_pk})
        merge_links.take_reached(reached, winner)
        merge_links.settle_refresh(loser, winner)
        winner.refresh_from_db()             # what moved saved the winner too (its primary contact, its addresses)
        merge_links.take_links(loser, winner)
        loser_snapshot = {}
        for field in Model._meta.concrete_fields:
            fname = field.attname
            if fname in skip_fields:
                continue

            loser_val = getattr(loser, fname, None)
            winner_val = getattr(winner, fname, None)

            if loser_val and str(loser_val).strip():
                loser_snapshot[fname] = str(loser_val)

                if merge_strategy == 'fill_empty':
                    if not winner_val or str(winner_val).strip() == '':
                        setattr(winner, fname, loser_val)
                        fields_updated.append(fname)

        # Store loser data in winner's config.merged_records
        _keep_merged(winner, {
            'id': loser.id,
            'ida': getattr(loser, 'ida', ''),
            'source_name': getattr(loser, 'source_name', ''),
            'data': loser_snapshot,
        })
        not_carried.append({'id': kept_pk, 'fields': _not_carried(loser, winner)})
    links_sync.enqueue(winner, fields_updated)       # a blank it took from a loser: the copies follow
    merge_links.refuse_if_still_named(losers, since, named_on)

    return {
        'merged': len(losers),
        'winner_id': winner_id,
        'fields_updated': list(set(fields_updated)),
        'not_carried': not_carried,
    }


def _keep_merged(winner, merged) -> None:
    """The winner saved with what it took from one loser, and that loser's content in its config."""
    config = dict(winner.config) if isinstance(winner.config, dict) else {}
    config['merged_records'] = [*(config.get('merged_records') or []), merged]
    winner.config = config
    # Not through the save door: the merge copies raw column values (foreign-key ids, whole
    # JSON columns) and config.merged_records, which the door's payload reader would filter by
    # the role's edit list, deep-merge and re-validate per model. What the door guards on a
    # contact, a merge never changes: the fields of save_view.ACCESS_FIELDS are not copied.
    winner.save()
