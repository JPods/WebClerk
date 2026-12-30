"""The save door — the one path a record is written through.

Bill, 2026-09-22: *"I think everything should flow through this one door including
Django admin. No staff backdoor."* and, of WC2: *"I had one save function similar to the
way wcapi creates one door."*

This is that function, lifted out of ``SaveWcapiView`` so that callers without a request —
a management command, a Celery task, a sync bundle, Django admin — reach the same
authorization, the same validation, the same hooks and the same version check that
the REST save (``POST /wcapi/<model>/``) has always had and nothing else did.

What the caller supplies is an **actor**, not a request: who is writing, and in what
capacity. HTTP builds one from its request; a command builds one directly. The policy
differs by actor; the door does not.

The view above it keeps what is genuinely HTTP: parsing the body, query parameters
and turning the result (or a ``Refused``) into a response.

Phases, in order:
    1 resolve    model key → model class; the record, locked, with its version checked
    2 authorize  staff-only models, open-read models, edit filters, transaction rights,
                 the contact guard, and the role write-field filter
    3 assign     field assignment, envelope validation, model payload validation
    4 before     the model's code hook, then the user hook in <model>~save_pre
    5 persist    obj.save(); the tail every record gets (org links, lines, erosions)
    6 flush      derived work (a document's totals and ledger), so the after hooks see it
    7 after      the model's code hook, then the user hook in <model>~save_post; then the model
                 judges what is stored (judge_stored), and may take it all back; keywords
    8 result     the record, its messages, and what the caller should be told

Plan and review: Allie ``readmes/assessments/2026-09-22-save-door-steps-1-2.md``.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Type, cast

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models, transaction

from common.models import JsonTooLarge

from apps.core.services import verbs
from apps.core.services.behaviours import HookContext, behaviour_for
from apps.core.services.door import Actor, Refused, SaveResult, resolve_model
from apps.core.services.defaults import fill_defaults
from apps.core.services.dt_fields import SYSTEM_DT_FIELDS, system_dt_coaching
from apps.core.services import cost_log
from apps.core.services.unit_of_work import flush, unit_of_work

console_logger = logging.getLogger('console')
logger = logging.getLogger(__name__)

# Models that hold authority rather than business data: a Connection carries a bearer
# token, a Setting defines layout and policy, a Report can dispatch a command — staff
# only (reproduced 2026-09-15).
STAFF_ONLY_MODELS = ('connection', 'bundle', 'setting', 'report', 'group', 'permission', 'session')
# Header models whose lines carry the transaction endpoint's rights.
TRANSACTION_LINE_MODELS = ('order', 'invoice', 'quote', 'purchase', 'requisition',
                           'workorder', 'receipt', 'delivery')


# ── the record being written ──────────────────────────────────────────

def _by_uuid(model_cls, raw):
    """A row that names its record by uuid (Bill, 2026-09-26, plan §17.13): a uuid WebClerk
    knows is that record (an update — visibility is still asked in _load_or_new, so an unseen
    record answers as missing, never as new); an unknown one is a new record that keeps it.
    Returns (record_id, uuid_to_keep)."""
    import uuid as _uuid
    try:
        value = _uuid.UUID(str(raw))
    except (ValueError, AttributeError, TypeError):
        raise Refused(400, 'bad_uuid', f'"{raw}" is not a uuid.', {'uuid': str(raw)})
    if not any(f.name == 'uuid' for f in model_cls._meta.concrete_fields):
        raise Refused(400, 'no_uuid', f'{model_cls.__name__} records carry no uuid.', {})
    pk = model_cls.objects.filter(uuid=value).values_list('pk', flat=True).first()
    return (pk, None) if pk else (None, value)


def _load_or_new(actor: Actor, model_cls, model_key: str, record_id, expected_version):
    if not record_id:
        obj = model_cls()
        # Gate 1 on the way in: every record starts where its creator can see it (Bill, 2026-09-23); a
        # published model's starts unpublished, at 0 (access.new_record_level). A payload
        # that names a level, and may write it, overrides this at assign.
        if hasattr(obj, 'security_level'):
            from apps.core.services.access import new_record_level
            obj.security_level = new_record_level(model_key)
        return obj, True

    # A person may change only what they may read: visibility is asked of the read
    # channel, so an unseen record answers exactly like a missing one. The lock is taken on
    # the bare row — the channel's filters can carry DISTINCT, which FOR UPDATE refuses.
    if actor.is_guarded:
        from apps.core.services.record_serialize import unseen, visible_queryset
        if not visible_queryset(model_key, actor=actor)[1].filter(pk=record_id).exists():
            raise unseen(actor, model_key, record_id)
    try:
        obj = model_cls.objects.select_for_update().get(id=record_id)
    except model_cls.DoesNotExist:  # type: ignore[attr-defined]
        raise Refused(404, 'not_found', 'Record not found', 'Record not found')

    if actor.user_id:
        from apps.core.services.edit_hold import check as check_hold
        check_hold(actor, model_key, record_id)

    if expected_version is not None:
        current = getattr(obj, 'version', None)
        if current is not None and current != expected_version:
            raise Refused(
                412, 'version_conflict',
                'Record was modified by another user. Reload and try again.',
                {'expected': expected_version, 'current': current})
    return obj, False


# ── phase 2: authorize ────────────────────────────────────────────────

def _authorize(actor: Actor, obj, model_cls, model_key: str, data: dict,
               is_update: bool) -> dict:
    """Everything that can refuse the write, and the field filter that trims it.

    Returns the filtered payload. Only a ``system`` actor skips these guards: a staff
    actor is a person at the admin (Bill: no staff backdoor), and a sync actor is guarded
    by its Connection's role (Bill, 2026-09-23).
    """
    from apps.core.services import access

    if not actor.is_guarded:
        return dict(data or {})

    user = actor.user

    # Create rights: the role's block for this model must say create — the write twin of
    # the delete door's can_delete. A role with no block gets nothing (access.py).
    if not is_update:
        from apps.core.services.role_filter import can_create
        if not can_create(actor, model_key):
            raise Refused(403, 'create_not_permitted',
                          f'Your role may not create {model_key} records. Ask someone whose role does.',
                          {'model_name': model_key})

    # Row-level edit rights: wide visibility, narrow edit.
    from apps.core.services.role_filter import edit_refusal
    refusal = edit_refusal(actor, model_key, obj) if is_update else None
    if refusal:
        console_logger.info("[SAVE] Edit denied by the edit scope (%s) for %s #%s by %s",
                            refusal[0], model_key, getattr(obj, 'id', '?'), actor.describe())
        raise Refused(403, *refusal, {'model_name': model_key})

    # Models that carry authority rather than business data.
    if model_key in STAFF_ONLY_MODELS:
        if not access.is_admin(actor):
            console_logger.warning("[SAVE] Non-staff write refused on %s by %s",
                                   model_key, actor.describe())
            raise Refused(403, 'staff_only_model', f'Not permitted to write {model_key}.',
                          model_key)

    # Open-read models (Settings): the login's own superuser role writes them.
    if access.is_open_read(model_key) and not actor.may_write_open_read:
        console_logger.warning("[SAVE] Non-superuser write refused on %s by %s",
                               model_key, actor.describe())
        raise Refused(403, 'superuser_only_model',
                      f'Only a superuser may change {model_key} records.', model_key)

    # A header posted with its lines takes the transaction endpoint's rights, and for a
    # portal customer the server sets the party and re-prices every line.
    server_set_fields: dict = {}
    if model_key in TRANSACTION_LINE_MODELS and data.get('lines'):
        from apps.transactions.views.wcapi import _transaction_save_denial
        lines_payload = data.get('lines') or []
        tx_denial = _transaction_save_denial(actor, model_key, data, lines_payload)
        if tx_denial:
            console_logger.warning("[SAVE] Transaction save denied for %s user=%s: %s",
                                   model_key, actor.user_id, tx_denial[1])
            raise Refused(tx_denial[0], 'transaction_denied', tx_denial[1], model_key)
        data['lines'] = lines_payload
        # What the server just set is authoritative: the write policy would strip
        # customer_id for a portal role and leave the order with no customer at all.
        server_set_fields = {k: data[k] for k in ('customer_id', 'contact_id', 'status')
                             if k in data}

    # A rep's transaction carries the rep's own id, set by the server — never chosen by the
    # caller (Bill, 2026-09-23). The customer the rep names must still be one of theirs:
    # the write-scope check refuses anything else.
    if not is_update and model_key in TRANSACTION_LINE_MODELS and actor.role == 'rep':
        rep_ids = actor.context()['org_ids'].get('rep') or []
        if not rep_ids:
            raise Refused(403, 'no_rep_account', 'No rep account is linked to this login.',
                          model_key)
        data['rep_id'] = rep_ids[0]
        server_set_fields['rep_id'] = rep_ids[0]

    if access.is_portal(actor) and actor.role in access.PORTAL_ORDER_ROLES:
        server_set_fields.update(_portal_stamp(actor, model_key, obj, data, is_update))

    # Identity, authority and org scope on a contact.
    if model_key == 'contact':
        from apps.core.views.save_view import _contact_account_denial
        denial = _contact_account_denial(user, obj, data, is_update, actor)
        if denial:
            denial, why = denial
            console_logger.warning("[SAVE] Contact account guard denied %s on contact #%s by user=%s",
                                   denial, getattr(obj, 'id', 'new'), actor.user_id)
            raise Refused(403, 'contact_account_guard',
                          why or f'Not permitted to change {denial} on this contact.', denial)

    # Role-based write-field filtering. Bill, 2026-09-20: "If it is not enumerated as
    # edit, the back end should never read it as being there regardless of if it is in
    # the payload or not." So it filters the input; it does not refuse the save.
    sent = data
    data, denied_fields = _enumerated_edit(actor, obj, model_key, data)
    obj._unlocked = _read_unlock(actor, data, obj, model_key)
    held = _held_for_a_superuser(actor, obj, model_key)
    data, kept_denied = _strip_server_kept(obj, model_key, data, obj._unlocked, held)
    obj._kept_by_server = set(kept_denied)
    obj._superusers_own = {n for n in kept_denied if any(f'{_plain_key(n, model_key)}.'.startswith(f'{leaf}.') for leaf in held)}
    obj._unlock_name = {sent_as: leaf for sent_as in kept_denied for leaf in _unlockable_leaves(model_key)
                        if f'{_plain_key(sent_as, model_key)}.'.startswith(f'{leaf}.')}
    obj._not_cleared = {path.split('.')[0]: path for path in kept_denied
                        if '.' in path and path.split('.')[0] in sent and path.split('.')[0] not in data}
    denied_fields = list(denied_fields) + kept_denied
    if server_set_fields:
        data.update(server_set_fields)
    if denied_fields:
        console_logger.info("[SAVE] Not enumerated as edit for %s, ignored: %s",
                            model_key, ", ".join(denied_fields))
        # Ignored, as ruled, and said (Bill, 2026-11-28: "a message is a good idea"): a save
        # that changes nothing the person asked for must not look like one that did. An echo
        # of the stored value is no request to change it and is not mentioned.
        obj._not_saved = sorted(k for k in denied_fields if not _echoes_stored(obj, k, (sent or {}).get(k)))
    return data


def _asks_for_something(data: dict) -> bool:
    """The payload, once the role's lists have trimmed it, still names a field, a line or a signal."""
    return any(key not in PASSTHROUGH_KEYS or (key in ('lines', 'password') and value) for key, value in data.items())


