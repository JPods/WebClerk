"""What pointed at a record merged away points at the one kept (L1-038).

A merge deletes its losers, and the delete clears every link to them: an organization's orders,
payments, items and people lost their customer or vendor, and a person's addresses lost their
owner. So before a loser goes, whatever names it is given the winner instead (record_dedup calls):

    refuse(loser)                    what may not be moved stops the merge, before anything is written
    reached = follow(loser, winner)  what names the loser, by column and by refs.links
    delete_record(loser)
    take_links(loser, winner)        what the loser listed, the winner lists
    take_reached(reached, winner)    a person's own email, phone, address and domain records: after
                                     the delete, because an address belongs to one contact at a time

What may not be moved:
  - an organization named on a posted record or a ledger row: the delete guard's own rule and words
    (transactions/services/org_delete_guard.py; Bill, Q558). Asked first, while the records still
    name the loser; once they were moved the guard would find nothing to refuse.
  - anything else a posted record or a ledger row names (a contact, a rep): neither is rewritten.
  - a record that another must have (a person's hours: on_delete PROTECT).
  - any other model with a column pointing at it: moving an item's lines and layers is a stock
    adjustment, not a change of link.

Links are written by each record's own ``save()``, not the save door: the door would take the
winner's addresses onto each order and price its lines again (party_fill, reprice), and refuses a
contact that leaves its organization by a save. A merge says two records were one all along; it
changes no price and no address on a document.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Tuple

from django.db import models

from apps.core.services.door import Refused

#: Plain id columns that name an organization, or a contact, by the column's name (cross-record ids
#: are BigIntegers, not foreign keys). A column of these names on any model is one.
ORG_COLUMNS = ('customer_id', 'vendor_id', 'manufacturer_id', 'rep_id', 'org_id')
CONTACT_COLUMNS = ('contact_id', 'assigned_to_id')
#: Columns that name a record beside the model it is of.
PAIRS = (('target_model', 'record_id'), ('model_name', 'record_id'), ('parent_model', 'parent_id'),
         ('source_model', 'source_id'))
#: Never rewritten, nor do they hold a merge: what happened stays as it was written, and a person's
#: own screen settings go with the login they were made for.
LEFT = frozenset({'log', 'gljournal', 'logentry', 'outstandingtoken', 'setting'})
#: A person's own records of how to reach them.
REACHED_BY = ('email', 'phone', 'address', 'domain')


def _is_org(obj) -> bool:
    from apps.orgs.models.base import OrgBase
    return isinstance(obj, OrgBase)


def _is_contact(obj) -> bool:
    from apps.core.models import Contact
    return isinstance(obj, Contact)


def _tables() -> List[type]:
    from apps.core.services.links_sync import concrete_models_with
    return [m for m in concrete_models_with('id') if m._meta.model_name not in LEFT]


def _foreign_keys(obj) -> List[Tuple[type, models.Field]]:
    return [(rel.related_model, rel.field) for rel in obj._meta.concrete_model._meta.related_objects
            if not rel.many_to_many and rel.related_model._meta.model_name not in LEFT]


def _plain_columns(obj) -> List[Tuple[type, str]]:
    names = (ORG_COLUMNS if _is_org(obj) else CONTACT_COLUMNS if _is_contact(obj)
             else (f'{obj._meta.model_name}_id',))
    return [(m, f.name) for m in _tables() for f in m._meta.concrete_fields
            if f.name in names and not f.is_relation]


def _keys(obj) -> List[str]:
    """What a record of this model is called where a model is named in text."""
    from apps.core.services.links_sync import buckets_for, origin_key
    return sorted({obj._meta.model_name, *buckets_for(origin_key(type(obj)) or '')})


def _by_column(obj) -> Iterable[Tuple[type, str, models.QuerySet]]:
    """(model, column, rows) for every column that names ``obj`` by its id alone."""
    for model, field in _foreign_keys(obj):
        yield model, field.attname, model._base_manager.filter(**{field.attname: obj.pk})
    for model, column in _plain_columns(obj):
        yield model, column, model._base_manager.filter(**{column: obj.pk})


def _by_pair(obj) -> Iterable[Tuple[type, str, models.QuerySet]]:
    """The same, where the column names a record beside the model it is of (a document's record_id)."""
    for model in _tables():
        columns = {f.name for f in model._meta.concrete_fields}
        for named, column in PAIRS:
            if named in columns and column in columns:
                yield model, column, model._base_manager.filter(**{f'{named}__in': _keys(obj), column: obj.pk})


def refuse(loser) -> None:
    """Refused, with nothing written, when what names ``loser`` may not be moved to another."""
    key = loser._meta.model_name
    if _is_org(loser):
        from apps.transactions.services import org_delete_guard
        try:
            org_delete_guard.refuse_delete_with_business(type(loser), loser)
        except org_delete_guard.OrgHasPostedBusiness as e:
            raise Refused(409, 'merge_refused', str(e), {'model_name': key, 'id': loser.pk}) from e
        except org_delete_guard.OrgHasOpenBusiness:
            pass                              # open business moves to the winner, still open
    moves = _is_org(loser) or _is_contact(loser)
    needed = {(m, f.attname) for m, f in _foreign_keys(loser) if f.remote_field.on_delete is models.PROTECT}
    held: Dict[str, int] = {}
    for model, column, rows in _by_column(loser):
        kind = str(model._meta.verbose_name_plural)
        if moves and model._meta.model_name != 'ledger' and (model, column) not in needed:
            if not any(f.name == 'dt_journaled' for f in model._meta.concrete_fields):
                continue
            kind, rows = f'posted {kind}', rows.filter(dt_journaled__gt=0)
        n = rows.count()
        if n:
            held[kind] = held.get(kind, 0) + n
    if held:
        listed = ', '.join(f'{n} {kind}' for kind, n in sorted(held.items()))
        raise Refused(409, 'merge_refused',
                      f'{key} #{loser.pk} is named on {listed}, which a merge does not move. Nothing was merged. '
                      f'Keep this one and merge the other into it, or make it inactive (is_active off).',
                      {'model_name': key, 'id': loser.pk})


def follow(loser, winner) -> Dict[str, List[int]]:
    """Every record that names ``loser`` names ``winner``. Returns the ids of a contact's own
    email, phone, address and domain records, for ``take_reached`` once the loser is gone."""
    from apps.transactions.models.base_line_model import BaseLineCore
    reached: Dict[str, List[int]] = {}
    for model, column, rows in (*_by_column(loser), *_by_pair(loser)):
        if model._meta.model_name in REACHED_BY and _is_contact(loser):
            reached[model._meta.model_name] = list(rows.values_list('pk', flat=True))
        elif issubclass(model, BaseLineCore):      # as the header brings its lines into agreement
            rows.update(**{column: winner.pk})      # (_cascade_parties_to_lines): no figure is worked again
        else:
            for row in rows:
                setattr(row, column, winner.pk)
                _org_snapshot(row)
                row.save()
    for bucket in _keys(loser):
        _rename_in_links(bucket, loser, winner)
    return reached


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


def _rename_in_links(bucket: str, loser, winner) -> None:
    """A record that lists the loser in refs.links.<bucket> lists the winner there, once."""
    from apps.core.services import links_sync
    Q, holds = links_sync.Q, f'refs__links__{bucket}__contains'
    fresh = {'id': winner.pk} if bucket in links_sync.SYNCED_ELSEWHERE else links_sync.fresh_entry(winner, bucket)

    def renamed(refs):
        links = refs['links']
        listed = any(isinstance(e, dict) and str(e.get('id')) == str(winner.pk) for e in links[bucket])
        kept = []
        for entry in links[bucket]:
            if not isinstance(entry, dict) or str(entry.get('id')) != str(loser.pk):
                kept.append(entry)
            elif not listed:
                kept.append({**{k: v for k, v in entry.items() if k in links_sync.LINK_OWN_KEYS}, **fresh, 'id': winner.pk})
                listed = True
        return {**refs, 'links': {**links, bucket: kept}}, True
    for holder in links_sync.models_with_refs():
        rows = holder._base_manager.filter(Q(**{holds: [{'id': loser.pk}]}) | Q(**{holds: [{'id': str(loser.pk)}]}))
        if isinstance(winner, holder):
            rows = rows.exclude(pk__in=[winner.pk, loser.pk])     # not a link to itself; the delete takes it off
        for pk in rows.values_list('pk', flat=True):
            links_sync._write(holder, pk, renamed)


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
