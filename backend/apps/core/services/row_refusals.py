"""What no file may bring into this installation, whoever sent it: one check for every importer.

    refuse_rows({'core.Contact': [row, …], …}, allowed, keeps_ids=False)

A row is {column: the value to be stored}: plain values, as the record will hold them. An importer that
takes the door's forms or pointers (``{"mode": …}``, ``_points_to``) settles them first. It writes
nothing, and raises one RowsRefused that names every row that is wrong and why (``wrong`` is the whole
list; the message shows the first twenty).
"""
from __future__ import annotations

import time
from collections import defaultdict
from typing import Collection, Optional

from apps.core.services.access import PORTAL_ROLES, STAFF_LEVEL

#: The roles a contact in a file may have: the portal's, and none. A staff role is authority over the
#: installation, which is given there (add_owner, an invitation).
FILE_ROLES = (*PORTAL_ROLES, 'user', '')
#: JSON columns read by key everywhere. The others hold an object or a list, by the record's age.
_OBJECTS = ('config', 'metadata', 'refs', 'prefs', 'comments', 'changes')
#: A column that numbers a group, no record: a row with a group's number joins it.
GROUPS = {'communications.Touch': 'linkage_id', 'core.Action': 'linkage', 'accounts.GlJournal': 'batch_id'}
SHOWN = 20


class RowsRefused(ValueError):
    def __init__(self, wrong: list[str]):
        self.wrong = list(wrong)
        more = f' (and {len(self.wrong) - SHOWN} more)' if len(self.wrong) > SHOWN else ''
        super().__init__('; '.join(self.wrong[:SHOWN]) + more)


def refuse_rows(data: dict[str, list[dict]], allowed: Collection[str], *, keeps_ids: bool) -> None:
    """Raise RowsRefused unless every row may come from a file.

    ``data``       the file's rows by model label ('core.Contact'), all of them: a row may name another
                   only when it is here too, by the id it has here.
    ``allowed``    the labels this importer takes.
    ``keeps_ids``  whether each row is stored under the id it has in the file. True: an id another record
                   has here is refused (infrastructure aside, which the importer matches to its own).
                   False: the file's ids mean nothing here, so every numeric id in a row is refused, and
                   the importer settles what a row names by uuid itself.

    Refused: a row or a value of the wrong type; a model not allowed; a key that is no column; is_superuser, is_staff, a staff role, a usable
    password or another secret column; a Connection but a draft carrier template; a Pending that is work
    to do; a number that joins a group of records here (GROUPS); a Report with hooks (bundle_authority); an id, wherever in the row it stands, of a record the
    file does not hold, or that is no id (bundle_references); a journal entry that is not one of the
    file's own documents', or would not post: one-sided, in a closed period, or on no active account.

    Call it in the transaction that writes: with journal rows it holds the periods open until that ends.
    """
    from django.apps import apps
    from apps.core.services import bundle_references
    from apps.core.services.bundle_authority import AuthorityRefused, refuse_authority
    from apps.core.services.demo_bundle import INFRASTRUCTURE_MODELS
    if not isinstance(data, dict):
        raise RowsRefused(['the rows come by model: {"core.Contact": [row, …], …}'])
    wrong = [f'{label}: this file may not carry this model' for label in data if label not in allowed]
    known = {}
    for label, rows in data.items():
        if label not in allowed:
            continue
        rows, why = _well_formed(apps.get_model(label), rows)
        known[label] = rows
        wrong += why
    for label, rows in known.items():
        Model = apps.get_model(label)
        columns = {f.attname for f in Model._meta.concrete_fields}
        for row in rows:
            unknown = sorted(set(row) - columns)
            if unknown:
                wrong.append(f"{_name(label, row)}: not a column: {', '.join(unknown)}")
            wrong += [f'{_name(label, row)}: {why}' for why in (*_ways_in(Model, row), *_not_history(label, row))]
        if label in GROUPS:
            wrong += _joins(Model, GROUPS[label], rows)
        if keeps_ids and label not in INFRASTRUCTURE_MODELS:
            wrong += _taken(Model, rows)
    try:
        refuse_authority(reports=known.get('core.Report') or ())
    except AuthorityRefused as e:
        wrong += e.wrong
    wrong += [f'{_name(label, row)}: {ref.path} {ref.value!r} {ref.fault}' if ref.fault else
              f'{_name(label, row)}: {ref.path} {ref.value} names '
              + (f'a {ref.label} that is not in the file' if ref.label else 'a record of no kind bundle_references knows')
              for label, row, ref in bundle_references.outside(known, held=keeps_ids)]
    wrong += _would_not_post(known)
    if wrong:
        raise RowsRefused(wrong)