def _echoes_stored(obj, key: str, value) -> bool:
    """True when the payload only repeats what the record already holds for this field."""
    if '.' in key or not hasattr(obj, key):
        return False
    stored = getattr(obj, key, None)
    if isinstance(value, (dict, list)):
        return value == stored
    try:
        return _same_as_stored(obj, key, value)
    except Exception:  # noqa: BLE001 — a field that cannot be compared is reported, not hidden
        return False


#: Leaves the server keeps, written by their own service under a row lock (a campaign's tally is the
#: field-level case). A payload that sends one has it dropped, an admin's included, so an old open form
#: moves none of them; a changed value is named in "Not saved". A superuser changes one by naming it in
#: _unlock, and the change is logged as theirs (Bill, 2026-12-26: "There will be reasons Superusers many
#: need to change protected fields. They are accountable for errors that create").
SERVER_KEPT_LEAVES = {
    # Which invoice line billed the hours, their approval, and a clock's own times: written by the
    # commands that bill, approve and keep the clock (transactions/services, core/services/action_clock.py),
    # so a stale form cannot restart a clock.
    'time_entry': ('invoice_line', 'invoice_line_id', 'dt_approved', 'dt_applied', 'source', 'dt_end', 'percent_active',
                   'metadata.released'),     # which invoices let the hours go (time_billing.remember)
    # What a serial's claim, service and resolve found (serial_service._record_facts).
    'action': ('config.serial',),
    # What a set asked, which answers were picked, who answered and what was signed: checklists.py and
    # docs/behaviours.py write them.
    'question_answer': ('answered_by', 'round', 'question_id', 'answer_ids', 'document_id', 'config.checklist', 'config.signoff'),
    'report': ('metadata.used',),      # the stack of recent uses (services/report_use.py)
    # Where a document's file lies: only the upload and the sanitizer write it. A save that could
    # set it pointed a document at any file under DATA_DIR (a backup, a held upload) and the
    # download served it (2026-11-29). A whole field: every leaf beneath it is kept.
    # The download count and its who-and-when are the download's to write (2026-11-29).
    # What the file is and the bytes held in the record: the upload writes them, Athena clears them,
    # and the download goes by them (L7c-016, L7c-017). config.upload is who sent it, which the
    # portal's limits count.
    'document': ('path', 'config.quarantine', 'count_accessed', 'metadata.history', 'mime_type',
                 'config.inline_content_b64', 'config.inline_encoding', 'config.inline_size_bytes', 'config.upload'),
    # Where a bundle's payload lies (bundle_storage writes it): an admin could otherwise aim it at
    # another JSON file under WORK_DIR and have it imported, or sent to a partner (2026-11-29).
    'sync_bundle': ('config.payload_path',),
    # Which database uses a Connection (sync/behaviours.py): making it active says so, no payload does.
    'connection': ('owned_by',),
    # A vendor's scorecard is vendor~score's measurement (2026-11-30): no save writes a score.
    'vendor': ('financial.vendor',),
    # The quarantine record the download gate reads (document_sanitizer: is_downloadable): only the
    # sanitizer and Athena's clearance write it. A role that could set sanitized or athena_cleared
    # would release a file unchecked (2026-11-29).
    # The landed-cost spread's own note (landed_spread.py) and what the lines do not carry
    # (totals_compute.py): figures the server writes. A person enters the charges themselves,
    # allocations.freight / duty / handling / vat, which stay editable.
    # dt_completed: when a document reached a terminal status, stamped by its save (Q528).
    'receipt': ('allocations.spread', 'totals.unallocated', 'dt_completed'),
    # The same leaves sit on every document through the shared schema; no service writes them
    # outside receipts, so the server owns them wherever they appear (the lead, 2026-11-29).
    # config.signoff: who approved the document, which its release reads. create_signoff_action and
    # record_signoff (validate_status.py) write it.
    **{m: ('allocations.spread', 'totals.unallocated', 'dt_completed', 'config.signoff')
       for m in ('invoice', 'order', 'purchase', 'quote', 'workorder')},
    # What is left to apply is the amount less the applications (cash_pending.available_by_journal). The
    # audit trail, the amount held for the gateway's answer and the card's reference are what pay wrote; the
    # refund that is out and the refunds made, what refund and settle_refund wrote (Q789).
    'cash': ('available', 'metadata.audit_trail', 'metadata.payservice', 'metadata.refund_asked', 'metadata.refunds',
             'refs.card'),
    # Which agent of this installation the login is (core/services/agent_logins.py): doors open by it.
    'contact': ('config.agent',),
    # A package is its commands' to write (order~pack, package~tracking, ~insure, ~void); a save changes
    # its comments, tags and links (fulfillment/packages.py, 2026-12-26).
    'package': ('kind', 'status', 'customer_id', 'order_id', 'invoice_id', 'connection_id', 'carrier', 'service', 'tracking',
                'dt_packed', 'dt_shipped', 'dt_delivered', 'contents', 'measure', 'ship_to', 'label', 'insurance',
                'costs', 'events'),
}


#: Pairs that name what made a record, kept once both are set: the command that makes the record writes them
#: (server_set), and nobody moves them after. An invoice whose parent was cleared let its order be deleted.
KEPT_ONCE_SET = {'invoice': ('parent_model', 'parent_id')}


#: Kept leaves no one unlocks. A document's are what decides which file is checked and served: a superuser
#: who set them would hand out a file unchecked (review of 01df9c58; Q725 asks Bill). A total is computed, so
#: a figure sent for it is never stored. Where a bundle's payload lies is a document's path over again, and
#: the database that uses a Connection is named by making it active or by claim_connections (the lead, 2026-12-26).
NEVER_UNLOCKED = {
    'document': frozenset({'path', 'config.quarantine', 'mime_type', 'config.inline_content_b64',
                           'config.inline_encoding', 'config.inline_size_bytes'}),
    'sync_bundle': frozenset({'config.payload_path'}),
    'connection': frozenset({'owned_by'}),
    'contact': frozenset({'config.agent'}),
    'cash': frozenset({'available'}),
    **{m: frozenset({'totals.unallocated'}) for m in TRANSACTION_LINE_MODELS},
}


def _unlockable_leaves(model_key: str) -> tuple:
    key = _model_key(model_key) or model_key
    return tuple(p for p in SERVER_KEPT_LEAVES.get(key, ()) if p not in NEVER_UNLOCKED.get(key, ()))


