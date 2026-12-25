"""
JSON Field Operations — surgical updates to nested JSON fields.

One function: apply_json_op(). Walks a dot-path into any JSON structure,
handles both dicts and arrays, and only touches the leaf. Everything
else stays untouched.

Operations:
  update  — set the value at path (creates intermediate dicts/arrays)
  merge   — deep-merge a dict into the dict at path (dicts only)
  upsert  — find-or-append in an array by key field, replace the match
  append  — append value to array at path
  remove  — remove from array by key match, or delete dict key
  delete  — alias for remove

Path syntax:
  "config.views"           — nested dict keys
  "config.views[name=Bill]" — array element where name="Bill"
  "refs.keywords"        — any JSON field, any depth

Examples:
  # Set a nested value — only touches the leaf
  apply_json_op(obj, "metadata.flags.reviewed", "update", True)

  # Upsert a view into data.views by name
  apply_json_op(obj, "config.views", "upsert", {"name": "Bill", "list": [...]}, key="name")

  # Append a keyword without replacing the array
  apply_json_op(obj, "refs.keywords", "append", "urgent")

  # Remove a view by name
  apply_json_op(obj, "config.views", "remove", "Bill", key="name")

  # Deep-merge into metadata without touching other keys
  apply_json_op(obj, "metadata.flags", "merge", {"reviewed": True, "priority": 1})

  # Set a value inside an array element
  apply_json_op(obj, "data.views[name=Bill].list", "update", [{"field": "ida"}, {"field": "email"}])
"""
import copy
import json
import logging
import re

from common.models import MAX_JSON_DEPTH

logger = logging.getLogger('console')

MAX_PATH_DEPTH = 8                # max dot-path segments allowed


def apply_json_op(target, path: str, mode: str, value=None, key: str = None) -> bool:
    """Apply a surgical operation to a nested JSON field.

    Args:
        target: Django model instance or dict. If model, reads/writes via getattr/setattr.
        path: Dot-path to the field. Array selectors: "views[name=Bill]".
        mode: "update", "merge", "upsert", "append", "remove", "delete".
        value: The value to set/merge/append/upsert.
        key: For upsert/remove on arrays — the field name to match by.

    Returns:
        True if the operation changed something, False otherwise.

    Raises PathRefused (a ValueError) for a path parse_path does not understand, a path with
    nothing after the field, and on a record a first part that is not one of its JSON fields.
    """
    parts = parse_path(path)

    if len(parts) > MAX_PATH_DEPTH:
        raise PathRefused(f'a path has at most {MAX_PATH_DEPTH} parts')

    # Split into root field (on the model) and remaining path (inside the JSON)
    root_field = parts[0]['key']
    json_path = parts[1:]
    if not json_path:
        # A field alone is assigned as a field, with that path's coercion and checks.
        raise PathRefused('a path names something inside a JSON field, not the field itself')

    # A dot-path may only reach a JSON envelope field of the record.
    if isinstance(target, dict):
        root_val = target.get(root_field)
    else:
        from django.core.exceptions import FieldDoesNotExist
        from django.db import models
        try:
            field = target._meta.get_field(root_field)
        except FieldDoesNotExist:
            field = None
        if not isinstance(field, models.JSONField):
            raise PathRefused(f'{root_field} is not a JSON field: a dotted path reaches inside '
                              f'a JSON field only')
        root_val = getattr(target, root_field)

    # Ensure root is a mutable copy (Django JSONField returns a new dict each time,
    # but we need to set it back after modification)
    if root_val is None:
        root_val = {}
    elif isinstance(root_val, (dict, list)):
        root_val = copy.deepcopy(root_val)

    # Walk the path to the parent of the leaf
    node = root_val
    for i, part in enumerate(json_path[:-1]):
        node = _descend(node, part)
        if node is None:
            # Path doesn't exist — create intermediate structure
            node = _create_intermediate(root_val, json_path[:i + 1])
            if node is None:
                return False

    # Apply the operation at the leaf
    leaf_part = json_path[-1]

    if leaf_part.get('selector'):
        # Path ends with array selector: e.g., "views[name=Bill]"
        arr = _get_child(node, leaf_part['key'])
        if not isinstance(arr, list):
            return False
        sel_key, sel_val = leaf_part['selector']
        idx = next((i for i, el in enumerate(arr) if isinstance(el, dict) and str(el.get(sel_key)) == sel_val), None)
        if mode in ('update', 'merge') and idx is not None:
            if mode == 'merge' and isinstance(arr[idx], dict) and isinstance(value, dict):
                deep_merge(arr[idx], value)
            else:
                arr[idx] = value
        elif mode in ('remove', 'delete') and idx is not None:
            arr.pop(idx)
        elif mode == 'upsert':
            if idx is not None:
                arr[idx] = value
            else:
                arr.append(value)
        else:
            return False
    else:
        # Regular key
        child_key = leaf_part['key']
        if isinstance(node, dict):
            node[child_key] = _apply_at_node(node.get(child_key), mode, value, key)
        elif isinstance(node, list) and child_key.isdigit():
            idx = int(child_key)
            if 0 <= idx < len(node):
                node[idx] = _apply_at_node(node[idx], mode, value, key)
            else:
                return False
        else:
            return False

    # Write back the root value
    if isinstance(target, dict):
        target[root_field] = root_val
    else:
        setattr(target, root_field, root_val)
    return True