def refuse_undeclared(data: dict[str, list[dict]]) -> None:
    """Raise RowsRefused unless every row's envelopes hold what their schemas declare, as a save's must.
    For an importer that writes past the save door, once refuse_rows has passed the rows."""
    from django.apps import apps
    from apps.core.services.save_envelope import validate_envelope
    wrong = [f"{_name(label, row)}: {v['field']}: {v['message']}" for label, rows in data.items() for row in rows
             for v in validate_envelope(apps.get_model(label)(**row), _schema_name(label, row))]
    if wrong:
        raise RowsRefused(wrong)


def _schema_name(label: str, row: dict) -> str:
    """The name the save door checks this row's envelopes under: an org's is its kind."""
    if label == 'orgs.OrgBase':
        kind = row.get('org_type') or ''
        return 'other_org' if kind in ('', 'other') else kind
    return label.rpartition('.')[2].lower()


def _name(label: str, row: dict) -> str:
    return f"{label} {row.get('id') or row.get('uuid') or row.get('ida') or '(unnamed)'}"


def _well_formed(Model, rows) -> tuple[list[dict], list[str]]:
    """(the rows that are records whose every value is of its column's type, what is wrong with the others)."""
    label = Model._meta.label
    if not isinstance(rows, list):
        return [], [f'{label}: its rows are not a list']
    fields = {f.attname: f for f in Model._meta.concrete_fields}
    good, wrong = [], []
    for n, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            wrong.append(f'{label}: its row {n} is not a record')
            continue
        why = [f'{column} {_short(row[column])} is not {what}' for column, field in fields.items()
               if row.get(column) is not None and (what := _mistyped(field, row[column]))]
        wrong += [f'{_name(label, row)}: {one}' for one in why]
        if not why:
            good.append(row)
    return good, wrong


def _short(value) -> str:
    return text if len(text := repr(value)) < 40 else text[:37] + '…'


def _mistyped(field, value) -> Optional[str]:
    """What the column holds, where the value is something else. A whole number is an integer and
    nothing else: the database would store true as 1, and "5" as 5."""
    from django.core.exceptions import ValidationError
    from django.db import models
    if isinstance(field, models.JSONField):
        if field.attname in _OBJECTS:
            return None if isinstance(value, dict) else 'an object'
        return None if isinstance(value, (dict, list)) else 'an object or a list'
    column = field.target_field if field.is_relation else field
    if isinstance(column, (models.IntegerField, models.AutoField)):
        return None if type(value) is int else 'an id' if field.is_relation or field.attname.endswith('_id') else 'a whole number'
    if isinstance(value, (dict, list)):
        return 'a plain value' if field.attname != 'password' else None      # a secret, and refused as one
    try:
        column.to_python(value)
    except (ValidationError, ValueError, TypeError, ArithmeticError):
        return f'a value of its column ({column.get_internal_type()})'
    return None


def _joins(Model, column: str, rows: list[dict]) -> list[str]:
    """The rows that would join a group of this installation's own records."""
    theirs = {row[column] for row in rows if row.get(column)}
    ours = set(Model.objects.filter(**{f'{column}__in': theirs}).exclude(uuid__in=[row['uuid'] for row in rows if row.get('uuid')])
               .values_list(column, flat=True)) if theirs else ()
    return [f'{_name(Model._meta.label, row)}: {column} {row[column]} is a group of records here, not of the file'
            for row in rows if row.get(column) in ours and row[column]]


def _taken(Model, rows: list[dict]) -> list[str]:
    """The rows whose id another record has here. The same record (its uuid) is not another."""
    here = dict(Model.objects.filter(pk__in=[r['id'] for r in rows if r.get('id')]).values_list('pk', 'uuid'))
    return [f"{_name(Model._meta.label, row)}: its id is used by another record here. Load into an empty database"
            for row in rows if row.get('id') in here and str(here[row['id']]) != str(row.get('uuid'))]


def _ways_in(Model, row: dict):
    from django.contrib.auth.hashers import is_password_usable
    from apps.core.services.secret_columns import withheld_columns
    label = Model._meta.label
    if label == 'core.Contact':
        for box in ('is_superuser', 'is_staff'):
            if row.get(box):
                yield f'{box} is given on this installation, never by a file'
        if (row.get('role') or '') not in FILE_ROLES:
            yield f"role {row['role']} is given on this installation, never by a file"
    for column in sorted(withheld_columns(Model) & set(row)):
        value = row[column]
        if value and not (column == 'password' and isinstance(value, str) and not is_password_usable(value)):
            yield f'{column} is a secret, which no file carries'
    if not 0 <= (row.get('security_level') or 0) <= STAFF_LEVEL:
        yield f"security_level {row['security_level']} is no level (0 to {STAFF_LEVEL}): nobody could read it"
    if label == 'sync.Connection' and not is_carrier_template(row):
        yield 'only a draft carrier template with no role comes from a file'