#: Kept leaves a form sends back as a matter of course, changed since by their own command while
#: the form was open: dropped without a "Not saved" message, since nobody asked to change them.
KEPT_QUIETLY: frozenset = frozenset()


def _strip_server_kept(obj, model_key: str, data: dict, unlocked=frozenset(), also: tuple = ()) -> tuple:
    """(data without the server-kept leaves and those in ``also``, the ones the payload tried to change).
    Those a superuser unlocked for this save stay in it."""
    from apps.core.services.save_field_assignment import _normalize_envelope
    paths = (*SERVER_KEPT_LEAVES.get(_model_key(model_key) or model_key, ()), *also)
    once = KEPT_ONCE_SET.get(_model_key(model_key) or model_key, ())
    if once and all(getattr(obj, name, None) for name in once):
        paths = (*paths, *once)
    if not paths or not data:
        return data, []
    data = dict(data)
    changed = []
    for top in {path.split('.')[0] for path in paths if '.' in path}:
        envelope = _normalize_envelope(data.get(top))
        if ((envelope.get('mode') or envelope.get('task')) != 'delete'
                and isinstance(envelope.get('value'), list)):       # it would take every leaf with it
            raise Refused(400, 'envelope_invalid', f'{top} is an object, not a list. Send only the leaves that change.',
                          {'field': top})
    # A key is matched by the plain path it names: a selector inside it does not hide the leaf.
    plain = {k: _plain_key(k, model_key) for k in data
             if isinstance(k, str) and not k.startswith('_') and ('.' in k or '[' in k)}

    def beneath(path: str) -> list:
        return [k for k, named in plain.items()
                if k in data and k != path and (named == path or named.startswith(f'{path}.'))]

    def differs(key: str, path: str, stored, value) -> bool:
        """A key with a selector names one element of a list: sent at all, it is a change."""
        return '[' in key or _leaf_value(stored, key[len(path) + 1:]) != value

    for path in paths:
        if path in unlocked:
            continue
        if '.' not in path:                        # a whole field, and every leaf beneath it
            stored = getattr(obj, path, None)
            if path in data:
                sent = data.pop(path)
                if sent != stored and not _echoes_stored(obj, path, sent):       # '5' from a form is the 5 stored
                    changed.append(path)
            for key in beneath(path):
                if differs(key, path, stored, data.pop(key)):
                    changed.append(key)
            continue
        top, leaf = path.split('.', 1)
        stored = (getattr(obj, top, None) or {}).get(leaf) if isinstance(getattr(obj, top, None), dict) else None
        sent, found = None, False
        if path in data:
            sent, found = data.pop(path), True
        # The field in the form it will be assigned: {mode, value} is its value, and a delete
        # takes every leaf with it.
        envelope = _normalize_envelope(data.get(top))
        value = envelope.get('value')
        if (envelope.get('mode') or envelope.get('task')) == 'delete':
            if stored not in (None, '', {}, []):
                del data[top]
                changed.append(path)
        elif isinstance(value, dict) and leaf in value:
            branch = dict(value)
            sent, found = branch.pop(leaf), True
            data[top] = {**envelope, 'value': branch} if envelope is data[top] else branch
        for key in beneath(path):                  # config.quarantine.sanitized and the like
            if differs(key, path, stored, data.pop(key)):
                changed.append(key)
        if found and sent != stored:
            changed.append(path)
    key = _model_key(model_key) or model_key
    return data, [c for c in changed if (key, c) not in KEPT_QUIETLY]


def _leaf_value(branch, dotted: str):
    for part in dotted.split('.'):
        branch = branch.get(part) if isinstance(branch, dict) else None
    return branch


def not_saved_message(actor: Actor, obj) -> Optional[str]:
    """What to tell a person whose save named fields their role may not change."""
    names = getattr(obj, '_not_saved', None)
    if not names:
        return None
    superusers = getattr(obj, '_superusers_own', None) or set()
    owned = [n for n in names if n in superusers]
    kept = [n for n in names if n in getattr(obj, '_kept_by_server', ()) and n not in superusers]
    theirs = [n for n in names if n not in kept and n not in superusers]
    role = actor.role or 'your'
    said = []
    if theirs:
        said.append(f"Not saved: {', '.join(theirs)}. The {role} role may not change "
                    f"{'it' if len(theirs) == 1 else 'them'}; an admin can.")
    for field_name, leaf in sorted((getattr(obj, '_not_cleared', None) or {}).items()):
        kept, owned = ([n for n in group if n.split('.')[0] != field_name] for group in (kept, owned))
        whose = 'only a superuser changes' if leaf in superusers else 'WebClerk writes itself'
        said.append(f"Not saved: {field_name} was not cleared, and nothing in it changed: it holds {leaf}, which "
                    f"{whose}. Clear the other leaves by name." + _coaching(obj, [leaf]))
    if owned:
        said.append(f"Not saved: {', '.join(owned)}. The {role} role may not change "
                    f"{'it' if len(owned) == 1 else 'them'}; a superuser can.")
    if kept:
        said.append(f"Not saved: {', '.join(kept)}. WebClerk writes {'it' if len(kept) == 1 else 'them'} itself."
                    + _coaching(obj, kept))
    return ' '.join(said)


def _coaching(obj, sent: list) -> str:
    """How a superuser changes these, by the names _unlock takes: a key sent may lie beneath one.
    Nothing for a leaf no one unlocks."""
    names = sorted({obj._unlock_name[n] for n in sent if n in obj._unlock_name})
    if not names:
        return ''
    if obj._meta.model_name == 'package':
        # The way a person changes these is on the screen, so the screen's words are said, not a request's.
        from apps.transactions.services.fulfillment import packages
        return f' {packages.BY_ITS_COMMANDS}'
    return ' A superuser' + _UNLOCK_COACHING % '", "'.join(names)


def _log_unlocked(actor: Actor, obj, model_key: str, was: dict) -> None:
    """What an unlock changed, in the log as its superuser's: they are accountable for it (Bill, 2026-12-26)."""
    from apps.core.models.log import Log

    def shown(value):
        text = json.dumps(value, default=str)
        return value if len(text) <= 1000 else {'characters': len(text), 'sha256': hashlib.sha256(text.encode()).hexdigest()}
    changes = {}
    for path in sorted(getattr(obj, '_unlocked', None) or ()):
        top, _, leaf = path.partition('.')
        field = obj._meta.get_field(top)                 # a link by its id: the record itself cannot be stored in a log
        before, after = was.get(field.name), getattr(obj, field.attname, None)
        if leaf:
            before, after = _leaf_value(before, leaf), _leaf_value(after, leaf)
        if before != after:
            changes[path] = {'from': shown(before), 'to': shown(after)}
    if changes:                                          # in the save's transaction: no entry, no change
        Log.write('audit', 'unlocked', user=actor.user, model_name=model_key, record_id=obj.pk, changes=changes)


#: Payload keys that are not fields: the envelope, and the collection the door walks.
PASSTHROUGH_KEYS = frozenset({'model_name', 'id', 'version', 'bulk', 'lines', 'password'})
#: Stamped by the system; never written from a payload by anyone but an admin.
SYSTEM_ONLY_FIELDS = frozenset({'id', 'uuid', 'ida', 'dt_created', 'dt_modified', 'version',
                                'is_archived', 'health_rating'})


#: What a superuser may name in _unlock (Bill, 2026-09-29): ida and the system dt_ stamps.
#: dt_modified is restamped by every save, so unlocking it would change nothing.
UNLOCKABLE_FIELDS = frozenset({'ida'}) | (SYSTEM_DT_FIELDS - {'dt_modified'})
_UNLOCK_COACHING = ' can change it by naming it in _unlock with the change: {"_unlock": ["%s"]}.'


#: Bill, 2026-11-27: a posting document's dt_created is its period in the ledger (GlJournal
#: .dt_document), so "if they need to adjust it, an admin or superuser can adjust it". An admin
#: unlocks this one field on these documents; every other locked field stays a superuser's.
DOCUMENT_DATE_MODELS = frozenset({'invoice', 'cash', 'receipt', 'workorder'})


def _admin_may_unlock(actor: Actor, names, model_key: str) -> bool:
    from apps.core.services import access
    return (set(names) == {'dt_created'} and access.is_admin(actor)
            and _model_key(model_key) in DOCUMENT_DATE_MODELS)