def _apply_at_node(current, mode, value, key):
    """Apply an operation at a single node."""
    if mode == 'update':
        return value

    elif mode == 'merge':
        if isinstance(current, dict) and isinstance(value, dict):
            deep_merge(current, value)
            return current
        return value  # fallback to replace

    elif mode == 'upsert':
        if not isinstance(current, list):
            current = []
        if key and isinstance(value, dict):
            match_val = value.get(key)
            idx = next((i for i, el in enumerate(current)
                       if isinstance(el, dict) and el.get(key) == match_val), None)
            if idx is not None:
                current[idx] = value
            else:
                current.append(value)
        else:
            current.append(value)
        return current

    elif mode == 'append':
        if not isinstance(current, list):
            current = []
        if isinstance(value, list):
            current.extend(value)
        else:
            current.append(value)
        return current

    elif mode in ('remove', 'delete'):
        if isinstance(current, list) and key:
            return [el for el in current
                    if not (isinstance(el, dict) and el.get(key) == value)]
        elif isinstance(current, dict) and isinstance(value, str):
            current.pop(value, None)
            return current
        return current

    return current


class PathRefused(ValueError):
    """A payload key the one parser does not understand, or a path that reaches where a path
    may not. Refused with what is wrong, never read as something else."""


_SELECTOR = re.compile(r'^([^\[\]=]+)\[(\w+)=([^\[\]]+)\]$')


def parse_path(path: str) -> list:
    """The one reading of a payload key, for the door's judgement and for the assignment alike.

    "config.views[name=Bill].list" ->
    [
        {"key": "config"},
        {"key": "views", "selector": ("name", "Bill")},
        {"key": "list"},
    ]

    The first part names a field of the record; the parts after it walk inside that field's
    JSON. A selector picks one element of a list inside the JSON, so it is never on the first
    part: a key that named a column and a selector and nothing more was taken by the edit list
    for no field at all and by the assignment for a path, and set the column whole past every
    guard that reads a key by its name (L9-020). What is not understood is refused:
    an empty part, a bracket that is not a whole ``name[key=value]``, a selector on the first
    part, a part that begins with an underscore.
    """
    if not isinstance(path, str) or not path:
        raise PathRefused('a key is a field name, or a dotted path into a JSON field')
    parts = []
    for index, segment in enumerate(path.split('.')):
        if not segment:
            raise PathRefused('a dotted path has no empty part')
        if '[' in segment or ']' in segment:
            m = _SELECTOR.match(segment)
            if not m:
                raise PathRefused('a selector is written list[key=value]')
            if index == 0:
                raise PathRefused('a selector picks an element of a list inside a JSON field; '
                                  'it cannot follow the field itself')
            part = {'key': m.group(1), 'selector': (m.group(2), m.group(3))}
        else:
            part = {'key': segment}
        if part['key'].startswith('_'):
            # "__dict__.is_superuser" walked into the instance dict and setattr'd it back
            # (adversarial review 2026-09-15).
            raise PathRefused('no part of a path begins with an underscore')
        parts.append(part)
    return parts


def plain_path(path: str) -> str:
    """The dotted path a key names, selectors left out: the name every list (edit, server-kept,
    system) knows it by. An element of a list shares the list's path."""
    return '.'.join(part['key'] for part in parse_path(path))


def _get_child(node, key):
    """Get a child value from dict or list."""
    if isinstance(node, dict):
        return node.get(key)
    elif isinstance(node, list) and key.isdigit():
        idx = int(key)
        return node[idx] if 0 <= idx < len(node) else None
    return None


def _descend(node, part):
    """Walk one step into the structure."""
    key = part['key']
    child = _get_child(node, key)
    if part.get('selector') and isinstance(child, list):
        sel_key, sel_val = part['selector']
        match = next((el for el in child
                      if isinstance(el, dict) and str(el.get(sel_key)) == sel_val), None)
        return match
    return child


def _create_intermediate(root, parts):
    """Create intermediate dicts/lists along the path."""
    node = root
    for part in parts:
        key = part['key']
        if isinstance(node, dict):
            if key not in node:
                node[key] = [] if part.get('selector') else {}
            node = node[key]
            if part.get('selector') and isinstance(node, list):
                sel_key, sel_val = part['selector']
                match = next((el for el in node
                             if isinstance(el, dict) and str(el.get(sel_key)) == sel_val), None)
                if match is None:
                    new_el = {sel_key: sel_val}
                    node.append(new_el)
                    node = new_el
                else:
                    node = match
    return node


def _check_json_depth(obj, max_depth: int = MAX_JSON_DEPTH, depth: int = 0) -> int:
    """Return max nesting depth of a dict/list structure (stops counting at max_depth)."""
    if depth >= max_depth:
        return depth
    if isinstance(obj, dict):
        if not obj:
            return depth
        return max(_check_json_depth(v, max_depth, depth + 1) for v in obj.values())
    if isinstance(obj, list):
        if not obj:
            return depth
        return max(_check_json_depth(v, max_depth, depth + 1) for v in obj)
    return depth


def deep_merge(a: dict, b: dict, max_depth: int = MAX_JSON_DEPTH, _depth: int = 0) -> dict:
    """Recursively merge dict b into dict a, in place, and return a. Dicts merge; lists
    and leaves replace. ``max_depth`` bounds the nesting a crafted payload can force —
    a model may widen it per field (common.models.json_depth_cap).

    Raises ValueError if the merge would go deeper than max_depth.
    """
    if _depth >= max_depth:
        raise ValueError(f"JSON merge depth exceeds {max_depth} levels")
    for k, v in (b or {}).items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            deep_merge(a[k], v, max_depth, _depth + 1)
        else:
            if isinstance(v, (dict, list)):
                if _depth + _check_json_depth(v, max_depth) >= max_depth:
                    raise ValueError(f"JSON nesting depth exceeds {max_depth} levels")
            a[k] = v
    return a
