"""Importing exported records — one loader, matching on identity.

Export writes JSON (`report_registry.export_report`, `bundle_catalogue.pack_*`).
This reads it back. Every importer in WebClerk was doing the same loop with its
own rules; this is that loop, once.

## What a record is matched on

**`uuid`, when the uuid is authored once and distributed.** A bundle from WC_HQ,
a tally report seeded from a uuid5 of its key, a settings baseline — all of these
carry a uuid that every installation derives or receives identically, so the uuid
*is* the identity and matching on it is correct.

**A natural key, when two systems created the thing independently.** Scar (2026-09-17):

> Never move keyed assets between systems on the row key. A primary key, an ida,
> or a per-record uuid is local to the system that issued it and silently diverges
> across instances of the same data. Find the field that identifies what the thing
> IS — a manufacturer part number, a source-system id, a GTIN — and map through that.

Both are supported, and the caller must say which applies. `match_on` is not
optional and has no default, because guessing it wrong is exactly the failure the
scar records: the import appears to work and quietly creates duplicates.

## What it does to a record it finds

**Baseline merge.** Scalars fill only if the target is empty: None or ''. A 0 and a False are
values. JSON fields deep-merge: keys the owner does not have are added; keys they have are left
alone. `prefs` is never touched in any mode — it is the user's space.

**Never on a record that exists** (but for the operator's own restore at the shell): `is_active` and
`security_level`, or a load switches on what was switched off and shows what was hidden; and what is
authority in a Setting (bundle_authority), or a load gives back the role access a company took away.
A database with no contact in it is nobody's yet (the test core 0111 makes): the seeds have written a bare
definition there, and the shipped file completes it, access included.

**Foundational protection.** A record whose `metadata.foundational` is true is skipped
unless the caller is the authority for it (`authoritative=True`, which is what the
init bundle passes).

**Replace mode** overwrites config/metadata/refs entirely. It exists for restoring
corrupted records from a known-good copy, and still never touches `prefs`.

## Foreign keys

Records exported from another database carry that database's primary keys, which mean
nothing here. `uuid_pk_map` translates: as each model is imported it records
`uuid → new pk`, and a later record pointing at an old pk is repointed. Salvaged from
`load_demo_data`, which solved this and kept the solution to itself.
"""
from __future__ import annotations

import logging
from typing import Any, Iterable, Sequence

from django.db import transaction

from apps.core.services.caused_by import an_import

logger = logging.getLogger(__name__)

# Never overwritten, in any mode. The user's space.
SOVEREIGN_FIELDS = ('prefs',)

# Deep-merged rather than replaced, unless replace=True.
MERGE_FIELDS = ('config', 'metadata', 'refs', 'paths')

# Decided here, by a person: written on a record being created, never on one that exists.
DECIDED_HERE = ('is_active', 'security_level')


class ImportRefused(Exception):
    """The import cannot proceed as asked — say why rather than guess."""


def _option_key(option):
    return option.get('value') if isinstance(option, dict) else option


def union_options(current: list, incoming: list) -> list:
    """A select list from two seeds: the owner's entries, in their order and with their labels,
    then each incoming value the owner's list does not have. Nothing removed or relabelled."""
    have = {_option_key(o) for o in current}
    return list(current) + [o for o in incoming if _option_key(o) not in have]


def deep_merge_baseline(current: dict, incoming: dict, _lists: bool = False) -> dict:
    """Add the keys the owner does not have. Never replace one they do. Under `selectlists`, a
    list both carry is a union (2026-11-29: a fresh install kept the 5 seeded document purposes
    and never received the bundle's 21, support_qa among them)."""
    merged = dict(current)
    for key, value in incoming.items():
        if key not in merged:
            merged[key] = value
        elif _lists and isinstance(merged[key], list) and isinstance(value, list):
            merged[key] = union_options(merged[key], value)
        elif isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = deep_merge_baseline(merged[key], value, _lists=(key == 'selectlists'))
    return merged


def is_foundational(record) -> bool:
    meta = getattr(record, 'metadata', None)
    return bool(isinstance(meta, dict) and meta.get('foundational'))


def _model(label: str):
    from django.apps import apps as dj_apps

    try:
        return dj_apps.get_model(label)
    except (LookupError, ValueError) as exc:
        raise ImportRefused(f'Unknown model "{label}": {exc}') from exc


def _concrete_fields(Model) -> set[str]:
    return {f.name for f in Model._meta.concrete_fields}


def _one_definition_per_model(rec: dict) -> dict | None:
    """A wc:model definition is the one for its model (uniq_active_wc_model_parent_model),
    whatever uuid the database that made it gave it."""
    if rec.get('purpose') == 'wc:model' and rec.get('parent_model'):
        return {'purpose': 'wc:model', 'parent_model': rec['parent_model'], 'is_active': True}
    return None