def _read_unlock(actor: Actor, data: dict, obj=None, model_key: str = '') -> set:
    """The locked fields this save may change. A superuser sends _unlock for a locked field; an
    admin sends it for dt_created on a posting document. Anything else is refused, never ignored."""
    names = (data or {}).get('_unlock') or []
    if not names:
        return set()
    if not actor.is_superuser_login and not _admin_may_unlock(actor, names, model_key):
        raise Refused(403, 'unlock_superuser_only',
                      'Only a superuser can unlock ida, a system date or what WebClerk writes itself. An admin can unlock '
                      'dt_created on an invoice, cash, receipt or workorder. Leave _unlock out.',
                      {'_unlock': names})
    unlockable = UNLOCKABLE_FIELDS | set(_unlockable_leaves(model_key))
    unknown = sorted(n for n in names if n not in unlockable)
    if unknown:
        raise Refused(400, 'unlock_unknown',
                      f'{", ".join(unknown)}: not a locked field here. _unlock names ida, a system dt_ '
                      f'field or a leaf WebClerk writes itself; every other field a superuser changes without it.',
                      {'unknown': unknown, 'unlockable': sorted(unlockable)})
    if ('dt_created' in names and obj is not None and getattr(obj, 'dt_journaled', 0)
            and (_model_key(model_key) in DOCUMENT_DATE_MODELS)
            and not _same_as_stored(obj, 'dt_created', data.get('dt_created', obj.dt_created))):
        # Its journal rows carry this date as their period: changing it now would leave the
        # ledger saying one month and the document another.
        raise Refused(409, 'document_date_journalized',
                      'This document is journalized, and its journal rows carry dt_created as '
                      'their period. Unjournalize it with a reason, change the date, and '
                      'journalize it again.', {'field': 'dt_created'})
    return set(names)


def _model_key(model_key: str) -> str:
    from apps.core.services import access
    return access.model_key(model_key) or model_key


def _identity_is_set(obj) -> bool:
    """A record's identity locks once it is made: saved, and past the save that fills a `new`
    (config.is_new — the first save completes the create, Bill 2026-09-26)."""
    if not getattr(obj, 'pk', None):
        return False
    return not ((getattr(obj, 'config', None) or {}).get('is_new'))


def _same_as_stored(obj, key: str, value) -> bool:
    """True when ``value`` is what ``obj`` already holds (or the field's default, on a new record)."""
    field = obj._meta.get_field(key)
    stored = getattr(obj, key, None) if obj.pk else field.get_default()
    if not value and not stored:
        return True
    try:
        return field.to_python(value) == stored
    except Exception:
        return False


def may_edit(actor: Actor, obj, model_key: str) -> bool:
    """Would this door take an edit of this record from this person: the guards above, asked
    before anything is typed, so the form offers Edit only where a save can succeed. Whether the
    record itself is closed (journalized, its status) is the layout's edit rules."""
    from apps.core.services import access
    if not actor.is_guarded:
        return True
    from apps.core.services.role_filter import edit_refusal
    model_key = access.model_key(model_key) or model_key
    if model_key in STAFF_ONLY_MODELS and not access.is_admin(actor):
        return False
    return bool(_edit_list(actor, obj, model_key)) and edit_refusal(actor, model_key, obj) is None


def may_checklist(actor: Actor, obj, model_key: str) -> bool:
    """May this person ask and sign off a checklist on this record: what run_command asks of them, for the panel
    that offers it. Not may_edit: a checklist is worked on after its record's own editing has stopped."""
    from apps.core.services import access
    from apps.core.services.role_filter import can_create
    from apps.core.services.verbs import changeable
    from apps.docs.services.checklists import COMMANDS, PARENTS
    model_key = access.model_key(model_key) or model_key
    if model_key not in PARENTS or access.is_portal(actor):
        return False
    return ((not actor.is_guarded or can_create(actor, 'question_answer'))
            and changeable(actor, model_key, COMMANDS[0]).filter(pk=obj.pk).exists())


def _edit_list(actor: Actor, obj, model_key: str) -> set:
    """What this person may write on this record: the role's edit list, and on their own contact
    the self-edit fields."""
    from apps.core.services import access
    from apps.core.services.role_filter import get_allowed_fields
    allowed = set(get_allowed_fields(actor, model_key, mode='edit'))
    if model_key == 'contact' and getattr(obj, 'pk', None) and obj.pk == actor.user_id:
        allowed |= set(access.SELF_CONTACT_EDIT)
    return allowed


#: What makes a Report an admin tool: the command it runs, and the role it is assigned to (Q565).
TOOL_FIELDS = ('config.command', 'role_required')


def _held_for_a_superuser(actor: Actor, obj, model_key: str) -> tuple:
    """The leaves of this record only a superuser's own login changes. On a Report: config.command, and
    role_required once the Report has a command. Any other Report's role is an admin's to set."""
    if (_model_key(model_key) or model_key) != 'report' or actor.is_superuser_login:
        return ()
    is_tool = bool(_leaf_value(getattr(obj, 'config', None) or {}, 'command'))
    return TOOL_FIELDS if is_tool else ('config.command',)


def _enumerated_edit(actor: Actor, obj, model_key: str, data: dict):
    """Keep only what the role's edit list enumerates — the one field authority.

    Bill, 2026-09-23: the settings.py write lists are retired; the role block's ``edit`` is
    the only answer to "which fields may this role write". A field not enumerated is
    ignored, not refused (2026-09-20). A JSON field keeps only its enumerated leaves.
    A person editing their own contact may also write the self-edit fields.
    """
    from apps.core.services import access
    from apps.core.services.field_projection import filter_data_by_fields
    from common.schemas.carrier import read_carrier

    # A carrier signal is typed or refused, never a field; a model's own hooks declare theirs.
    read_carrier(data or {}, declared=behaviour_for(model_key).SIGNALS)
    allowed = _edit_list(actor, obj, model_key)
    admin = access.is_admin(actor)
    unlocked = _read_unlock(actor, data, obj, model_key)
    # 2026-09-20 ignores a FIELD the role may not edit; 2026-09-25 refuses a key that is no
    # field at all. So a non-field passes through here and the assignment refuses it with
    # coaching — dropped here, a `data` wrapper hid its fields and the save failed as a 500.
    field_names = {n for f in obj._meta.get_fields()
                   for n in (f.name, getattr(f, 'attname', None)) if n}
    from apps.core.services.field_leaves import model_leaves
    # Paths with no listed leaves beneath: open maps and opaque JSON (refs.links).
    leaves_of = model_leaves(access.model_key(model_key) or model_key)
    unlisted = set(leaves_of.get('open_maps') or ()) | set(leaves_of.get('opaque') or ())
    open_allowed = {p for p in allowed if p in unlisted or ('.' not in p and p in field_names)}
    kept: dict = {}
    denied: list = []
    for key, value in (data or {}).items():
        if not isinstance(key, str):
            continue
        if key.startswith('_') or key in PASSTHROUGH_KEYS:
            kept[key] = value
            continue
        # Every list below knows a leaf by its plain dotted path, so that is what a key is judged
        # by: the same reading the assignment makes (L9-020). A key with one part is that part.
        plain = _plain_key(key, model_key)
        if key in SYSTEM_DT_FIELDS and key in field_names:
            # A system stamp is written only by its event, for every role (Bill, 2026-09-28),
            # unless a superuser unlocks it for this save (Bill, 2026-09-29). An echo of the
            # stored value changes nothing and is left out; any other change is refused.
            if key in unlocked:
                kept[key] = value
            elif not _same_as_stored(obj, key, value):
                who = ('An admin or a superuser' if key == 'dt_created'
                       and _model_key(model_key) in DOCUMENT_DATE_MODELS else 'A superuser')
                raise Refused(400, 'system_field',
                              f'{system_dt_coaching(key)} {who}{_UNLOCK_COACHING % key}', {'field': key})
        elif key in ('ida', 'uuid') and key in field_names and _identity_is_set(obj):
            # A record's uuid never changes; its ida is locked and a superuser unlocks it (Bill,
            # 2026-09-29). A record being made has nothing to lock yet: an import, the admin and
            # sync keep identity from where the record came from, as before (below).
            if key in unlocked:
                kept[key] = value
            elif not _same_as_stored(obj, key, value):
                coaching = ('A uuid never changes.' if key == 'uuid'
                            else f'The ida is locked. {_UNLOCK_COACHING % "ida"}')
                raise Refused(400, f'{key}_locked', coaching, {'field': key})
        elif '.' not in key and key not in field_names:
            kept[key] = value
        elif key in SYSTEM_ONLY_FIELDS and not admin:
            denied.append(key)
        elif isinstance(value, dict) and not (plain in allowed):
            leaves = filter_data_by_fields({plain: value}, allowed).get(plain)
            if leaves:
                kept[key] = leaves
            if leaves != value:
                denied.append(key)
        elif (isinstance(value, list) and plain not in allowed
              and any(a.startswith(f'{plain}.') for a in allowed)):
            # A list of objects (domains) enumerates as its element's leaves
            # (domains.domain): each element keeps what the list names, as a line does.
            rows = [filter_data_by_fields({plain: row}, allowed).get(plain) or {}
                    if isinstance(row, dict) else row for row in value]
            kept[key] = rows
            if rows != value:
                denied.append(key)
        elif plain in allowed or f'{plain}_id' in allowed:
            kept[key] = value
        elif '.' in plain and any(plain.startswith(f'{p}.') for p in open_allowed):
            # Under an allowed open map or opaque leaf (refs.links → refs.links.action), or a
            # whole field a superuser may change: no leaves are listed beneath any of them. Ignoring these dropped
            # every panel's link write with a 200 (Bill, 2026-10-31).
            kept[key] = value
        else:
            denied.append(key)
    return kept, denied


