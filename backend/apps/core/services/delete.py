"""The delete door — the one path a record is removed through.

Bill, 2026-09-22: *"Having every save, get, delete flow through their own individual
channel creates a maintainable system. There are few places to audit."*

Delete has the same shape as save and a shorter body: resolve, authorize, then let the
record's own guards have their say. Those guards already exist and are good — the
hard-delete rule refuses a journalized or reconciled document, the cash door refuses a
document with money applied and reverses what a delete is allowed to remove, and
``Model.delete()`` overrides carry the rest. What was missing was a single place they
were reached from: admin, commands and sync each called ``obj.delete()`` on their own.

A refusal from a guard is coaching, not a crash: it comes back as ``Refused`` with a code
and the message the guard wrote, so the caller can show it to the person who tried.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, List, Optional

from django.db import transaction

from apps.core.services import cost_log, verbs
from apps.core.services.behaviours import HookContext
from apps.core.services.door import Actor, Refused, acts, resolve_model

console_logger = logging.getLogger('console')


@dataclass
class DeleteResult:
    deleted: bool
    obj_id: Any
    model_key: str
    messages: List[str] = field(default_factory=list)

    def payload(self) -> dict:
        out = {'deleted': self.deleted, 'id': self.obj_id, 'model_name': self.model_key}
        if self.messages:
            out['messages'] = self.messages
        return out


def _who_may(actor: Actor, model_cls, model_key: str, spelled: str) -> str:
    """The refusal of a role that does not delete: who does, and what this person can do instead (Bill, 2026-11-28:
    "delete: admin and superuser only, anyone may set status `delete` to flag"). The flag is named only to a role
    that may change the record, on a model that has a status."""
    from apps.core.services import access
    from apps.transactions.services import ended          # `delete` is one of the words that end a document (NEGATING)
    roles = access.who_deletes(model_key)
    who = (' or '.join(filter(None, [', '.join(roles[:-1]), roles[-1]])) if len(roles) > 1 else roles[0]) if roles else ''
    said = f'Your role may not delete {spelled} records' + (f': a person whose role is {who} can.' if who else '.')
    block = access.block_for(actor, model_key) or {}
    if block.get('edit') and any(f.name == 'status' for f in model_cls._meta.concrete_fields):
        said += (f' To have this one deleted, set its status to {access.DELETE_FLAG} and save: that flags it for them'
                 + (', and ends it as a void or a cancel does.' if model_key in ended.KINDS else '.'))
    return said


@acts
@cost_log.in_act
@transaction.atomic
def delete_record(actor: Actor, model_key: str, record_id, *,
                  visible_only: bool = True) -> DeleteResult:
    """Remove one record. The only path that does.

    ``visible_only`` applies the caller's row visibility: a record they could not see answers 404,
    as it does to a save. A system actor sees everything, and is told ``deleted: False`` when there
    was nothing there.
    """
    if not model_key or record_id is None:
        raise Refused(400, 'invalid_payload', 'invalid payload',
                      {'model_name': model_key, 'id': record_id})

    model_cls, model_key, _norm = resolve_model(model_key)
    from apps.core.services.field_leaves import canonical_key
    spelled = canonical_key(model_key) or model_key        # time_entry, as the model is spelled, not timeentry

    if actor.is_guarded:
        # The role's `delete` flag (wc:model Setting config.access), or superuser for
        # the open-read models.
        from apps.core.services.role_filter import can_delete
        if not can_delete(actor, model_key):
            raise Refused(403, 'delete_not_permitted', _who_may(actor, model_cls, model_key, spelled),
                          {'model_name': model_key, 'id': record_id})

    obj = _find(actor, model_cls, model_key, record_id, visible_only)
    if obj is not None:
        # The row lock journalize takes (verbs._command_record), and the copy read under it is the one judged: a document
        # journalized since the read above is refused as journalized, not deleted with its GL rows left behind.
        obj = model_cls.objects.select_for_update().filter(pk=obj.pk).first()
    if obj is None:
        if actor.is_guarded and visible_only:     # the save door's words: gone, or not one they may see
            from apps.core.services.record_serialize import unseen
            raise unseen(actor, model_key, record_id)
        return DeleteResult(deleted=False, obj_id=record_id, model_key=model_key)

    if actor.is_guarded:
        # Wide visibility, narrow edit, for a delete as for a save (L9-017): a record outside the
        # role's edit scope is not one it removes.
        from apps.core.services.role_filter import edit_refusal
        refusal = edit_refusal(actor, model_key, obj, 'delete')
        if refusal:
            raise Refused(403, *refusal, {'model_name': model_key, 'id': record_id})

    # The same structure as every verb: code before, user before, the base, then code
    # after and user after — the after hooks only once the record is really gone.
    ctx = HookContext(actor=actor, verb='delete', model_key=model_key, obj=obj,
                      data={'id': record_id}, is_update=True)
    verbs.before(ctx)
    pk = obj.pk
    refs_before = getattr(obj, 'refs', None)
    try:
        obj.delete()
    except Refused:
        raise
    except Exception as e:  # noqa: BLE001
        # A guard refusing is the usual case here: the hard-delete rule, the cash door,
        # a model's own delete(). Their message is written for a person, so it is the
        # answer — not a 500 with the word "failed" in it.
        message = str(e) or f'{spelled} {record_id} cannot be deleted.'
        console_logger.info("[DELETE] Refused on %s #%s: %s", model_key, record_id, message)
        raise Refused(409, 'delete_refused', message,
                      {'model_name': model_key, 'id': record_id}) from e

    obj.pk = pk     # Django clears it; the after hooks name the record that was removed
    # Two-sided links: the records it was linked with no longer list it.
    from apps.core.services import reciprocal_links
    obj.refs = refs_before
    reciprocal_links.forget(model_key, obj)
    verbs.after(ctx)
    console_logger.info("[DELETE] %s #%s deleted by %s", model_key, record_id, actor.describe())
    return DeleteResult(deleted=True, obj_id=record_id, model_key=model_key,
                        messages=ctx.messages)


def _find(actor: Actor, model_cls, model_key: str, record_id, visible_only: bool):
    if not actor.is_guarded or not visible_only:
        return model_cls.objects.filter(pk=record_id).first()
    from apps.core.services.record_serialize import visible_queryset
    _cls, qs = visible_queryset(model_key, actor=actor)
    return qs.filter(pk=record_id).first()
