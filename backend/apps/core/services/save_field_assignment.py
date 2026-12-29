"""Field assignment service for the universal save pipeline.

Extracted from save_view.py — handles field coercion, JSON deep merge,
FK normalization and mode dispatch (update/delete). A field the model does not
have is never stored: the one field authority ignores anything not enumerated (Bill,
2026-09-20), so the old capture into prefs.userdefined was deleted (Bill, 2026-09-24:
"Delete junk").

Part of the save_* service cluster:
  save_field_assignment.py  — this file
  save_line_processing.py   — line CRUD for header models
"""
from __future__ import annotations

import json
from typing import Any

from django.core.exceptions import ObjectDoesNotExist
from django.db import models

from common.json_path import delete_nested_value
from apps.core.services.json_ops import PathRefused, deep_merge, parse_path
from common.models import json_depth_cap, save_field_cap

# The userdefined bounds live with the envelope that defines the bag.
from common.schemas.envelopes import USERDEFINED_KEY_MAX_LEN, USERDEFINED_VALUE_MAX_LEN  # noqa: E402
MAX_DOT_PATH_DEPTH = 8             # max segments in a dot-path field name

# Models whose fields may contain binary/document content
BINARY_ALLOWED_MODELS = frozenset({'document'})
BINARY_ALLOWED_FIELDS = frozenset({'path'})

SKIP_FIELDS = frozenset({
    'model_name', 'id', 'version',       # model_name: the internal save_record convention;
                                         # a client sending it is refused at the REST view
    'bulk', 'lines', 'uuid', 'options',
})

# A key that is not a field is refused with coaching, never dropped (Bill, 2026-09-25): a
# silent drop returned success for every UI save sent in a `record` wrapper and blanked every
# card sent with a retired alias. These two get their own coaching.
WRAPPER_COACHING = {
    w: "send the fields flat in the body — the model and the id are the path "
       "(PUT /wcapi/<model>/<id>/)" for w in ('record', 'data')
}

INT_FIELD_TYPES = (
    models.AutoField,
    models.IntegerField,
    models.BigIntegerField,
    models.SmallIntegerField,
    models.PositiveIntegerField,
    models.PositiveSmallIntegerField,
)

NUMERIC_FIELD_NAMES = frozenset({
    'DecimalField', 'FloatField', 'IntegerField', 'BigIntegerField',
    'PositiveIntegerField', 'SmallIntegerField',
})


def check_field_size(value, max_size: int, field_name: str):
    """Raise ValueError if serialized field exceeds max_size bytes."""
    size = len(json.dumps(value).encode('utf-8'))
    if size > max_size:
        raise ValueError(f"{field_name} is {size:,} bytes; one save may send {max_size:,}. "
                         f"Send only the part that changed.")


def _normalize_envelope(field_data) -> dict:
    """A field's payload as an operation, {mode, value}. An object that holds a key named mode or task
    beside keys of its own is a value; one that holds nothing else is the operation, and a mode it does
    not have is refused (assign_fields), never dropped."""
    if isinstance(field_data, dict) and ('mode' in field_data or 'task' in field_data) \
            and set(field_data) <= {'mode', 'task', 'value'}:
        return field_data
    return {'mode': 'update', 'value': field_data}


def _sanitize_empty_numeric(value, model_cls, field_name):
    """Convert empty string to None for numeric model fields."""
    if value != '' and value != "":
        return value
    try:
        model_field = model_cls._meta.get_field(field_name)
        if type(model_field).__name__ in NUMERIC_FIELD_NAMES:
            return None
    except Exception:
        pass
    return value


def _delete_field(obj, field: str):
    """Handle delete mode for a field — a model attribute or a dotted leaf."""
    if '.' in field:
        delete_nested_value(obj, field)
        return

    if hasattr(obj, field):
        # A non-null column clears to its empty default ('' for text), never None —
        # None on contacts.company raised IntegrityError (allie-92, 2026-10-22).
        try:
            model_field = obj._meta.get_field(field)
        except Exception:
            model_field = None
        if model_field is not None and not model_field.null and not model_field.is_relation:
            setattr(obj, field, model_field.get_default())
        else:
            setattr(obj, field, None)
        return



def _to_name_none(link) -> str:
    """How a link is emptied. A contact's customer, vendor, manufacturer or rep is not, by a save (Q111)."""
    from apps.orgs.services.contact_linking import CONTACT_ROLES
    if link.model._meta.model_name == 'contact' and link.name in CONTACT_ROLES:
        return f'. To take the contact off its {link.name}, use "Delink from {link.name}" on the contact'
    return ', or an empty text to name none'