def _plain_key(key: str, model_key: str) -> str:
    """The plain dotted path a payload key names (json_ops.plain_path), or the refusal of a key
    the one parser does not understand."""
    from apps.core.services.json_ops import PathRefused, plain_path
    try:
        return plain_path(key)
    except PathRefused as e:
        detail = f'{key[:60]}: {e}'
        raise Refused(400, 'unknown_field', f'Not fields of {model_key}: {detail}', [detail])


# ── phase 3: assign and validate ──────────────────────────────────────

def _assign(obj, data: dict, model_cls, model_key: str, norm_key: str,
            is_update: bool, snapshot: Dict[str, Any]) -> List[str]:
    """Set the fields, validate the envelopes. Returns what to tell the caller."""
    json_field_names = {f.name for f in obj._meta.get_fields()
                        if hasattr(f, 'attname') and isinstance(f, models.JSONField)}
    # M2M fields cannot be set by setattr — assign_fields uses .set() after the save.
    m2m_field_names = {f.name for f in obj._meta.get_fields()
                       if f.many_to_many or f.one_to_many}

    from apps.core.services.save_field_assignment import assign_fields
    assignment = assign_fields(obj, data, model_cls, json_field_names, m2m_field_names,
                               model_name=model_key)
    # Hashed straight out of the assignment, never held in a local: the value is the
    # user's, and a named variable is one more place it can be read or logged.
    if assignment.get('raw_password') is not None and hasattr(obj, 'set_password'):
        # The rule every page that sets a password is held to (settings.AUTH_PASSWORD_VALIDATORS),
        # on the text sign-in will compare: it trims the ends (views/auth_views.py).
        assignment['raw_password'] = str(assignment['raw_password']).strip()
        try:
            validate_password(assignment['raw_password'], user=obj)
        except DjangoValidationError as e:
            raise Refused(400, 'weak_password', 'Not saved: ' + '; '.join(e.messages), list(e.messages))
        try:
            obj.set_password(assignment['raw_password'])
        except Exception as e:  # noqa: BLE001 — the caller is told which step failed
            raise Refused(400, 'hash_password', 'Failed to hash password', str(e))

    if assignment.get('unknown_fields'):
        details = assignment['unknown_fields']
        console_logger.warning("[SAVE] Unknown keys refused for %s: %s", model_key, details)
        raise Refused(400, 'unknown_field',
                      f"Not fields of {model_key}: " + '; '.join(details), details)

    # A field that cannot be taken refuses the save. It was a warning once, and the save
    # went on without it: a 59 KB layout returned success and stored nothing (wc3, 2026-10-24).
    if assignment['field_size_errors']:
        details = assignment['field_size_errors']
        console_logger.warning("[SAVE] Fields refused for %s: %s", model_key, details)
        raise Refused(400, 'field_refused', 'Not saved: ' + '; '.join(details), details)

    if assignment['field_value_errors']:
        details = [str(e) for e in assignment['field_value_errors']]
        console_logger.error("[SAVE] Field coercion errors for %s: %s", model_key, details)
        raise Refused(400, 'invalid_field', 'Invalid field values', details)

    from apps.core.services.save_envelope import refused_by_schema
    envelope_error = refused_by_schema(obj, model_key, data, snapshot)
    if envelope_error:
        raise Refused(400, 'envelope_invalid',
                      f'Envelope validation failed: {envelope_error}', envelope_error)

    universal = getattr(settings, 'UNIVERSAL_API_VALIDATE', False)
    if (universal or (norm_key == 'orgs' and getattr(settings, 'ORGS_VALIDATE_API', False))) \
            and hasattr(obj, 'api_validate_payload'):
        try:
            ok, errors = obj.api_validate_payload(data, is_update)
        except Exception as e:  # noqa: BLE001
            logger.warning("validation_exception model=%s error=%s", model_key, e)
            raise Refused(400, 'validation_exception', 'Validation failed', [str(e)])
        if not ok:
            logger.info("validation_failed model=%s errors=%s", model_key, errors)
            raise Refused(400, 'validation_failed', 'Validation failed', errors)

    empty = assignment['not_cleared']
    return [f'Not cleared: {", ".join(empty)}. An empty value (null) changes nothing; {{"mode": "delete"}} clears a '
            f'field.'] if empty else []


def _terms_are_named(obj, snapshot: Dict[str, Any]) -> None:
    """Terms are text — a Term ida (Bill, 2026-10-22). Every record that carries
    ``terms`` (orgs, documents, ledger, cash) is checked here when the value changes:
    an ida in another case is stored in the Term's spelling, an unknown one is refused
    with the valid idas. A value already stored is left alone until it is rewritten."""
    if 'terms' not in {f.name for f in obj._meta.concrete_fields}:
        return
    if obj.terms == snapshot.get('terms'):
        return
    from apps.accounts.services.terms_ledger import named_term_ida
    try:
        ida = named_term_ida(obj.terms)
    except ValueError as e:
        raise Refused(400, 'invalid_terms', str(e), [f'terms: {e}'])
    if obj.terms:
        obj.terms = ida


def _price_level_is_named(obj, snapshot: Dict[str, Any]) -> None:
    """Price levels are retail, wholesale, distributor and sample — only those (Bill,
    2026-10-22). Orgs, documents and lines carry ``price_level``; when it changes, one of
    the four in another case is stored lowercase, anything else is refused naming the four
    (the invalid_terms pattern). A value already stored is left alone until rewritten."""
    if 'price_level' not in {f.name for f in obj._meta.concrete_fields}:
        return
    if obj.price_level == snapshot.get('price_level'):
        return
    from apps.products.services.price_resolver import named_price_level
    try:
        obj.price_level = named_price_level(obj.price_level)
    except ValueError as e:
        raise Refused(400, 'invalid_price_level', str(e), [f'price_level: {e}'])


# ── what this save changed ────────────────────────────────────────────

def _values_are_listed(actor: Actor, obj, snapshot: Dict[str, Any], model_key: str) -> None:
    """A field with a list in its model's definition holds a listed value (select_lists.py).
    Checked when a value is set or changed, after the hooks, which may set it; a stored value is
    left alone until it is rewritten. A person is asked first (value_not_listed carries what to
    add and whether they may; Bill, 2026-10-29). Code is refused (Bill, 2026-11-04): a value code
    writes that is not on the list is a bug in the writer, not a new value; adding it as it saved
    is how 'cancelled' and 'completed' joined lists beside 'canceled' and 'complete'."""
    from apps.core.services import select_lists
    changed = {f.name: getattr(obj, f.attname, None) for f in obj._meta.concrete_fields
               if getattr(obj, f.attname, None) != snapshot.get(f.name)}
    off = select_lists.unlisted(model_key, changed)
    if not off:
        return
    names = ', '.join(f"{field} '{value}'" for field, value in off.items())
    if actor.kind not in ('user', 'staff'):
        raise Refused(400, 'value_not_listed',
                      f"Not on the {model_key} list: {names}. Code wrote it: fix the writer, or a "
                      f"staff member adds the value to the list first.",
                      {'model_name': model_key, 'unlisted': off, 'may_add': {}})
    from apps.support.services import campaigns
    may_add = {f: (campaigns.may_add(actor) if select_lists.owned_by_campaigns(model_key, f)
                   else select_lists.may_add(actor)) for f in off}
    ask = ('Add it to the list and save again?' if all(may_add.values())
           else 'Choose a listed value, or ask an admin to add it.')
    raise Refused(400, 'value_not_listed', f"Not on the {model_key} list yet: {names}. {ask}",
                  {'model_name': model_key, 'unlisted': off, 'may_add': may_add})


def _values_fit(obj, snapshot: Dict[str, Any], model_key: str) -> None:
    """A text value fits its column. The database refuses one that is too long with its own
    words ("value too long for type character varying(5)"), which names no field and reached the
    screen as a 500 (a phone's country_code typed as "United States"; Bill, 2026-12-11). Checked
    on what this save set or changed, after the hooks; the refusal names the field, its room and
    what the field is for."""
    long = []
    for f in obj._meta.concrete_fields:
        limit = getattr(f, 'max_length', None)
        value = getattr(obj, f.attname, None)
        if limit and isinstance(value, str) and len(value) > limit and value != snapshot.get(f.name):
            long.append((f, value, limit))
    if not long:
        return
    parts = []
    for f, value, limit in long:
        shown = value if len(value) <= 40 else value[:40] + '…'
        hint = f' {f.help_text}.' if getattr(f, 'help_text', '') else ''
        parts.append(f"{f.name} holds {limit} characters and '{shown}' is {len(value)}.{hint}")
    raise Refused(400, 'value_too_long', f"Too long for {model_key}: {' '.join(parts)}",
                  {'model_name': model_key,
                   'fields': {f.name: {'max_length': limit, 'length': len(value)} for f, value, limit in long}})