def _not_history(label: str, row: dict):
    if label != 'core.Pending':
        return
    try:
        kept = is_history(row.get('purpose'), row.get('dt_processed'), row.get('changes'))
    except ValueError:
        kept = False
    if not kept:
        yield f"{row.get('purpose') or 'no purpose'} is work to do, not history"


def is_history(purpose, dt_processed, changes) -> bool:
    """Whether a Pending is history a file may carry. False: another kind of work, none of a
    file's. ValueError: stock or cash still waiting to be applied, which would be applied again,
    or never, where it is loaded. A cash-change is not carried: it says what a person did to a payment here."""
    from apps.core.models.pending import CASH_PURPOSES, DEFICIT_PURPOSE, INVENTORY_PURPOSES
    if purpose == DEFICIT_PURPOSE:
        return True             # open: the shelf is short by it. Filled: its receipt's journal reads it
    if purpose not in (*INVENTORY_PURPOSES, *CASH_PURPOSES):
        return False
    if dt_processed:
        if purpose in CASH_PURPOSES and (changes or {}).get('state') not in ('applied', 'void', 'canceled'):
            raise ValueError(f'{purpose} is marked processed and was never applied')
        return True
    if isinstance(changes, dict) and changes.get('state') in ('void', 'canceled'):
        return False
    raise ValueError(f'{purpose} is not applied yet')


def is_carrier_template(row: dict) -> bool:
    """The one kind of Connection a file may carry: a carrier's, still a draft, with no role, no scope
    and no owner. Anything more is a way in, or stops the installation's own connection."""
    return bool(str(row.get('ida') or '').startswith('conn-carrier-') and row.get('status') == 'draft'
                and not (row.get('role') or row.get('scope') or row.get('owned_by')))


def _would_not_post(data: dict[str, list[dict]]) -> list[str]:
    """What GlJournal.save and the posting services hold an entry to, and that it is an entry of a document
    of this file: an account active here (or in the file and not here), an open period, a date not after now
    nor before its document's, and debits equal to credits for each document and date.

    The entry is taken as the file has it, not made again from the document: it is history (which account
    a line posted to, what was reversed and when), and posting again would use today's accounts."""
    rows = data.get('accounts.GlJournal')
    if not rows:
        return []
    from django.apps import apps
    from apps.accounts.models import GlAccount
    from apps.accounts.models.gl_journal import DOCUMENTS
    from apps.accounts.services.period_close import closed_through, hold_periods
    hold_periods()
    closed, now = closed_through(), int(time.time() * 1000)
    active = {**{a.get('ida'): a.get('is_active', True) for a in data.get('accounts.GlAccount') or []},
              **dict(GlAccount.objects.values_list('ida', 'is_active'))}
    dated = {(key, row.get('id')): row.get('dt_created') or 0 for key, name in DOCUMENTS.items()
             for row in data.get(apps.get_model('transactions', name)._meta.label) or []}
    wrong, net = [], defaultdict(float)
    for row in rows:
        name = _name('accounts.GlJournal', row)
        document = ((row.get('source_model') or '').removesuffix('_reversal').removesuffix('_commission'), row.get('source_id'))
        date = row.get('dt_document') or 0
        if not active.get(row.get('account')):
            wrong.append(f"{name}: {row.get('account') or 'no account'} is not an active account here")
        if document not in dated:
            wrong.append(f"{name}: it is the entry of no document in the file ({' or '.join(DOCUMENTS)})")
        elif date < dated[document]:
            wrong.append(f'{name}: it is dated before its document')
        if not date > closed:
            wrong.append(f'{name}: it is dated in a closed period' if closed else f'{name}: it has no document date')
        if date > now:
            wrong.append(f'{name}: it is dated after today')
        if not row.get('dt_journaled') or row['dt_journaled'] > now:
            wrong.append(f'{name}: it does not say when it was posted (dt_journaled)')
        net[row.get('source_model'), row.get('source_id'), date] += float(row.get('debit') or 0) - float(row.get('credit') or 0)
    return wrong + [f'the journal of {model} {pk}: debits and credits differ by {out:.2f} on one date'
                    for (model, pk, _), out in net.items() if not abs(out) < 0.005]
