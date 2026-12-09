"""The `new` verb — the backend makes a record and hands it to the front end.

Bill, 2026-09-26: "The creation of a record should be a backend behavior that hands the
front a new record … It is very important to properly populate a new record." The front
end never builds a record: ``POST /wcapi/<model>/`` saves an empty one and returns it with
its id. The values come afterwards, as a save (``PUT /wcapi/<model>/<id>/``).

    config.is_new → save_record (the company defaults fill it, its hooks populate) → the record

- **Defaults** are the company profile's ``config.defaults`` block for the model, written by
  the save door when a record is first given its ida (core/services/defaults.py; readme 106,
  Bill 2026-11-07 — one home for every model's defaults, not role-filtered). A rule that needs
  logic (rep = the actor, a status, a copy from a parent) is the model's code hook.
- **The mark** ``config.is_new`` is set before the hooks (``save._mark_new``), so the code
  hook and the user's ``<model>~save_pre`` Report case on ``if config.is_new``. The next
  save removes it; Alice sweeps records that keep it.
- **No values.** A body carrying fields is refused with coaching; the underscore signals a
  model's behaviour declares pass, for its hook to read.
- **Born linked.** ``_parent: {field, id}`` — the record is added from a panel of its parent
  (a customer's contacts, a contact's phones), so it is saved already pointing at it and
  keeps its ``is_new`` mark until the user's first save (Bill, 2026-10-30). The field must be
  the model's link to another record, and the role must be allowed to write it.
- **Born in another record.** ``_parent: {model, id}`` — what every screen sends (Bill,
  2026-12-08: "it should be a central service"; Q103: the door, not the browser). The door
  chooses, in this order: the new record's own field that names the parent (a contact's
  ``customer``, a touch's ``action_id``, or the one its behaviour declares in ``PARENT_FIELDS``);
  else its pair of fields for a parent of any model (``GENERIC_PARENT``: a question's
  parent_model, parent_id); else refs.links, written on both records by the save. It then copies the ids the parent holds
  that are fields of the new record (``INHERITED``: a contact made from an invoice takes the
  invoice's customer). The browser names no field and writes no link.
- **Born under an Action.** ``_parent: {link: 'action', id}`` — a purchase, work order, cash or
  return made while servicing a unit (Bill, 2026-11-29: "That action record may trigger
  purchases, workorder, cash, return ... the primary serial management is an action"). The door
  writes refs.links.action = the Action, and refs.links.serial = each unit the Action links, so
  what was done for one unit totals from the serial and from the Action. The caller must be able
  to read the Action; one that does not exist, or is not theirs to read, is refused.

Plan: Allie ``readmes/assessments/2026-09-26-new-verb.md``.
"""
from __future__ import annotations

from typing import Any, Dict

from apps.core.services.door import Actor, Refused

#: Payload keys the channel adds that are not values: the path's model, and no id.
_ENVELOPE = frozenset({'model_name', 'id'})


def new_record(actor: Actor, model_key: str, payload: dict):
    from django.core.exceptions import ObjectDoesNotExist
    from django.db import IntegrityError

    from apps.core.services.behaviours import behaviour_for
    from apps.core.services.save import resolve_model, save_record

    _model_cls, model_key, _norm = resolve_model(model_key)
    if payload.get('id') is not None:
        raise Refused(400, 'id_in_new',
                      f'new makes a record; to change {model_key} {payload["id"]}, '
                      f'PUT /wcapi/{model_key}/{payload["id"]}/.',
                      {'id': payload['id']})
    behaviour = behaviour_for(model_key)
    requires = tuple(behaviour.NEW_REQUIRES)
    accepts = requires + tuple(behaviour.NEW_ACCEPTS)
    values = sorted(k for k in payload
                    if k not in _ENVELOPE and not k.startswith('_') and k not in accepts)
    if values:
        also = f' It takes only {", ".join(requires)}.' if requires else ''
        raise Refused(400, 'new_takes_no_values',
                      f'new saves an empty {model_key} and returns it with its id; PUT the '
                      f'values to /wcapi/{model_key}/<id>/.{also} Sent: {", ".join(values)}.',
                      values)
    missing = [k for k in requires if payload.get(k) in (None, '')]
    if missing:
        raise Refused(400, 'new_requires',
                      f'A {model_key} cannot exist without {", ".join(missing)}; send '
                      f'{"them" if len(missing) > 1 else "it"} to new.', missing)

    data: Dict[str, Any] = {}
    data.update({k: v for k, v in payload.items()
                 if (k.startswith('_') and k != '_parent') or k in accepts})
    server_set = None
    if payload.get('_parent') is not None:
        parents = payload['_parent'] if isinstance(payload['_parent'], list) else [payload['_parent']]
        links: Dict[str, Any] = {}
        for parent in parents:
            born = _born_under(_model_cls, model_key, parent, actor)
            for bucket, entries in (born.pop('refs', None) or {'links': {}})['links'].items():
                links.setdefault(bucket, []).extend(e for e in entries if e not in links.get(bucket, []))
            data.update(born)
        if links:
            server_set = {'refs': {'links': links}}    # the door's links, never the caller's body
    data['model_name'] = model_key
    try:
        return save_record(actor, data, model_key=model_key, new=True, server_set=server_set)
    except (IntegrityError, ObjectDoesNotExist) as e:
        # A model that cannot be saved empty and declares nothing: coached, never a 500.
        # The fix is its behaviour's NEW_REQUIRES, or its is_new case populating it.
        detail = str(e).splitlines()[0][:200]
        raise Refused(400, 'new_incomplete',
                      f'A {model_key} cannot be saved empty ({detail}). Its behaviour must '
                      f'declare NEW_REQUIRES or populate it when config.is_new.',
                      {'model_name': model_key, 'detail': detail})