def _snapshot(obj) -> Dict[str, Any]:
    """Copies, not references: assignment merges JSON envelopes in place."""
    return {f.name: copy.deepcopy(getattr(obj, f.attname, None))
            for f in obj._meta.concrete_fields}


def _changed(obj, snapshot: Dict[str, Any]) -> frozenset:
    """The fields whose value the payload changed — what ``when_changed`` means. A key
    that arrives with the value it already had is not a change."""
    return frozenset(f.name for f in obj._meta.concrete_fields
                     if getattr(obj, f.attname, None) != snapshot.get(f.name))


# ── the door ──────────────────────────────────────────────────────────

@transaction.atomic
@cost_log.in_act
def save_record(actor: Actor, data: dict, *, model_key: Optional[str] = None,
                record_id=None, expected_version=None,
                server_set: Optional[Dict[str, Any]] = None, new: bool = False,
                lines_cost_is_servers: bool = False) -> SaveResult:
    """Write one record. The only path that does.

    ``data`` is the payload as the caller holds it (already parsed; dot-paths and the
    ``record``/``data`` envelopes are the HTTP layer's business). ``model_key`` defaults
    to ``data['model_name']``.

    ``server_set`` is what the server authored, not the caller — a converted document's
    header built from its source (lineage, tax setup, commission, discount). It is merged
    after the role's field filter, so a role that may not type those fields still carries
    them forward; everything else (create rights, scope, hooks) is still the actor's.

    ``lines_cost_is_servers``: the cost on this payload's lines was put there by the server's own
    code (a clone copies its source lines, Add Time prices the hours), not typed by the caller, so
    it stands for a caller who is not shown cost (drop_unseen_cost takes only what a caller typed).
    Everything else about the lines is still judged as the actor's.

    ``new`` is the `new` verb's: the record is saved empty and marked ``config.is_new``
    (see ``_mark_new``). Only ``verbs.VERBS['new']`` passes it.

    Raises ``Refused`` with the status and code the caller should answer with.
    """
    model_cls, model_key, norm_key = resolve_model(
        model_key or data.get('model_name') or '')

    if record_id is None:
        record_id = data.get('id')
    keep_uuid = None
    if not record_id and data.get('uuid'):
        record_id, keep_uuid = _by_uuid(model_cls, data['uuid'])
    if expected_version is None:
        expected_version = data.get('version')

    _saved_search_guard(actor, model_cls, model_key, data, record_id)

    obj, created = _load_or_new(actor, model_cls, model_key, record_id, expected_version)
    is_update = not created
    if created and keep_uuid:
        obj.uuid = keep_uuid                   # a new record keeps the uuid it arrived with

    if server_set:
        data = {k: v for k, v in data.items() if k not in server_set}
    with unit_of_work():
        ctx = _write(actor, obj, model_cls, model_key, norm_key,
                                    data, is_update, server_set=server_set, new=new,
                                    lines_cost_is_servers=lines_cost_is_servers)
        if model_key == 'contact' and actor.kind == 'sync' and obj.email and (created or 'email' in ctx.changed):
            from apps.communications.services import login_address
            login_address.hold(obj, actor)
    # Derived work — a document's totals — happened once, on the way out of the unit, so
    # what is read back here is what the caller will be told.
    obj.refresh_from_db()

    messages = list(ctx.messages)
    if data.get('lines') or (server_set or {}).get('lines'):
        from apps.transactions.services.line_door import stock_waiting
        messages += stock_waiting(obj)

    # What the caller is told of the record is what a read would tell them (L9-001).
    from apps.core.services.field_projection import written_record
    record = written_record(actor, model_key, obj)
    # A record its maker is not then shown (an item, unpublished: access.PUBLISHED_MODELS) is said, and what a
    # read would not tell them the answer does not either.
    from apps.core.services.record_serialize import waiting_to_be_published
    not_published = waiting_to_be_published(actor, model_key, obj, made=created)
    if not_published:
        record = {k: record[k] for k in ('id', 'ida') if k in record}
        messages.append(not_published)

    result = SaveResult(
        obj=obj, obj_id=getattr(obj, 'id', None), model_key=model_key, created=created,
        record=record, version=getattr(obj, 'version', None), linked=ctx.linked,
        messages=messages, not_published=not_published,
        warning=_setting_warning(actor, model_key, obj),
    )
    console_logger.info("[SAVE] %s #%s saved by %s", model_key, result.obj_id, actor.describe())
    return result


#: The language when a person has none (contact.prefs.language empty, or no person).
DEFAULT_LANGUAGE = 'en'


#: The translated fields: {language: text}. Not every JSON field named in _I18N_FIELDS is a
#: translation — languages and assigned_to are lists, *_by is audit data (Fable, 2026-09-26).
TRANSLATED_FIELDS = frozenset({'action', 'description'})


def actor_language(actor: Actor) -> str:
    """The language this actor writes in: their contact's ``prefs.language``, else en. A value
    that is not a two-letter code (a dot-path write skips the envelope check) is never used
    as a translation key."""
    prefs = getattr(getattr(actor, 'user', None), 'prefs', None)
    code = str((prefs or {}).get('language') or '').strip().lower() if isinstance(prefs, dict) else ''
    return code if re.fullmatch(r'[a-z]{2}', code) else DEFAULT_LANGUAGE


def _wrap_i18n(model_cls, data: dict, language: str) -> dict:
    """A bare string for a translated field is that field in the writer's language.

    Before the role filter: the filter keeps only enumerated leaves (``action.en``), so a
    bare ``action`` string was dropped — a 200 that stored nothing (allie-76, 2026-09-26).
    """
    from django.db.models import JSONField

    # Only a JSON field is translated: `description` is i18n on an action, plain text on an item.
    translated = {f.name for f in model_cls._meta.concrete_fields
                  if f.name in TRANSLATED_FIELDS and isinstance(f, JSONField)}
    wrapped = {}
    for k, v in data.items():
        if k not in translated:
            continue
        # The field-op form {mode|task: 'update', value: '…'} carries a bare string too.
        if (isinstance(v, dict) and set(v) <= {'mode', 'task', 'value'}
                and v.get('mode', v.get('task')) == 'update' and isinstance(v.get('value'), str)):
            v = v['value']
        if isinstance(v, str):
            wrapped[k] = {language: v}
    return {**data, **wrapped} if wrapped else data


def _mark_new(obj, model_key: str, data: dict, new: bool) -> None:
    """``config.is_new`` — the record was saved empty by `new` and handed to the front end.

    Bill, 2026-09-26: the hooks case on it to populate a naked record (``if config.is_new``);
    the next save removes it. The door alone writes it: a payload's value (the front end
    echoes the whole record on its first save) is overwritten, not refused.
    """
    config = getattr(obj, 'config', None)
    if config is None and hasattr(obj, 'config'):
        config = {}                           # an envelope not yet set is an empty one
    if not isinstance(config, dict):
        if new:      # a hook casing on config.is_new would never fire: say so
            console_logger.warning("[SAVE] %s: config is not a dict; not marked is_new", model_key)
        return
    sent = data.get('config')
    if (isinstance(sent, dict) and 'is_new' in sent) or 'config.is_new' in data:
        console_logger.debug("[SAVE] %s: config.is_new in the payload is the door's; ignored",
                             model_key)
    if new:
        obj.config = {**config, 'is_new': True}
    else:
        from apps.core.services.new import clear_mark
        clear_mark(obj)