def record_id(value, link, held=None) -> int:
    """The id a link sent by a caller names: one reading, for a record's fields and a document's lines. Raises ValueError,
    in words for the person, for what is no id and for the id of no record (the database refused it at the commit, as a
    500). ``held`` is the id the link already has, which is not looked up again."""
    number = str(int(value)) if isinstance(value, float) and value.is_integer() else str(value).strip()
    if isinstance(value, (dict, list, bool)) or not (number.isascii() and number.isdigit()) or len(number) > 18 or int(number) < 1:
        raise ValueError(f'{str(value)[:40]!r} is not the id of a record. Send the id of one'
                         + (_to_name_none(link) if link.null else ''))
    pk = int(number)
    if pk != held and link.db_constraint and not link.related_model._base_manager.filter(pk=pk).exists():
        raise ValueError(f'there is no {link.related_model._meta.verbose_name} {pk}. Send the id of one that exists')
    return pk


def _set_fk_field(obj, field: str, model_field, value) -> bool:
    """Handle FK field assignment. Returns True if handled. An emptied link names no record; one the model
    requires is refused, and so is text that is no id: never a made-up id."""
    if not isinstance(model_field, (models.ForeignKey, models.OneToOneField)):
        return False

    id_attr = field if field.endswith('_id') else f'{field}_id'
    # A reference comes back as it was served — {id, ida, name} — and saves by its id.
    if isinstance(value, dict) and 'id' in value:
        value = value['id']
    if value is None:
        setattr(obj, id_attr, None)
        return True
    if isinstance(value, str) and not value.strip():
        if not model_field.null:
            raise ValueError('is empty, and this record must name one. Send the id of a record')
        setattr(obj, id_attr, None)
        return True
    if isinstance(value, str) and not isinstance(model_field.target_field, INT_FIELD_TYPES):      # an action's parent, by its uuid
        return False
    setattr(obj, id_attr, record_id(value, model_field, getattr(obj, id_attr, None)))
    return True


def _coerce_number_field(value, model_cls, field):
    """A decimal or float sent as text ("100.00", as JSON clients often send money) becomes
    the number the field holds; text that is not a number is a field error, not a crash in
    the model's save."""
    if not isinstance(value, str):
        return value
    try:
        model_field = model_cls._meta.get_field(field)
    except Exception:  # noqa: BLE001 — not a column; left as it came
        return value
    if not isinstance(model_field, (models.DecimalField, models.FloatField)):
        return value
    from django.core.exceptions import ValidationError
    try:
        return model_field.to_python(value.strip() or None)
    except ValidationError as e:
        raise ValueError(f'{value!r} is not a number') from e


def _holds_epoch(model_cls, field: str) -> bool:
    """An integer dt_ column (epoch ms). A DateTimeField (cash.dt_cash) parses its own text."""
    try:
        return isinstance(model_cls._meta.get_field(field), INT_FIELD_TYPES)
    except Exception:  # noqa: BLE001 - not a column
        return False


def _epoch_ms(text: str):
    """A dt_ value sent as text: digits are epoch ms; a timestamp naming its zone
    ('2026-09-24T12:00:00Z') is converted; a bare date or a time without a zone is refused —
    only the browser knows the local day (a date typed in a form is sent as 23:59 local)."""
    if text.lstrip('-').isdigit():
        return int(text)
    from datetime import datetime
    try:
        moment = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        moment = None
    if moment is None or moment.tzinfo is None:
        raise ValueError(f'{text!r} is not a time. A dt_ field holds UTC epoch milliseconds (or a '
                         f'timestamp with its zone); a date typed in a form is sent as 23:59 local.')
    return int(moment.timestamp() * 1000)


def _coerce_int_field(value, model_field):
    """A whole number for an integer column, typed as text or not. What is no whole number is a field
    error, never a guess: '-5' was stored as 5, '1,200' as 1 and 'abc' as 0 (L9-025)."""
    if not isinstance(model_field, INT_FIELD_TYPES) or value is None or isinstance(value, int):
        return value
    from decimal import Decimal, InvalidOperation
    try:
        number = Decimal(value.strip() if isinstance(value, str) else str(value))
        if number.is_finite() and number == number.to_integral_value():
            return int(number)
    except InvalidOperation:
        pass
    raise ValueError(f'{str(value)[:40]!r} is not a whole number')