def _one_setting_per_name(rec: dict) -> dict | None:
    """A Setting is known by its purpose and ida, whichever installer made it: a seed and the init
    bundle each brought an escalation-chain and a wchq-connection, under uuids of their own."""
    if one := _one_definition_per_model(rec):
        return one
    if str(rec.get('ida') or '').isdigit():
        return None         # a Setting saved with no ida gets its row number: local, and no name (the scar above)
    return {'purpose': rec['purpose'], 'ida': rec['ida']} if rec.get('purpose') and rec.get('ida') else None


# Records a unique constraint identifies beyond the caller's match_on: matched on it too,
# or importing them into a database that has its own copy refuses every one.
CONSTRAINED = {'core.Setting': _one_setting_per_name}


def _match_existing(Model, rec: dict, match_on: Sequence[str]):
    """The record this one is, or None. Refuses a record that cannot be matched."""
    lookup = {}
    for field in match_on:
        value = rec.get(field)
        if value in (None, ''):
            raise ImportRefused(
                f'record cannot be matched: "{field}" is empty '
                f'(matching on {", ".join(match_on)})')
        lookup[field] = value
    found = Model.objects.filter(**lookup).first()
    constrained = CONSTRAINED.get(Model._meta.label)
    if found is None and constrained and (identity := constrained(rec)):
        found = Model.objects.filter(**identity).order_by('-is_active', 'pk').first()
    return found