def _write(actor: Actor, obj, model_cls, model_key: str, norm_key: str, data: dict,
           is_update: bool, server_set: Optional[Dict[str, Any]] = None, new: bool = False,
           lines_cost_is_servers: bool = False):
    """Authorize, assign, before, persist, flush, after — inside one unit of work."""
    data = _wrap_i18n(model_cls, data, actor_language(actor))
    # A cost on the lines is the server's own (lifted past the role's edit list and put back, as
    # server_set is for the header) or the caller's, which is dropped first when their role is not
    # shown cost: said in a message, not refused as a field outside their edit list.
    from apps.core.services.save_line_processing import drop_unseen_cost
    cost_dropped, servers_cost = '', None
    if lines_cost_is_servers and isinstance(data.get('lines'), list):
        servers_cost = [line.pop('cost', None) if isinstance(line, dict) else None for line in data['lines']]
    else:
        cost_dropped = drop_unseen_cost(actor, model_key, data)
    data = _authorize(actor, obj, model_cls, model_key, data, is_update)
    not_saved = not_saved_message(actor, obj)
    if is_update and not_saved and not server_set and not _asks_for_something(data):
        # Nothing sent may be kept, so there is nothing to save: no hook runs, no version moves (L9-004).
        ctx = HookContext(actor=actor, verb='save', model_key=model_key, obj=obj, data=data, is_update=True)
        ctx.messages += [m for m in (not_saved, cost_dropped) if m]
        return ctx
    if servers_cost is not None:
        lines = data.get('lines')
        if not isinstance(lines, list) or len(lines) != len(servers_cost):
            raise Refused(500, 'lines_changed', 'The lines were changed on the way in; nothing was saved.')
        for line, cost in zip(lines, servers_cost):
            if cost is not None:
                line['cost'] = cost
    if server_set:
        data.update(copy.deepcopy(server_set))
    _results_are_computed(model_key, data)
    _tick_boxes_are_booleans(model_key, data)
    snapshot = _snapshot(obj)
    from apps.core.services import cost_log
    from apps.core.services.access import REP_SELLS
    notes = _assign(obj, data, model_cls, model_key, norm_key, is_update, snapshot)
    commission_whole = True
    if model_key in REP_SELLS and 'commission' not in (server_set or {}):       # a conversion's is the server's copy
        from apps.core.services.field_projection import SHARED_COMMISSION, with_hidden_commission
        obj.commission, commission_whole = with_hidden_commission(actor, snapshot.get('commission'), obj.commission)
    cost_log.hold(actor, model_key, obj, snapshot)     # the log only loses entries, and only to a person
    if 'comments' in snapshot and 'comments' not in (server_set or {}) and obj.comments != snapshot['comments']:
        from apps.core.services.comment_stamp import settle_sent
        obj.comments = settle_sent(actor, obj.comments, snapshot['comments'])
    if is_update and 'comments' in snapshot:
        from apps.core.services.comment_stamp import hold_emailed
        if hold_emailed(obj, snapshot['comments']):
            notes.append('Kept with your comments: the line that says this was emailed.')
    fill_defaults(obj, model_key, data, named=bool(snapshot.get('ida')))   # the save that first names a record fills its blanks (106)
    _terms_are_named(obj, snapshot)
    _price_level_is_named(obj, snapshot)
    # After the payload, before the hooks: the hooks see the mark, and no payload sets it.
    _mark_new(obj, model_key, data, new)

    # The branch — WC2's `Case of` on the table, dispatched by name — and then the
    # user's hook for this slot. Everything after the base is what every model gets.
    ctx = HookContext(actor=actor, verb='save', model_key=model_key, obj=obj, data=data,
                      is_update=is_update, changed=_changed(obj, snapshot), was=snapshot,
                      costs_are_servers=lines_cost_is_servers,   # a clone's costs are a copy, not the caller's figures
                      servers=frozenset(server_set or ()))
    ctx.messages += notes
    if not_saved:
        ctx.messages.append(not_saved)
    if cost_dropped:
        ctx.messages.append(cost_dropped)
    if not commission_whole:
        ctx.messages.append(SHARED_COMMISSION)
    verbs.before(ctx)
    # A record's own action links save as the actions' display summaries (action_summary).
    from apps.core.services import action_summary
    action_summary.fill_own(obj, snapshot.get('refs'))
    # What the before hooks assigned is part of what this save changed.
    ctx.changed = _changed(obj, snapshot)
    _values_are_listed(actor, obj, snapshot, model_key)
    _values_fit(obj, snapshot, model_key)
    _tick_boxes_are_the_actors(actor, obj, snapshot, model_key, is_update)
    if model_key == 'setting':
        from apps.core.services.company_profile import keep_sign_off
        keep_sign_off(obj, snapshot)

    try:
        obj.save()
    except JsonTooLarge as e:
        console_logger.warning("[SAVE] %s", e)
        raise Refused(400, 'record_too_large', str(e),
                      {'field': e.field, 'size': e.size, 'limit': e.cap})
    except DjangoValidationError as e:
        details = (list(e.message_dict.items()) if hasattr(e, 'message_dict')
                   else list(getattr(e, 'messages', [str(e)])))
        flat = ([f"{k}: {'; '.join(map(str, v))}" for k, v in details]
                if details and isinstance(details[0], tuple) else [str(d) for d in details])
        console_logger.warning("[SAVE] Validation failed on %s: %s", model_key, flat)
        raise Refused(400, 'validation_failed', 'Validation failed', flat)

    _within_scope(actor, obj, model_key)
    if 'customer' in ctx.changed and 'customer_id' not in (server_set or {}):
        _rep_names_their_own_customer(actor, obj, model_key)
    ctx.messages += _post_persist(obj, data, model_key, actor=actor, our_lines='lines' in (server_set or {}))
    flush()
    # The recompute wrote the document through its own instance; the after hooks, and the
    # keyword save below, must start from what it wrote — not overwrite it.
    obj.refresh_from_db()
    _log_unlocked(actor, obj, model_key, snapshot)
    verbs.after(ctx)
    behaviour_for(model_key).judge_stored(ctx)
    # Two-sided links: the records this one's action/document links changed list it back.
    from apps.core.services import reciprocal_links
    reciprocal_links.keep(model_key, snapshot.get('refs'), obj)
    # An action that changed what it shows refreshes its summary on every record it links.
    if model_key == 'action' and ctx.changed & set(action_summary.SHOWN_FIELDS):
        action_summary.refresh_linked(obj)
    # A changed field other records copy into their refs.links goes on Alice's stack: her sweep
    # rewrites the copies when load is low (links_sync.py). A new record has no copies yet.
    if ctx.is_update:
        from apps.core.services import links_sync
        links_sync.enqueue(obj, ctx.changed)

    # Keywords are updated synchronously so the response carries the current ones — but
    # written only if they changed. WC2's tail was `If (Modified record) SAVE RECORD`,
    # a conditional save; ours was unconditional, which is why a plain create came out
    # at version 2 (allie-36's WC2 audit, 2026-09-22).
    try:
        if hasattr(obj, 'update_keywords'):
            with transaction.atomic():
                before = copy.deepcopy((obj.refs, obj.metadata))
                obj.update_keywords()
                if (obj.refs, obj.metadata) != before:
                    obj.save(update_fields=['refs', 'metadata', 'version', 'dt_modified'])
    except Exception as e:  # noqa: BLE001 — the save stands and says so; the record stays marked for the refresh task
        console_logger.error("[SAVE] Error updating keywords: %s", e)
        ctx.messages.append('Saved. Its search words could not be refreshed, so a search finds it by the '
                            'words it had; the scheduled refresh tries again.')

    return ctx


def _tick_boxes_are_booleans(model_key: str, data: dict) -> None:
    """A contact's is_superuser, is_staff and is_active take true or false and nothing else, from
    every actor: text or a number would be read one way by a guard and another by the field."""
    if model_key != 'contact':
        return
    from apps.core.views.save_view import tick_box_shape_denial
    denial = tick_box_shape_denial(data)
    if denial:
        raise Refused(400, 'not_a_boolean', denial[1], denial[0])


def _tick_boxes_are_the_actors(actor: Actor, obj, snapshot: Dict[str, Any], model_key: str,
                               is_update: bool) -> None:
    """The contact's authority tick-boxes, judged on stored-before against to-be-stored, after the
    payload and the before hooks and before the write (review of fix/w9, change 1)."""
    if model_key != 'contact' or not actor.is_guarded:
        return
    from apps.core.views.save_view import contact_tick_box_denial
    denial = contact_tick_box_denial(actor.user, obj, snapshot, is_update)
    if denial:
        console_logger.warning("[SAVE] Contact tick-box guard denied %s on contact #%s by user=%s",
                               denial[0], getattr(obj, 'id', None) or 'new', actor.user_id)
        raise Refused(403, 'contact_account_guard', denial[1], denial[0])


def _results_are_computed(model_key: str, data: dict) -> None:
    """A document's totals, and its lines' totals, are the totals engine's — never the
    caller's, whoever the caller is (recheck 2). Ignored, not refused, as a field that is
    not enumerated is (Bill, 2026-09-20); the flush writes them."""
    if model_key not in TRANSACTION_LINE_MODELS:
        return
    data.pop('totals', None)
    for line in data.get('lines') or []:
        if isinstance(line, dict):
            line.pop('totals', None)