def column_value(value, model_cls, field: str):
    """A value as its column holds it: the one reading, for a record's fields and a document's lines.
    Raises ValueError, in words for the person, for one the column cannot hold."""
    # A dt_ field holds UTC epoch ms. A string was coerced to its first
    # digits: '2026-12-06' stored 2026 — January 1970 — with a 200.
    if isinstance(value, (dict, list)) and isinstance(model_cls._meta.get_field(field), (models.CharField, models.TextField)):
        raise ValueError(f'holds text, not {str(value)[:40]!r}')
    if field.startswith('dt_') and isinstance(value, str) and value.strip() and _holds_epoch(model_cls, field):
        return _epoch_ms(value.strip())
    return _coerce_number_field(_coerce_int_field(value, model_cls._meta.get_field(field)), model_cls, field)


def _holds_something(obj, field: str, model_cls) -> bool:
    """A null was sent for a field of the record that is not empty."""
    from django.core.exceptions import FieldDoesNotExist
    try:
        column = model_cls._meta.get_field(field.split('.', 1)[0])
    except FieldDoesNotExist:
        return False
    if '.' not in field:
        return bool(getattr(obj, getattr(column, 'attname', field), None))
    from common.json_path import get_nested_value
    return bool(get_nested_value(obj, field))


def _check_binary_content(value, field: str, model_name: str) -> str | None:
    """Return error message if value contains binary/base64 content
    in a field that doesn't allow it. Documents go through Document.path ONLY."""
    if model_name in BINARY_ALLOWED_MODELS and field in BINARY_ALLOWED_FIELDS:
        return None
    if isinstance(value, str):
        from common.schemas.envelopes import looks_like_binary
        if looks_like_binary(value):
            return (
                f"binary/base64 content not allowed in {field} — "
                f"use Document.path for file storage"
            )
    return None