#: Parents a record is born under by refs.links rather than a field, and the buckets of the
#: parent's own links the new record carries with it.
LINK_PARENTS = {
    'action': ('serial',),              # made while servicing a unit (2026-11-29)
    'purchase': ('vendor',),            # a serial received on a purchase, with its vendor (2026-11-30)
    'vendor': (),                       # a serial received from a vendor without a purchase
    'order': ('customer',),             # a production Action on an order, with its customer
}


def _born_linked(link: str, parent_id: int, actor) -> Dict[str, Any]:
    from common.denorm_registry import link_entry
    if link not in LINK_PARENTS:
        raise Refused(400, 'parent_link', f'A record is born linked under: {", ".join(LINK_PARENTS)}; not {link}.',
                      {'link': link})
    parent = _readable(link, parent_id, actor, {'link': link, 'id': parent_id})
    own = ((parent.refs or {}).get('links') or {}) if isinstance(parent.refs, dict) else {}
    links = {link: [link_entry(parent, link)]}
    for bucket in LINK_PARENTS[link]:
        # A document's links may hold one entry as an object rather than a list, and an entry
        # without an id (an order's refs.links.customer on the demo data): only entries that name
        # a record are copied; otherwise the parent's own field is read (found 2026-11-30: a
        # production note on such an order failed with a ValueError).
        held = own.get(bucket)
        held = [held] if isinstance(held, dict) else (held if isinstance(held, list) else [])
        held = [dict(e) for e in held if isinstance(e, dict) and e.get('id')]
        if held:
            links[bucket] = held
        elif getattr(parent, f'{bucket}_id', None):
            # The parent names it by its own field (a purchase's vendor_id, an order's customer_id).
            from apps.core.services.door import resolve_model
            related = resolve_model(bucket)[0].objects.filter(pk=getattr(parent, f'{bucket}_id')).first()
            if related is not None:
                links[bucket] = [link_entry(related, bucket)]
    return {'refs': {'links': links}}


def _readable(parent_key: str, parent_id: int, actor, how: dict):
    """The parent record, refused (404, nothing made) when it does not exist or the caller cannot read it."""
    from apps.core.services.record_serialize import visible_queryset
    from apps.core.services.door import resolve_model
    parent_cls, parent_key, _n = resolve_model(parent_key)
    record = parent_cls.objects.filter(pk=parent_id).first()
    if record is None:
        raise Refused(404, 'parent_not_found', f'{parent_key} {parent_id} does not exist.', how)
    if actor is not None and not visible_queryset(parent_key, actor=actor)[1].filter(pk=parent_id).exists():
        raise Refused(404, 'parent_not_found', f'{parent_key} {parent_id} is not one you can read.', how)
    return record


def _born_by_value(field: str, parent_key: str, parent_id: int, actor) -> Dict[str, Any]:
    """{field: id} (and the parent's ida beside it, when the model keeps one) for a value-link parent."""
    record = _readable(parent_key, parent_id, actor, {'field': field, 'id': parent_id})
    out: Dict[str, Any] = {field: record.pk}
    ida_field = field[:-3] + '_ida' if field.endswith('_id') else ''
    if ida_field and getattr(record, 'ida', None):
        out[ida_field] = record.ida
    return out


def _born_under(model_cls, model_key: str, link, actor=None) -> Dict[str, Any]:
    """``{<fk>_id: id}`` for a ``_parent`` signal; refused unless the field links to a record
    that exists. Whether the role may write it is the save's field filter, as for any value.
    ``{link, id}``: the parent's refs.links, written by the door (_born_linked)."""
    from common.schemas.carrier import CarrierError, read_carrier
    try:
        parent = read_carrier({'_parent': link}).parent
    except CarrierError as e:
        raise Refused(400, 'carrier_signal', str(e), {'_parent': link})
    if parent.link:
        return _born_linked(parent.link, parent.id, actor)
    if parent.model:
        return _born_in(model_cls, model_key, parent.model, parent.id, actor)
    from apps.core.services.behaviours import behaviour_for
    value_parents = getattr(behaviour_for(model_key), 'VALUE_PARENTS', {}) or {}
    if parent.field in value_parents:
        return _born_by_value(parent.field, value_parents[parent.field], parent.id, actor)
    name = parent.field[:-3] if parent.field.endswith('_id') else parent.field
    try:
        field = model_cls._meta.get_field(name)
    except Exception:
        field = None
    if field is None or not getattr(field, 'many_to_one', False):
        links = sorted(f.attname for f in model_cls._meta.get_fields()
                       if getattr(f, 'many_to_one', False) and getattr(f, 'concrete', False))
        raise Refused(400, 'parent_field',
                      f'{parent.field} is not a link on {model_key}; its links are '
                      f'{", ".join(links) or "none"}.', {'field': parent.field})
    if not field.related_model.objects.filter(pk=parent.id).exists():
        raise Refused(404, 'parent_not_found',
                      f'{field.related_model._meta.model_name} {parent.id} does not exist.',
                      {'field': parent.field, 'id': parent.id})
    return {field.attname: parent.id}