def _portal_stamp(actor: Actor, model_key: str, obj, data: dict, is_update: bool) -> dict:
    """What the server sets when a customer or buyer writes (Bill, 2026-09-28): they order,
    pay and ask for support, always as themselves for their own customer.

    A new order, quote or cash carries their customer and them as the contact; a new action
    is linked to their customer and is theirs, and they may hold PORTAL_OPEN_ACTIONS open at
    once; a cash is a card payment (payservice) and stays one. Without the stamp a `new`
    order had no customer and its own scope check refused it (audit A3-M-6).
    """
    from apps.core.services import access
    stamped: dict = {}
    customer_ids = actor.context()['org_ids'].get('customer') or []
    if not customer_ids:
        raise Refused(403, 'no_customer_account',
                      'No customer account is linked to this login. Ask the company to link one.',
                      model_key)
    customer_id = customer_ids[0]
    if model_key == 'cash':
        from apps.transactions.services.cash.cash_commands import PAYSERVICE
        purpose = data.get('purpose', getattr(obj, 'purpose', None) if is_update else PAYSERVICE)
        if purpose != PAYSERVICE:
            raise Refused(403, 'portal_cash_is_payservice',
                          f'A payment you make is a card payment: purpose "{PAYSERVICE}".',
                          {'purpose': purpose})
        data['purpose'] = stamped['purpose'] = PAYSERVICE
    if model_key in ('order', 'quote') and isinstance(data.get('lines'), list):
        data['lines'] = stamped['lines'] = _portal_priced_lines(actor, data['lines'], customer_id)
    if is_update:
        return stamped
    if model_key in ('order', 'quote', 'cash'):
        data['customer_id'] = stamped['customer_id'] = customer_id
        data['contact_id'] = stamped['contact_id'] = actor.user_id
    elif model_key == 'action':
        from apps.core.models import Action
        open_count = (Action.objects.filter(contact_id=actor.user_id)
                      .exclude(status__in=access.PORTAL_CLOSED_ACTION_STATUSES).count())
        if open_count >= access.PORTAL_OPEN_ACTIONS:
            raise Refused(409, 'too_many_open_requests',
                          f'You have {open_count} open support requests. Add to one of them, '
                          f'or wait until one is closed.',
                          {'open': open_count, 'limit': access.PORTAL_OPEN_ACTIONS})
        from apps.orgs.models import OrgBase
        from common.denorm_registry import link_entry
        refs = {'links': {'customer': [link_entry(OrgBase.objects.get(pk=customer_id),
                                                  'customer')]}}
        data['refs'] = stamped['refs'] = refs
        data['contact_id'] = stamped['contact_id'] = actor.user_id
        data['status'] = stamped['status'] = 'open'
    return stamped


def _portal_priced_lines(actor: Actor, lines: list, customer_id: int) -> list:
    """A customer's order lines, rebuilt: they name the item and the quantity, the server
    sets the price at their price level. Nothing else they send reaches a line (no price, no
    pk). An item they cannot see (unpublished, or not in their catalog) is refused."""
    from apps.core.services.record_serialize import visible_queryset
    from apps.products.services.price_resolver import flag_below_margin, resolve_price
    items = visible_queryset('item', actor=actor)[1]
    rebuilt = []
    for line in lines:
        if not isinstance(line, dict):
            continue
        # Its uuid names the line as its id does (process_lines finds it on this document or keeps
        # it on a new line): dropped, an order sent again had every line twice.
        out = {k: line[k] for k in ('id', 'uuid', '_delete', '_dirty') if k in line}
        if line.get('_delete'):
            rebuilt.append(out)
            continue
        item_env = line.get('item') if isinstance(line.get('item'), dict) else {}
        qty_env = line.get('quantity')
        try:
            item_id = int(item_env.get('item_id'))
            qty = int((qty_env or {}).get('active') if isinstance(qty_env, dict) else qty_env)
        except (TypeError, ValueError):
            raise Refused(400, 'line_needs_item_and_quantity',
                          'Each line needs an item and a whole-number quantity.', line)
        if qty <= 0:
            raise Refused(400, 'line_quantity_positive', 'A line quantity must be above zero.', line)
        item = items.filter(pk=item_id).first()
        if item is None:
            raise Refused(400, 'item_not_available', f'Item {item_id} is not in your catalog.',
                          {'item_id': item_id})
        priced = resolve_price(item, customer_id=customer_id, qty=qty)
        flag_below_margin(item, priced, customer_id)
        out.update(_dirty=True, quantity={'active': qty}, price={'unit': float(priced.price)},
                   item={'item_id': item.pk, 'ida_item': item.ida, 'description': item.name or ''})
        rebuilt.append(out)
    return rebuilt


def _within_scope(actor: Actor, obj, model_key: str) -> None:
    """A write must land inside the writer's scope (Bill, 2026-09-23).

    The read gates filter rows that exist; on a create there is no row yet, and an update
    was checked only as it was before the change. So after the row is written — inside the
    transaction — it must pass the actor's role and scope, or the whole edit is refused and
    rolled back. A rep takes orders for their own customers; a Connection writes only what
    its scope names. Level is not checked here: the door gives a new record a level its
    creator sees, except an item, which starts unpublished and which its maker may not be
    shown (access.new_record_level; save_record then says so in its answer).
    """
    if not actor.is_guarded:
        return
    if model_key == 'contact' and obj.pk == actor.user_id:
        return                              # a person always reaches their own contact
    from apps.core.services.role_filter import edit_refusal, inject_role_filters
    seen = type(obj).objects.filter(pk=obj.pk).filter(inject_role_filters(actor, model_key)).exists()
    # A role may see a document it may not change (a rep, Q732), so a document must also land where
    # the writer may change it: a rep neither gives one of theirs away nor takes another's.
    if seen and (model_key not in TRANSACTION_LINE_MODELS or edit_refusal(actor, model_key, obj) is None):
        return
    console_logger.warning("[SAVE] %s #%s would land outside the scope of %s",
                           model_key, obj.pk, actor.describe())
    raise Refused(403, 'outside_scope',
                  f'That {model_key} would be outside what your role may reach.',
                  {'model_name': model_key})


def _rep_names_their_own_customer(actor: Actor, obj, model_key: str) -> None:
    """A rep who names the customer of a document, new or saved, names one of theirs (Bill, 2026-09-23).
    Being the rep on a document lets them change it (Q739) and opens no other rep's customer: naming one
    here would copy that customer's addresses and terms onto it. The customer a document already has, or
    was given by the server when it was made from another, is not asked about."""
    if actor.role != 'rep' or model_key not in TRANSACTION_LINE_MODELS or not obj.customer_id:
        return
    from apps.orgs.models import OrgBase
    if not OrgBase.objects.filter(pk=obj.customer_id, rep_id__in=actor.context()['org_ids'].get('rep') or []).exists():
        raise Refused(403, 'outside_scope', 'That customer is not one of yours.', {'model_name': model_key})


def _saved_search_guard(actor: Actor, model_cls, model_key: str, data: dict, record_id) -> None:
    """A saved search is a global, admin-managed Setting."""
    if model_key != 'setting' or not actor.is_guarded:
        return
    purpose = data.get('purpose')
    if purpose is None and record_id:
        purpose = model_cls.objects.filter(id=record_id).values_list('purpose', flat=True).first()
    if str(purpose or '').strip().lower() != 'search':
        return
    from apps.core.services.access import is_admin
    if not is_admin(actor):
        raise Refused(403, 'saved_search_admin_required',
                      'Only admin users can create or update saved searches', None)


def _post_persist(obj, data: dict, model_key: str, actor: Optional[Actor] = None, our_lines: bool = False) -> List[str]:
    """The tail every record gets, whatever it is: its org links denormalized, its lines
    processed, and its erosion notes filed. WC2 ran this unconditionally after the case;
    so does this. Returns notes for the caller."""
    from apps.transactions.services.denormalize_org_links import denormalize_org_links
    if denormalize_org_links(obj, model_key):
        obj.save(update_fields=['refs', 'version', 'dt_modified'])

    # A source line's own door writes its release; the line engine writes only lines.
    from apps.core.services.save_line_processing import process_lines
    process_lines(obj, data, model_key, actor=actor, ours=our_lines)
    return list(getattr(obj, '_line_notes', None) or []) + _sync_erosions(obj)


def _sync_erosions(obj) -> List[str]:
    """Erosion and small-sting notes written into metadata become Erosion records
    (moved from BaseModel.post_save_hook — every model, so it is the base's work)."""
    meta = getattr(obj, 'metadata', None)
    if not isinstance(meta, dict):
        return []
    pending = any(isinstance(entry, dict) and not entry.get('erosion_id')
                  for key in ('small_stings', 'erosions')
                  for entry in (meta.get(key) if isinstance(meta.get(key), list) else []))
    if not pending:
        return []
    try:
        from apps.accounts.services.value_erosion import sync_metadata_erosions
        count = sync_metadata_erosions(obj)
    except Exception:  # noqa: BLE001 — logged, and the save stands
        logger.exception('[SAVE] erosion sync failed for %s #%s', type(obj).__name__, obj.pk)
        return []
    return [f'{count} erosion record(s) created'] if count else []


def _setting_warning(actor: Actor, model_key: str, obj) -> Optional[str]:
    from apps.core.views.save_view import _setting_edit_warning
    try:
        return _setting_edit_warning(actor.user, model_key, obj)
    except Exception:  # noqa: BLE001 — a coaching note never fails a save
        return None
