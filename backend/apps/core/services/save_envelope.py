"""Envelope validation service for the universal save pipeline.

Validates JSON envelope fields (metadata, config, refs, prefs) against
their Pydantic schemas before write. Front-end validation handles good
behavior; this handles bad actors.

Schema classes come from code: common.schemas.defaults.schema_classes.

Part of the save_* service cluster:
  save_field_assignment.py  — field coercion, JSON merge
  save_line_processing.py   — line CRUD for header models
  save_envelope.py          — this file
"""
from __future__ import annotations

import logging
import re
from types import SimpleNamespace
from typing import Any

from pydantic import ValidationError as PydanticValidationError

logger = logging.getLogger(__name__)

def _load_schema_classes(model_name: str) -> dict[str, type]:
    """Pydantic classes for a model's envelopes — from code (common.schemas.defaults).

    Raises if a mapped schema is missing: a save must never pass because its
    validator failed to load.
    """
    from common.schemas.defaults import schema_classes
    classes = schema_classes(model_name)
    if model_name == 'serial':
        # No envelope, but a claim is judged by its dates, so they are checked as an envelope's are.
        from common.schemas.record_aspects import SerialWarranty
        classes['warranty'] = SerialWarranty
    return classes


CHECKED = ('metadata', 'config', 'refs', 'prefs', 'warranty')     # warranty: a serial's (_load_schema_classes)


def refused_by_schema(obj, model_name: str, data: dict, was: dict) -> str | None:
    """What the save sent into the record's envelopes that their schemas refuse, in words, or None.

    An envelope sent whole is judged whole. One reached by a dotted path (config.ui.theme) is judged as it
    now stands, less what was already wrong with it (``was``: the stored values): a path that adds an
    undeclared key is refused as the same key sent whole is (L9-026), and one that touches something else
    on a record stored before its schema knew the key is not held up by it."""
    whole = set(data) & set(CHECKED)
    reached = {re.split(r'[.\[]', key, maxsplit=1)[0] for key in data} & set(CHECKED) - whole
    violations = validate_envelope(obj, model_name, whole)
    if reached:
        def faults(record):
            return {(v['field'], v['details'].get('type', '')): v for v in validate_envelope(record, model_name, reached)}
        before = faults(SimpleNamespace(**{field: was.get(field) for field in reached}))
        violations += [v for key, v in faults(obj).items() if key not in before]
    return _in_words(model_name, violations)


def validate_envelope(
    obj,
    model_name: str,
    fields_written: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Validate envelope fields on a model instance against Pydantic schemas.

    Args:
        obj: Model instance (after field assignment, before save).
        model_name: Normalized model name (e.g. 'order', 'contact').
        fields_written: Set of field names that were written this save.
            If provided, only validates envelopes that were touched.
            If None, validates all envelopes.

    Returns:
        List of violation dicts: [{field, message, details}]
        Empty list = all valid.
    """
    schemas = _load_schema_classes(model_name)
    if not schemas:
        return []

    violations = []

    for field_name, schema_cls in schemas.items():
        # Skip envelopes that weren't touched this save (if tracking)
        if fields_written is not None and field_name not in fields_written:
            continue

        value = getattr(obj, field_name, None)
        if value is None or value == {}:
            continue

        if not isinstance(value, dict):
            violations.append({
                'field': field_name,
                'message': f'{field_name} must be a dict, got {type(value).__name__}',
                'details': {},
            })
            continue

        try:
            schema_cls.model_validate(value)
        except PydanticValidationError as e:
            for error in e.errors():
                loc = '.'.join(str(p) for p in error.get('loc', []))
                violations.append({
                    'field': f"{field_name}.{loc}" if loc else field_name,
                    'message': error.get('msg', 'Validation error'),
                    'details': {
                        'type': error.get('type', ''),
                        'input': str(error.get('input', ''))[:200],
                    },
                })

    return violations


def _in_words(model_name: str, violations: list) -> str | None:
    if not violations:
        return None
    # Build human-readable message
    parts = []
    for v in violations[:5]:  # cap at 5 to avoid huge responses
        parts.append(f"{v['field']}: {v['message']}")
    msg = '; '.join(parts)
    if len(violations) > 5:
        msg += f' (+{len(violations) - 5} more)'

    logger.warning(f"[SAVE_ENVELOPE] {model_name} rejected: {msg}")
    return msg