#: The ids a parent holds that a record born in it takes, where it has a field of that name
#: (Bill, 2026-10-30; the browser's list until 2026-12-08).
INHERITED = ('contact', 'customer', 'vendor', 'project')


def _own_field(model_cls, name: str):
    """The model's own field holding a ``name`` record's id — the link ``name`` or the value
    ``name_id`` — or None."""
    for field in model_cls._meta.concrete_fields:
        if (field.name == name and getattr(field, 'many_to_one', False)) or \
                (field.name == f'{name}_id' and field.get_internal_type() in ('BigIntegerField', 'IntegerField')):
            return field
    return None


def _born_in(model_cls, model_key: str, parent_key: str, parent_id: int, actor) -> Dict[str, Any]:
    """How a record made inside ``parent_key`` ``parent_id`` belongs to it, and what it takes from it."""
    from apps.core.services.behaviours import behaviour_for
    from apps.core.services.door import resolve_model
    how = {'model': parent_key, 'id': parent_id}
    try:
        parent_key = resolve_model(parent_key)[1]
    except Exception:
        raise Refused(400, 'parent_model', f'{parent_key} is not a model a record can be made in.', how)
    parent = _readable(parent_key, parent_id, actor, how)
    declared = (getattr(behaviour_for(model_key), 'PARENT_FIELDS', {}) or {}).get(parent_key)
    field = _own_field(model_cls, declared[:-3] if declared and declared.endswith('_id') else declared) \
        if declared else _own_field(model_cls, parent_key)
    if declared and field is None:
        raise Refused(400, 'parent_field', f'{model_key} declares {declared} for a {parent_key} parent; '
                                           f'it has no such field.', how)
    must = [n for n in (getattr(behaviour_for(model_key), 'PARENT_MUST_GIVE', {}) or {}).get(parent_key, ())
            if _own_field(type(parent), n) is not None]
    if must and not any(getattr(parent, f'{n}_id', None) for n in must):
        label = getattr(parent, 'ida', None) or parent.pk
        raise Refused(400, 'parent_unassigned',
                      f'{parent_key} {label} has no {" or ".join(must)} yet. Choose it on the '
                      f'{parent_key} and save, then add the {model_key}.', {**how, 'needs': must})
    born: Dict[str, Any] = {}
    value_parents = getattr(behaviour_for(model_key), 'VALUE_PARENTS', {}) or {}
    if field is not None and value_parents.get(field.attname) == parent_key:
        born.update(_born_by_value(field.attname, parent_key, parent.pk, actor))
    elif field is not None:
        born[field.attname] = parent.pk
    elif getattr(behaviour_for(model_key), 'GENERIC_PARENT', None):
        model_field, id_field = behaviour_for(model_key).GENERIC_PARENT
        born.update({model_field: parent_key, id_field: parent.pk})
    else:
        from apps.core.services.reciprocal_links import _linkable
        if _linkable(parent_key) is None or _linkable(model_key) is None:
            raise Refused(400, 'parent_no_way',
                          f'A {model_key} has no field for a {parent_key} and the two cannot list each '
                          f'other in refs.links; it cannot be made in a {parent_key}.', how)
        born.update(_born_linked(parent_key, parent.pk, actor) if parent_key in LINK_PARENTS
                    else {'refs': {'links': {parent_key: [_entry(parent, parent_key)]}}})
    for name in INHERITED:
        own = _own_field(model_cls, name)
        value = getattr(parent, f'{name}_id', None)
        if own is not None and value and name != parent_key and own.attname not in born:
            born[own.attname] = value
    return born


def _entry(record, bucket: str) -> Dict[str, Any]:
    from common.denorm_registry import link_entry
    return link_entry(record, bucket)


def clear_mark(obj) -> None:
    """The record is no longer new: the next save (``save._mark_new``), or for a card Cash
    the gateway's reply (``cash_commands.record_outcome``)."""
    config = getattr(obj, 'config', None)
    if isinstance(config, dict) and 'is_new' in config:
        obj.config = {k: v for k, v in config.items() if k != 'is_new'}
        # For the model's own save(): this save fills a record `new` saved empty, so what a
        # model seeds on its first insert (a Cash's available, tendered) is seeded now.
        obj._filling_new = True