def assign_fields(
    obj,
    data: dict,
    model_cls: type,
    json_field_names: set,
    m2m_field_names: set,
    model_name: str = '',
) -> dict:
    """Assign fields from data dict to model instance.

    Returns dict with:
        raw_password: str | None
        field_size_errors: list[str]
        field_value_errors: list[str]
        unknown_fields: list[str]
        not_cleared: list[str]     fields sent as null, which clears nothing, that hold a value
    """
    field_size_errors: list[str] = []
    field_value_errors: list[str] = []
    unknown_fields: list[str] = []
    not_cleared: list[str] = []
    raw_password = None
    _model_name_lower = (model_name or '').lower()

    for field, field_data in data.items():
        # Password handling
        if field == 'password':
            if isinstance(field_data, dict) and 'value' in field_data:
                raw_password = field_data['value']
            else:
                raw_password = field_data
            continue

        # An underscore key is a signal to the hooks, never a field (the underscore rule).
        if field in SKIP_FIELDS or field in m2m_field_names or field.startswith('_'):
            continue

        # One reading of the key, the same the door judged it by (json_ops.parse_path): a field
        # name, or a dotted path into a JSON field. Anything else is refused, never guessed at.
        try:
            is_path = len(parse_path(field)) > 1
        except PathRefused as e:
            unknown_fields.append(f"{field[:60]}: {e}")
            continue

        # Normalize to operation envelope
        field_data = _normalize_envelope(field_data)

        mode = field_data.get('mode') or field_data.get('task') or 'update'
        if mode not in ('update', 'delete'):
            field_value_errors.append(f"{field[:60]}: {str(mode)[:20]!r} is not a mode. Send update with a value, "
                                      f"or delete to clear it")
            continue
        value = field_data.get('value')

        # Sanitize empty strings for numeric fields
        value = _sanitize_empty_numeric(value, model_cls, field)
        field_data['value'] = value

        if mode == 'delete':
            if is_path and field.split('.', 1)[0] not in json_field_names:
                unknown_fields.append(f"{field[:60]}: a dotted path reaches inside a JSON field only")
                continue
            _delete_field(obj, field)
            continue

        if value is None:
            if _holds_something(obj, field, model_cls):
                not_cleared.append(field[:60])
            continue

        # Reject binary/base64 content outside Document.path
        binary_err = _check_binary_content(value, field, _model_name_lower)
        if binary_err:
            field_size_errors.append(binary_err)
            continue

        # Check size — what one save sends; send the change, not the whole record
        cap = save_field_cap(model_cls, field)
        if cap is not None:
            try:
                check_field_size(value, cap, field)
            except ValueError as e:
                field_size_errors.append(str(e))
                continue

        try:
            if is_path:
                # Guard: reject paths deeper than MAX_DOT_PATH_DEPTH
                _parts = field.split('.')
                if len(_parts) > MAX_DOT_PATH_DEPTH:
                    field_size_errors.append(
                        f"dot-path '{field[:40]}...' exceeds "
                        f"{MAX_DOT_PATH_DEPTH} segments"
                    )
                    continue

                # Guard: reject nested writes into userdefined via dot-path
                # e.g. "prefs.userdefined.foo.bar" or "metadata.userdefined.x.y"
                try:
                    _ud_idx = _parts.index('userdefined')
                    # Allow "prefs.userdefined.key" (depth 1) but reject
                    # "prefs.userdefined.key.nested" (depth 2+)
                    if len(_parts) > _ud_idx + 2:
                        field_size_errors.append(
                            f"userdefined nesting forbidden: '{field}' — "
                            f"only flat key:value pairs allowed"
                        )
                        continue
                    # Also enforce scalar-only and limits on the value
                    if len(_parts) == _ud_idx + 2:
                        _ud_key = _parts[_ud_idx + 1]
                        if len(_ud_key) > USERDEFINED_KEY_MAX_LEN:
                            field_size_errors.append(
                                f"userdefined key '{_ud_key[:20]}...' exceeds "
                                f"{USERDEFINED_KEY_MAX_LEN} chars"
                            )
                            continue
                        if isinstance(value, (dict, list)):
                            field_size_errors.append(
                                f"userdefined['{_ud_key}'] must be a flat scalar, "
                                f"got {type(value).__name__}"
                            )
                            continue
                        if isinstance(value, str) and len(value) > USERDEFINED_VALUE_MAX_LEN:
                            field_size_errors.append(
                                f"userdefined['{_ud_key}'] string exceeds "
                                f"{USERDEFINED_VALUE_MAX_LEN} chars"
                            )
                            continue
                except ValueError:
                    pass  # 'userdefined' not in path — normal dot-path, proceed

                from apps.core.services.json_ops import apply_json_op
                apply_json_op(obj, field, value)
            else:
                # Check if it's a real model field
                try:
                    model_cls._meta.get_field(field)
                    _is_model_field = True
                except Exception:
                    _is_model_field = False

                if _is_model_field:
                    try:
                        current = getattr(obj, field)
                    except ObjectDoesNotExist:
                        # A required link a new record does not hold yet: it has no current
                        # value, and naming it here is what gives it one.
                        current = None
                    is_json_field = field in json_field_names or isinstance(current, dict)

                    if isinstance(value, dict) and is_json_field:
                        if isinstance(current, str):
                            try:
                                current = json.loads(current)
                            except json.JSONDecodeError:
                                current = {}
                        if not isinstance(current, dict):
                            current = {}
                        setattr(obj, field, deep_merge(current, value,
                                                       max_depth=json_depth_cap(model_cls, field)))
                    elif is_json_field and not isinstance(value, (dict, list)):
                        raise ValueError(f'holds an object or a list, not {str(value)[:40]!r}')
                    else:
                        if _set_fk_field(obj, field, model_cls._meta.get_field(field), value):
                            continue
                        value = column_value(value, model_cls, field)
                        # If a property shadows the DB column, write to __dict__
                        # directly so obj.save() persists the value.
                        if isinstance(getattr(type(obj), field, None), property):
                            obj.__dict__[field] = value
                        else:
                            setattr(obj, field, value)
                else:
                    unknown_fields.append(_coach_unknown(field, model_cls, json_field_names))
                    continue

        except (ValueError, TypeError) as e:
            field_value_errors.append(f"{field}: {e}")
            continue

    return {
        'raw_password': raw_password,
        'field_size_errors': field_size_errors,
        'field_value_errors': field_value_errors,
        'unknown_fields': unknown_fields,
        'not_cleared': not_cleared,
    }


def _coach_unknown(field: str, model_cls, json_field_names: set) -> str:
    """'action_en: not a field of action — did you mean action.en?' The nearest real name:
    a retired i18n alias (<field>_<lang>) maps to <field>.<lang>; otherwise the closest field."""
    import difflib
    if field in WRAPPER_COACHING:                    # only reached when not a real field
        return f"{field}: {WRAPPER_COACHING[field]}"
    names = [f.name for f in model_cls._meta.concrete_fields]
    label = getattr(model_cls._meta, 'model_name', 'this model')
    base, _, lang = field.rpartition('_')
    if base in json_field_names and len(lang) == 2:
        hint = f"{base}.{lang}"
    else:
        close = difflib.get_close_matches(field, names, n=1, cutoff=0.6)
        hint = close[0] if close else None
    return f"{field}: not a field of {label}" + (f" — did you mean {hint}?" if hint else "")