def import_records(
    model_label: str,
    records: Iterable[dict],
    *,
    match_on: Sequence[str],
    authoritative: bool = False,
    replace: bool = False,
    dry_run: bool = False,
    operators_own: bool = False,
    uuid_pk_map: dict[str, dict[str, int]] | None = None,
    fk_fields: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Import records into one model, matching on `match_on`.

    match_on     the field(s) that identify the thing — ('uuid',) for a distributed
                 bundle, a natural key for data two systems made independently.
                 Required: see the scar in this module's docstring.
    authoritative the caller owns foundational records (the init bundle does).
    replace      overwrite config/metadata/refs instead of baseline-merging.
                 `prefs` is still never touched.
    uuid_pk_map  {model_label: {uuid: new_pk}} built as models are imported, so a
                 record pointing at another database's pk can be repointed.
    fk_fields    {field_name: model_label} — which fields to translate through the map.
    operators_own the file is the operator's own, loaded at the shell (a restore from this
                 installation's backup): the one case not held to bundle_authority.

    Returns {created, updated, replaced, protected, skipped, errors}.
    """
    if not match_on:
        raise ImportRefused(
            'match_on is required. Matching on uuid is right for a distributed '
            'bundle and wrong for records two systems created independently — '
            'the caller has to say which this is.')

    Model = _model(model_label)
    fields = _concrete_fields(Model)
    uuid_pk_map = uuid_pk_map if uuid_pk_map is not None else {}
    fk_fields = fk_fields or {}
    records = list(records)

    from apps.core.models import Contact
    decided_here = not operators_own and Contact._base_manager.exists()
    # One transaction for the part: the shared check is asked in the transaction that writes.
    with transaction.atomic():
        refused = _what_no_file_brings(Model, records, fk_fields, operators_own)
        if refused:
            return {'created': 0, 'updated': 0, 'replaced': 0, 'protected': 0, 'skipped': 0,
                    'errors': [*refused, f'Nothing of {model_label} in this file was loaded: correct what is '
                                         f'listed and load it again.']}
        return _import(Model, model_label, records, fields, match_on=match_on, authoritative=authoritative,
                       replace=replace, dry_run=dry_run, uuid_pk_map=uuid_pk_map, fk_fields=fk_fields, decided_here=decided_here)


def _what_no_file_brings(Model, records: list, fk_fields: dict[str, str], operators_own: bool = False) -> list[str]:
    """What the one check every importer makes refuses in these records (row_refusals.refuse_rows,
    shared with the row importer and the demo loader); [] when they may come from a file.

    Each record is judged as what _apply would write: its fields by column, without the sender's id
    (this database issues its own) and without a pointer this importer repoints by uuid itself
    (fk_fields). A record that is not an object is left to the loop, which says so."""
    from apps.core.services import row_refusals
    wrong: list[str] = []
    if Model._meta.label == 'core.Setting':
        if operators_own:
            return []               # this installation's own settings name its own records
        # Role access, hook points and security; refuse_rows asks the same of a Report's hooks.
        from apps.core.services.bundle_authority import AuthorityRefused, refuse_authority
        try:
            refuse_authority(settings=records)
        except AuthorityRefused as refused:
            wrong += refused.wrong
    columns = {f.name: f.attname for f in Model._meta.concrete_fields}
    rows = [{columns[key]: value for key, value in rec.items()
             if key in columns and key != 'id' and not (key in fk_fields and rec.get(f'{key}_uuid'))}
            for rec in records if isinstance(rec, dict)]
    try:
        row_refusals.refuse_rows({Model._meta.label: rows}, [Model._meta.label], keeps_ids=False)
    except row_refusals.RowsRefused as refused:
        wrong += refused.wrong
    return wrong


def _import(Model, model_label: str, records: list, fields: set[str], *, match_on, authoritative, replace,
            dry_run, uuid_pk_map, fk_fields, decided_here) -> dict[str, Any]:
    created = updated = replaced_n = protected = skipped = 0
    errors: list[str] = []
    local_map: dict[str, int] = {}

    for rec in records:
        if not isinstance(rec, dict):
            errors.append(f'not an object: {rec!r:.60}')
            continue
        label = rec.get('ida') or rec.get('name') or rec.get('uuid') or '?'
        try:
            existing = _match_existing(Model, rec, match_on)
        except ImportRefused as exc:
            errors.append(f'{label}: {exc}')
            continue

        try:
            incoming = _translate_fks(rec, fk_fields, uuid_pk_map)

            if existing is not None:
                if is_foundational(existing) and not authoritative:
                    protected += 1
                    continue
                if dry_run:
                    updated += 1
                    continue
                if decided_here:
                    incoming = _less_what_is_decided_here(existing, incoming)
                changed = _apply(existing, incoming, fields, replace=replace)
                _authorize(existing)
                with transaction.atomic(), an_import():      # one refused leaves the rest standing
                    existing.save()
                if replace:
                    replaced_n += 1
                else:
                    updated += 1
                if not changed:
                    pass  # a no-op update still counts — the record was seen
            else:
                if dry_run:
                    created += 1
                    continue
                obj = Model()
                _apply(obj, incoming, fields, replace=True, creating=True)
                _authorize(obj)
                with transaction.atomic(), an_import():
                    obj.save()
                created += 1

            target = existing if existing is not None else obj
            rec_uuid = rec.get('uuid')
            if rec_uuid:
                local_map[str(rec_uuid)] = target.pk

        except Exception as exc:
            errors.append(f'{label}: {exc}')     # the caller reports them, once (bundle_import)
            logger.debug('record_import: %s on %s', model_label, label, exc_info=True)

    if local_map:
        uuid_pk_map.setdefault(model_label, {}).update(local_map)

    if protected:
        logger.info('record_import: %d foundational %s records protected',
                    protected, model_label)
    logger.info(
        'record_import %s: created=%d updated=%d replaced=%d protected=%d errors=%d',
        model_label, created, updated, replaced_n, protected, len(errors))

    return {'created': created, 'updated': updated, 'replaced': replaced_n,
            'protected': protected, 'skipped': skipped, 'errors': errors}


def _translate_fks(rec: dict, fk_fields: dict[str, str],
                   uuid_pk_map: dict[str, dict[str, int]]) -> dict:
    """Repoint foreign keys that carry another database's primary keys."""
    if not fk_fields:
        return rec
    out = dict(rec)
    for field, target_label in fk_fields.items():
        by_uuid = rec.get(f'{field}_uuid')
        if not by_uuid:
            continue
        new_pk = (uuid_pk_map.get(target_label) or {}).get(str(by_uuid))
        if new_pk is not None:
            out[field] = new_pk
        else:
            out.pop(field, None)   # better absent than pointing at a stranger
    return out


def _less_what_is_decided_here(existing, rec: dict) -> dict:
    """The incoming record as it may be written on one that exists: without DECIDED_HERE, and with the
    authority of a Setting (role access, hook points, the security policy) as it stands here. A
    definition that has never had an access list takes the shipped one."""
    rec = {key: value for key, value in rec.items() if key not in DECIDED_HERE}
    if existing._meta.label != 'core.Setting' or not isinstance(rec.get('config'), dict):
        return rec
    from apps.core.services.bundle_authority import AUTHORITY_PURPOSES
    held = existing.config if isinstance(existing.config, dict) else {}
    if existing.purpose in AUTHORITY_PURPOSES:
        return {key: value for key, value in rec.items() if key != 'config'} if held else rec
    return {**rec, 'config': {**rec['config'], 'access': held['access']}} if 'access' in held else rec


def _apply(obj, rec: dict, fields: set[str], *, replace: bool,
           creating: bool = False) -> bool:
    """Write the record onto the object. Returns whether anything changed."""
    changed = False
    for key, value in rec.items():
        if key not in fields or key in SOVEREIGN_FIELDS:
            continue
        if key == 'id':
            continue          # this database issues its own primary keys
        if key == 'uuid' and not creating:
            continue          # the match key is not a field to rewrite

        if key in MERGE_FIELDS and not replace:
            current = getattr(obj, key, None) or {}
            if isinstance(current, dict) and isinstance(value, dict):
                merged = deep_merge_baseline(current, value)
                if merged != current:
                    setattr(obj, key, merged)
                    changed = True
                continue
            if current:
                continue
        elif not replace and not creating:
            # Scalars fill only when the target is empty.
            if getattr(obj, key, None) not in (None, ''):
                continue

        if getattr(obj, key, None) != value:
            setattr(obj, key, value)
            changed = True

    # prefs lands only on a record being created — never on one that exists.
    if creating:
        for key in SOVEREIGN_FIELDS:
            if key in rec and key in fields:
                setattr(obj, key, rec[key])
    return changed


def _authorize(obj) -> None:
    """Settings guard their own writes; an approved import says so."""
    obj._setting_create_authorized = True
