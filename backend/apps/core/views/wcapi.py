from __future__ import annotations
from typing import Any, Dict, List, Optional, Set
from datetime import timedelta
import difflib
import json
import logging
import re

logger = logging.getLogger(__name__)

from django.core.exceptions import FieldError, ValidationError
from django.db.models import Q
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView
from django.utils import timezone

from apps.core.services import access, list_order
from apps.core.services import record_serialize as services
from apps.core.services.door import Actor
from apps.core.constants.filter_operators import ALLOWED_LOOKUPS, TEXT_LOOKUPS
from apps.core.services.field_projection import criteria_paths, filter_response_data, in_criteria
from apps.core.utils.registry import resolve, get as get_registry_config
from common.api_responses import api_response






#: A filter so prefixed leaves out the records it matches.
EXCLUDE = 'exclude__'
JSON_KEY = re.compile(r'^[A-Za-z0-9_]{1,40}$')
#: Words of the list request itself, never read as filters on a field.
QUERY_WORDS = frozenset({'model_name', 'model', 'id', 'fields', 'limit', 'offset', 'page', 'page_size',
                         'q', 'search', 'keyword', 'search_fields', 'saved_search', 'saved_search_name',
                         'saved_search_id', 'search_id', 'order_by', 'ordering', 'sort',
                         'format', 'raw', 'include_resolved'})


def _json_scalar(value: Any) -> Any:
    """A JSON envelope stores typed values: "3" must match the number 3,
    "true" the boolean. Anything else stays the string it was."""
    if not isinstance(value, str):
        return value
    try:
        parsed = json.loads(value)
    except (ValueError, TypeError):
        return value
    return parsed if isinstance(parsed, (int, float, bool)) else value


def _contained(value: Any) -> Any:
    """The list or object a JSON column is to contain, as sent: assigned_to__contains=[{"id": 8}].
    None when it is neither, or is empty: everything contains an empty one."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, (list, dict)) and value else None


def _leaves_named(value: Any, path: str) -> Set[str]:
    """The dotted leaves a contained value compares. An element of a list shares the list's path."""
    if isinstance(value, dict) and value:
        return set().union(*(_leaves_named(v, f'{path}.{k}') for k, v in value.items()))
    if isinstance(value, list) and value:
        return set().union(*(_leaves_named(v, path) for v in value))
    return {path}


class UnknownFilterError(ValueError):
    """A query filter names a field or lookup the model does not have.

    Dropping it silently returns a wider result set than asked for — the caller
    cannot tell "no such field" from "nothing matched". The message coaches:
    it names what was rejected, the nearest real field, and how to filter JSON.
    """

    # Dots are echoed too: 'totals.balance' is an honest mistake worth naming.
    SAFE_NAME = re.compile(r'^[A-Za-z0-9_.]{1,40}$')
    NESTED = re.compile(r'^([A-Za-z_]{1,20})\[')

    def __init__(self, model_key: str, keys, field_names=None, allowed_lookups=None,
                 filterable=None):
        # Never echo a caller-supplied name that is not a plain identifier; a nested key is
        # echoed by its identifier prefix only (filters[…]).
        def shown(k):
            if self.SAFE_NAME.match(str(k)):
                return k
            m = self.NESTED.match(str(k))
            return f'{m.group(1)}[…]' if m else '<invalid>'
        self.keys = list(dict.fromkeys(shown(k) for k in keys))
        self.model_key = model_key
        # A nested object serialized into the query string (filters[status]=…, fields[]=…)
        # is a shape, not a field: say so once, and how to send it (2026-10-25).
        nested = sorted({m.group(1) for k in keys if (m := self.NESTED.match(str(k)))})
        lead_hints = ([f"Send filters flat in the query string — ?status=open&amount__gte=100, a "
                       f"list comma-separated as ?status__in=open,in-progress — not nested as "
                       f"{' or '.join(f'{n}[…]' for n in nested)}."] if nested else [])
        hints = self._coach([k for k in self.keys if not k.endswith('[…]')],
                            set(field_names or ()), set(allowed_lookups or ()),
                            list(filterable or sorted(field_names or ())))
        self.hints = list(dict.fromkeys(lead_hints + hints))     # each hint once
        lead = (f"{model_key}: no filter field named "
                f"{', '.join(repr(k) for k in self.keys)}.")
        super().__init__(' '.join([lead] + self.hints))

    @staticmethod
    def _coach(keys, field_names, allowed_lookups, filterable) -> List[str]:
        hints: List[str] = []
        for key in keys:
            base, _, lookup = str(key).partition('__')
            if '.' in base:
                envelope, _, rest = base.partition('.')
                path = rest.replace('.', '__')
                if envelope in field_names:
                    hints.append(
                        f"'{base}' is a value inside the {envelope} JSON envelope: "
                        f"filter it as '{envelope}__{path}'.")
                else:
                    hints.append(f"'{base}' is not a field; JSON paths are written with __.")
                continue
            if base in field_names and lookup:
                hints.append(
                    f"'{base}' is a field but '{lookup}' is not a comparison; "
                    f"use one of: {', '.join(sorted(allowed_lookups))}.")
                continue
            near = difflib.get_close_matches(base, sorted(field_names), n=2, cutoff=0.6)
            if near:
                hints.append(f"Did you mean {' or '.join(repr(n) for n in near)}?")
            elif filterable:
                hints.append(f"Fields you can filter include: {', '.join(filterable[:8])}.")
        return hints


class NotViewableError(ValueError):
    """A filter, a search field or an ordering names a field the caller's role may not view.

    Which rows come back, and in what order, says something about the value they were chosen
    by: a hidden value could be read one comparison at a time (S2-003). Refused by name, never
    skipped: a skipped filter answers with more rows than were asked for.
    """

    def __init__(self, model_key: str, names, use: str):
        safe = UnknownFilterError.SAFE_NAME
        self.keys = list(dict.fromkeys(n if safe.match(str(n)) else '<invalid>' for n in names))
        self.model_key = model_key
        it = 'it' if len(self.keys) == 1 else 'them'
        super().__init__(
            f"{model_key}: cannot {use} {', '.join(repr(k) for k in self.keys)}: your role may "
            f"not view {it}. Filter, search and order on the fields your role can see on a "
            f"{model_key}; an admin sets which those are.")


class NotAFieldError(ValueError):
    """An ordering or a search field names nothing the list can be ordered by or searched in.

    It was dropped and the list came back in its usual order, or searched in its usual fields:
    the caller was told a sort or a search had happened that had not. Refused by name.
    """

    def __init__(self, model_key: str, names, use: str, can):
        safe = UnknownFilterError.SAFE_NAME
        self.keys = list(dict.fromkeys(n if safe.match(str(n)) else '<invalid>' for n in names))
        self.model_key = model_key
        near = [m for k in self.keys for m in difflib.get_close_matches(k, sorted(can), n=1, cutoff=0.6)]
        hint = (f" Did you mean {' or '.join(repr(n) for n in dict.fromkeys(near))}?" if near
                else f" It can be: {', '.join(sorted(can)[:8])}." if can else '')
        super().__init__(f"{model_key}: cannot {use} {', '.join(repr(k) for k in self.keys)}: "
                         f"a {model_key} list is not {'searched in' if use == 'search in' else 'ordered by'} "
                         f"{'it' if len(self.keys) == 1 else 'them'}.{hint}")


class SearchFailedError(ValueError):
    """The keyword search could not be run. The unsearched list is not the answer to it."""


class RefusedFilterError(ValueError):
    """A filter whose field exists but whose comparison or value the database cannot apply
    (amount=abc, customer__gte=x). Ignoring it answered with every record (2026-12-20)."""

    def __init__(self, model_key: str, key: str, value: Any, reason: Exception):
        self.key = key
        said = ' '.join(getattr(reason, 'messages', None) or [str(reason)])
        super().__init__(f"{model_key}: the filter {key}={str(value)[:60]} cannot be applied. {said}")


def delete_response(request, model_key, record_id):
    """DELETE /wcapi/<model>/<id>/ — the delete itself is the door's."""
    from django.conf import settings as _settings
    from apps.core.services.delete import delete_record
    from apps.core.services.door import Actor, Refused

    if getattr(_settings, 'READ_ONLY_MODE', False):
        return api_response(
            success=False, status_code=405,
            message='This is a read-only demo. Download WebClerk at webclerk.com to modify data.',
            error={'code': 'demo_read_only', 'details': 'Deletes are disabled on the demo instance.'})

    try:
        result = delete_record(Actor.from_request(request), model_key, record_id)
    except Refused as refused:
        return api_response(success=False, status_code=refused.status,
                            message=refused.message, error=refused.as_error())
    except Exception:
        logger.exception("delete failed for %s #%s", model_key, record_id)
        return api_response(
            success=False,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            message="delete failed",
            error={"code": "delete_failed",
                   "details": {"model_name": model_key, "id": record_id}},
        )

    return api_response(data=result.payload(), status_code=status.HTTP_200_OK)


class WCAPIGetView(APIView):
    """Read-only WCAPI endpoint supporting query-parameter access with filtering, pagination, and search.

    The one read channel (Bill, 2026-09-23: all gets flow through one channel, and seeing
    more than published items requires authorization). Anonymous visitors are answered by
    _public alone; every other branch of this view runs for a signed-in person only.
    """

    http_method_names = ["get", "options", "head"]
    permission_classes = [AllowAny]

    def _public(self, request, model_key: str, record_id) -> Response:
        """An anonymous read: published rows of a public model, projected to public leaves.
        Only while the company has the public catalogue switched on (Q645: it ships off)."""
        from apps.core.services import access
        from apps.core.services.company_profile import public_catalogue_on
        from apps.core.services.field_projection import filter_data_by_fields

        fields = access.public_fields(model_key)
        if not fields or not public_catalogue_on():
            return Response({"detail": "Authentication credentials were not provided."},
                            status=status.HTTP_401_UNAUTHORIZED)
        ModelCls, qs = services.visible_queryset(model_key, actor=Actor.from_request(request))

        def project(obj):
            return filter_data_by_fields(services.to_dict(obj), fields)

        if record_id is not None:
            try:
                obj = qs.filter(pk=int(record_id)).first()
            except (TypeError, ValueError):
                return api_response(error="id must be an integer", status_code=400)
            return api_response(data={"record": project(obj) if obj else None})

        search = (request.query_params.get("search") or "").strip()
        if search:
            text = {f.name for f in ModelCls._meta.get_fields()
                    if f.get_internal_type() in ("CharField", "TextField")} if ModelCls else set()
            q = Q()
            for name in (f for f in fields if f in text):
                q |= Q(**{f"{name}__icontains": search})
            qs = qs.filter(q)

        total = qs.count()
        limit, offset = self._parse_pagination(request)
        results = [project(obj) for obj in qs.order_by("name", "id")[offset:offset + limit]]
        return api_response(data={
            "results": results,
            "count": len(results),
            "total": total,
            "limit": limit,
            "offset": offset,
            "page": (offset // limit) + 1,
            "total_pages": (total + limit - 1) // limit,
            "has_next": offset + limit < total,
            "has_previous": offset > 0,
        })

    @staticmethod
    def _get_line_key(header_key: str) -> Optional[str]:
        """Derive line registry key from header key via model registry."""
        from apps.core.constants.model_registry import get_model_meta
        line_key = f"{header_key}_line"
        meta = get_model_meta(line_key)
        return line_key if meta else None

    def _action_attachments_map(self, action_ids: List[int], actor=None) -> Dict[int, List[Dict[str, Any]]]:
        """Each action's attached documents, only those the viewer's door shows them (2026-11-29:
        a staff-only document's name reached a customer through the action list)."""
        if not action_ids:
            return {}

        try:
            from apps.docs.models import Document, LinkageEntry
        except Exception:
            return {}

        action_entries = list(
            LinkageEntry.objects.filter(
                model_name="action",
                record_id__in=action_ids,
                purpose="attachment",
            ).values("record_id", "group_id")
        )
        if not action_entries:
            return {}

        group_to_actions: Dict[int, List[int]] = {}
        for row in action_entries:
            group_id = row.get("group_id")
            record_id = row.get("record_id")
            if not isinstance(group_id, int) or not isinstance(record_id, int):
                continue
            group_to_actions.setdefault(group_id, []).append(record_id)

        if not group_to_actions:
            return {}

        group_ids = list(group_to_actions.keys())
        doc_entries = list(
            LinkageEntry.objects.filter(
                model_name="document",
                group_id__in=group_ids,
                purpose="attachment",
            ).values("group_id", "record_id")
        )

        document_ids = {
            row.get("record_id")
            for row in doc_entries
            if isinstance(row.get("record_id"), int)
        }
        if actor is None:
            return {action_id: [] for action_id in action_ids}       # no viewer, no documents
        from apps.core.services.record_serialize import visible_queryset
        documents = {
            doc.id: doc
            for doc in visible_queryset('document', actor=actor)[1].filter(id__in=document_ids)
        }

        result: Dict[int, List[Dict[str, Any]]] = {action_id: [] for action_id in action_ids}
        for row in doc_entries:
            group_id = row.get("group_id")
            doc_id = row.get("record_id")
            if not isinstance(group_id, int) or not isinstance(doc_id, int):
                continue
            doc = documents.get(doc_id)
            if not doc:
                continue

            doc_path = doc.path if isinstance(doc.path, dict) else {}
            url = doc_path.get("url") or f"/wcapi/document/{doc.id}/"
            attachment_payload = {
                "id": doc.id,
                "name": doc.name,
                "mime_type": doc.mime_type,
                "size_bytes": doc.size_bytes,
                "url": url,
                "path": doc.path,
            }

            for action_id in group_to_actions.get(group_id, []):
                result.setdefault(action_id, []).append(attachment_payload)

        return result

    @staticmethod
    def _normalize_model_key(model_key: str | None) -> str:
        return (model_key or "").replace("/", "").replace("_", "").lower()

    def _should_include_lines(self, model_key: str | None) -> bool:
        return self._get_line_key(self._normalize_model_key(model_key)) is not None

    def _serialize_lines(self, obj, request) -> List[Dict[str, Any]]:
        logger.debug("_serialize_lines: obj.id=%s", getattr(obj, 'id', '?'))
        
        manager = getattr(obj, "lines", None)
        if not hasattr(manager, "all"):
            logger.debug("_serialize_lines: no lines manager, returning []")
            return []
        try:
            qs = manager.all()
            qs = qs.order_by(*list_order.order(qs.model._meta.model_name, qs.model))
        except Exception as e:
            logger.error("_serialize_lines: exception getting queryset: %s", e)
            return []

        from apps.transactions.services.browser_totals import line_totals_not_stored
        lines = list(qs)
        worked = line_totals_not_stored(obj, lines)
        results: List[Dict[str, Any]] = []
        for line in lines:
            try:
                allow = None
                payload = services.to_dict(line, allow=allow)
            except Exception:
                payload = {}
            if not isinstance(payload, dict):
                continue
            if line.pk in worked:
                payload["totals"] = worked[line.pk]
            results.append(payload)
        logger.debug("_serialize_lines: returning %d lines", len(results))
        return results

    def _line_model_key(self, model_key: str | None) -> Optional[str]:
        if not model_key:
            return None
        return self._get_line_key(self._normalize_model_key(model_key))

    def _merge_line_dicts(self, primary: Dict[str, Any], secondary: Dict[str, Any]) -> Dict[str, Any]:
        merged = dict(primary or {})
        for key, value in (secondary or {}).items():
            if key not in merged or merged[key] in (None, "", [], {}):
                merged[key] = value
        return merged

    def _extract_lines_from_refs(self, obj, model_key: str, request) -> List[Dict[str, Any]]:
        try:
            refs = getattr(obj, "refs", {}) or {}
        except Exception:
            return []

        if not isinstance(refs, dict):
            return []

        links = refs.get("links")
        if not isinstance(links, dict):
            return []

        line_model_key = self._line_model_key(model_key)
        if not line_model_key:
            return []

        target_norm = self._normalize_model_key(line_model_key).rstrip('s')
        raw_entries: List[Any] = []
        for key, bucket in links.items():
            key_norm = self._normalize_model_key(str(key)).rstrip('s')
            if key_norm != target_norm:
                continue
            if isinstance(bucket, list):
                raw_entries.extend(bucket)

        if not raw_entries:
            return []

        fetch_ids: Set[int] = set()
        for entry in raw_entries:
            if isinstance(entry, dict):
                ident = entry.get("id")
            else:
                ident = entry
            if isinstance(ident, int):
                fetch_ids.add(ident)
            elif isinstance(ident, str) and ident.isdigit():
                fetch_ids.add(int(ident))

        fetched_map: Dict[int, Dict[str, Any]] = {}
        if fetch_ids and line_model_key:
            try:
                ModelCls, qs = services.visible_queryset(line_model_key, actor=Actor.from_request(request))
                objs = list(qs.filter(pk__in=fetch_ids))
                for line in objs:
                    allow_line = None
                    fetched_map[getattr(line, "pk")] = services.to_dict(line, allow=allow_line)
            except Exception:
                pass

        entries: List[Dict[str, Any]] = []
        for entry in raw_entries:
            if isinstance(entry, dict):
                data = dict(entry)
                ident = data.get("id")
                parsed_id = None
                if isinstance(ident, int):
                    parsed_id = ident
                elif isinstance(ident, str) and ident.isdigit():
                    parsed_id = int(ident)
                    data["id"] = parsed_id
                if parsed_id is not None and parsed_id in fetched_map:
                    data = self._merge_line_dicts(fetched_map[parsed_id], data)
                entries.append(data)
            else:
                parsed_id = None
                if isinstance(entry, int):
                    parsed_id = entry
                elif isinstance(entry, str) and entry.isdigit():
                    parsed_id = int(entry)
                if parsed_id is not None and parsed_id in fetched_map:
                    entries.append(fetched_map[parsed_id])
                elif parsed_id is not None:
                    entries.append({"id": parsed_id})

        return entries

    def _merge_line_records(self, primary: List[Dict[str, Any]], supplements: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not primary:
            return [dict(item) for item in supplements if isinstance(item, dict)]
        merged: List[Dict[str, Any]] = [dict(item) for item in primary if isinstance(item, dict)]
        index: Dict[int, int] = {}
        for idx, item in enumerate(merged):
            ident = item.get("id")
            if isinstance(ident, int):
                index[ident] = idx
        for sup in supplements:
            if not isinstance(sup, dict):
                continue
            data = dict(sup)
            ident = data.get("id")
            if isinstance(ident, str) and ident.isdigit():
                ident = int(ident)
                data["id"] = ident
            if isinstance(ident, int) and ident in index:
                merged[index[ident]] = self._merge_line_dicts(merged[index[ident]], data)
            else:
                merged.append(data)
                if isinstance(ident, int):
                    index[ident] = len(merged) - 1
        return merged

    def _collect_lines(self, obj, model_key: str, request) -> List[Dict[str, Any]]:
        logger.debug("_collect_lines: model_key=%s obj.id=%s", model_key, getattr(obj, 'id', '?'))
        
        db_lines = self._serialize_lines(obj, request)
        ref_lines = self._extract_lines_from_refs(obj, model_key, request)
        
        if not db_lines:
            return ref_lines
        if not ref_lines:
            return db_lines
        merged = self._merge_line_records(db_lines, ref_lines)
        logger.debug("_collect_lines: merged %d db + %d ref → %d lines", len(db_lines), len(ref_lines), len(merged))
        return merged

    def _field_types(self, ModelCls) -> Dict[str, str]:
        field_types: Dict[str, str] = {}
        for field in ModelCls._meta.get_fields():
            if hasattr(field, "get_internal_type"):
                field_types[field.name] = field.get_internal_type()
        return field_types

    def _coerce_filter_value(self, field_type: str, value: Any, lookup_type: str = "exact") -> Any:
        if value is None:
            return None

        if lookup_type == "isnull":
            # ?contact__isnull=true — the lookup takes a bool whatever the field's type.
            lowered = str(value).strip().lower()
            if lowered in {"true", "1", "yes"}:
                return True
            if lowered in {"false", "0", "no"}:
                return False
            return value          # not a bool: the caller coaches it as an unknown filter

        if lookup_type in TEXT_LOOKUPS:
            return value          # as typed: amount__icontains=9 made 9.0 found one of eight

        if lookup_type in {"in", "range"}:
            if isinstance(value, str):
                parts = [part.strip() for part in value.split(",") if part.strip()]
            elif isinstance(value, list):
                parts = value
            else:
                parts = [value]
            return [self._coerce_filter_value(field_type, part, "exact") for part in parts]

        if isinstance(value, str):
            lowered = value.lower()
            if field_type in {"BooleanField", "NullBooleanField"}:
                if lowered in {"true", "1", "yes"}:
                    return True
                if lowered in {"false", "0", "no"}:
                    return False
                if lowered in {"null", "none", ""}:
                    return None

            if field_type in {"IntegerField", "BigIntegerField", "PositiveIntegerField", "SmallIntegerField"}:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return value

            if field_type in {"FloatField", "DecimalField"}:
                try:
                    return float(value)
                except (TypeError, ValueError):
                    return value

        return value

    def _resolve_relative_period(self, spec: Any) -> Dict[str, int]:
        if not isinstance(spec, dict):
            return {}

        field_name = str(spec.get("field") or "").strip()
        preset = str(spec.get("preset") or "").strip().lower()
        if not field_name or not preset:
            return {}

        now = timezone.localtime(timezone.now())
        if preset == "current_month":
            start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            if start.month == 12:
                next_start = start.replace(year=start.year + 1, month=1)
            else:
                next_start = start.replace(month=start.month + 1)
        elif preset == "current_quarter":
            quarter_start_month = ((now.month - 1) // 3) * 3 + 1
            start = now.replace(month=quarter_start_month, day=1, hour=0, minute=0, second=0, microsecond=0)
            if quarter_start_month == 10:
                next_start = start.replace(year=start.year + 1, month=1)
            else:
                next_start = start.replace(month=quarter_start_month + 3)
        else:
            return {}

        end = next_start - timedelta(milliseconds=1)
        return {
            f"{field_name}__gte": int(start.timestamp() * 1000),
            f"{field_name}__lte": int(end.timestamp() * 1000),
        }

    def _request_filter_specs(self, saved_data: Dict[str, Any], ModelCls) -> Dict[str, Dict[str, Any]]:
        raw_specs = saved_data.get("request_filters")
        if not isinstance(raw_specs, dict):
            return {}

        field_names = {f.name for f in ModelCls._meta.get_fields()}
        allowed_lookups = ALLOWED_LOOKUPS
        normalized: Dict[str, Dict[str, Any]] = {}
        for param_name, spec in raw_specs.items():
            if not isinstance(param_name, str) or not param_name.strip():
                continue
            if isinstance(spec, str):
                spec = {"field": spec}
            if not isinstance(spec, dict):
                continue

            field_name = str(spec.get("field") or "").strip()
            lookup = str(spec.get("lookup") or "exact").strip()
            if field_name not in field_names or lookup not in allowed_lookups:
                continue

            normalized[param_name.strip()] = {
                "field": field_name,
                "lookup": lookup,
            }
        return normalized

    def _saved_request_filters(
        self,
        request,
        saved_data: Dict[str, Any],
        ModelCls,
        model_key: str,
        criteria,
    ) -> tuple[Dict[str, Any], Set[str]]:
        specs = self._request_filter_specs(saved_data, ModelCls)
        if not specs:
            return {}, set()
        asked = [spec["field"] for name, spec in specs.items()
                 if request.query_params.get(name) not in (None, "")]
        self._viewable_or_refuse(model_key, ModelCls, asked, criteria, 'filter on')

        field_types = self._field_types(ModelCls)
        filters: Dict[str, Any] = {}
        consumed: Set[str] = set()
        for param_name, spec in specs.items():
            raw_value = request.query_params.get(param_name)
            if raw_value in (None, ""):
                continue
            field_name = spec["field"]
            lookup = spec["lookup"]
            key = field_name if lookup == "exact" else f"{field_name}__{lookup}"
            filters[key] = self._coerce_filter_value(field_types.get(field_name, ""), raw_value, lookup)
            consumed.add(param_name)

        return filters, consumed

    def _saved_request_keyword(self, request, saved_data: Dict[str, Any]) -> Optional[str]:
        request_keyword = saved_data.get("request_keyword")
        if isinstance(request_keyword, str):
            candidate = (request.query_params.get(request_keyword) or "").strip()
            return candidate or None
        return None

    def _parse_filters(self, params, model_key: str, ModelCls, criteria,
                       reserved_keys: Optional[Set[str]] = None) -> Dict[str, Any]:
        """
        Parse and validate filter parameters: the query string's, or a saved search's filters.
        
        Supports:
        - Field equality: ?status=active&priority=high
        - Field comparisons: ?created_after=2025-01-01&amount__gte=100
        - Negation: ?status__ne=canceled
        - A JSON list or object that holds this: ?assigned_to__contains=[{"id": 8}]
        - What a dashboard's planned or no-journal count counted: ?held_count=planned (held_counts.LIST_WORD)
        - The open documents, as every figure counts them: ?open_documents=true (validate_status.OPEN_WORD)
        
        ``criteria`` is what the caller may choose rows by (field_projection.criteria_paths):
        a filter on anything else is refused by name (NotViewableError).

        Returns dict of filters safe to apply to queryset.
        """
        filters = {}
        unknown: List[str] = []
        hidden: List[str] = []
        field_names = {f.name for f in ModelCls._meta.get_fields()}
        field_types = self._field_types(ModelCls)
        reserved_keys = reserved_keys or set()

        def _resolve_parent_field() -> Optional[str]:
            parent_candidates = (
                'quote', 'order', 'invoice', 'purchase',
                'workorder', 'receipt', 'requisition'
            )
            for candidate in parent_candidates:
                if candidate in field_names:
                    return candidate
            return None
        
        logger.info(f"[_parse_filters] model_key={model_key}, params={dict(params)}")
        from apps.core.services.dashboard.held_counts import DOCUMENTS, LIST_WORD
        from apps.transactions.services.validate_status import OPEN_WORD
        
        def add(filter_key: str, filter_value: Any) -> None:
            filters[EXCLUDE + filter_key if negated else filter_key] = filter_value

        for key, value in params.items():
            # exclude__status__icontains=open: every record the comparison does not match
            # (the Filter panel's "not contains").
            asked, negated = key, key.startswith(EXCLUDE)
            if negated:
                key = key[len(EXCLUDE):]
            # Skip reserved parameters
            if key in QUERY_WORDS and not negated:
                continue
            if key in reserved_keys:
                continue
            if key in (LIST_WORD, OPEN_WORD) and not negated and ModelCls._meta.model_name in DOCUMENTS:
                if self._may_choose_by(model_key, ModelCls, 'status', criteria):     # as the count itself asks
                    add(key, value)
                else:
                    hidden.append(asked)
                continue

            # model_name_filter → filter by the model_name column
            # (model_name is reserved as the wcapi table selector, so models
            # that have a model_name column use this alias to filter by it)
            if key == 'model_name_filter' and 'model_name' in field_names:
                key = 'model_name'

            # Map generic parent filters to the actual FK field on line models
            if key in {'parent', 'parent_id'}:
                parent_field = _resolve_parent_field()
                if parent_field:
                    key = parent_field
            
            # Validate field name (before __lookup)
            field_base = key.split('__')[0]
            # A computed value that is one column's own (OrgBase.display_name is company) is
            # filtered on that column, and judged as that column.
            column = (getattr(ModelCls, 'COMPUTED_COLUMN', None) or {}).get(field_base)
            if column and field_base not in field_names:
                key = column + key[len(field_base):]
                field_base = column
            # Django FK fields: parent_item_id → parent_item is the field name
            if field_base not in field_names and field_base.endswith('_id'):
                fk_name = field_base[:-3]  # strip _id suffix
                if fk_name in field_names:
                    field_base = fk_name
                    key = fk_name + ('__' + key.split('__')[1] if '__' in key else '')
            if field_base not in field_names:
                unknown.append(asked)
                continue
            is_json = field_types.get(field_base) == 'JSONField'
            if not (is_json and '__' in key) and not self._may_choose_by(
                    model_key, ModelCls, field_base, criteria):
                hidden.append(asked)
                continue

            # Support common lookup formats
            lookup_type = 'exact'
            if '__' in key:
                parts = key.split('__')[1:]
                if is_json:
                    # A JSON envelope is filterable by key path: quantity__active,
                    # totals__cash_state, item__item_id, quantity__active__gte.
                    if parts and parts[-1] in ALLOWED_LOOKUPS:
                        lookup_type, path = parts[-1], parts[:-1]
                    else:
                        lookup_type, path = 'exact', parts
                    if lookup_type == 'contains' and not path:
                        # The whole column contains this: assigned_to__contains=[{"id": 8}], an
                        # Action's people with contact 8 among them, in any place.
                        held = _contained(value)
                        if held is None:
                            unknown.append(asked)
                        elif not all(self._may_choose_by(model_key, ModelCls, leaf, criteria)
                                     for leaf in _leaves_named(held, field_base)):
                            hidden.append(asked)
                        else:
                            add(key, held)
                        continue
                    if not path or not all(JSON_KEY.match(part) for part in path):
                        unknown.append(asked)
                        continue
                    # An element of a list shares the list's path: an index is no part of it.
                    leaf = '.'.join([field_base] + [part for part in path if not part.isdigit()])
                    if not self._may_choose_by(model_key, ModelCls, leaf, criteria):
                        hidden.append(asked)
                        continue
                    if lookup_type == 'in':
                        add(key, self._coerce_filter_value('', value, 'in'))
                    elif lookup_type in TEXT_LOOKUPS - {'contains'}:       # contains is JSON containment here
                        add(key, value)
                    else:
                        add(key, _json_scalar(value))
                    continue
                lookup_type = parts[0]
                if lookup_type not in ALLOWED_LOOKUPS or len(parts) > 1:
                    unknown.append(asked)
                    continue

                # A link's column shows the linked record's id: text is matched in that id.
                if lookup_type in TEXT_LOOKUPS and field_types.get(field_base) in {'ForeignKey', 'OneToOneField'}:
                    add(f'{field_base}__pk__{lookup_type}', value)
                    continue
                
                # Handle 'ne' (not equal) by converting to Q object later
                if lookup_type == 'ne':
                    # Store for later Q object handling
                    add(key, self._coerce_filter_value(field_types.get(field_base, ''), value, lookup_type))
                    continue

            coerced = self._coerce_filter_value(field_types.get(field_base, ''), value, lookup_type)
            if lookup_type == 'isnull' and not isinstance(coerced, bool):
                unknown.append(f'{key}={value}')
                continue

            # User searching for "" on a nullable field means "find nulls"
            if coerced == '' and lookup_type == 'exact':
                add(field_base + '__isnull', True)
            else:
                add(key, coerced)

        if unknown:
            # Coach with columns a caller can actually filter — not JSON envelopes
            # or reverse relations.
            filterable = sorted(
                name for name, kind in field_types.items()
                if kind not in {'JSONField', 'ManyToManyField', 'OneToManyRel', 'ManyToOneRel'}
                and not name.startswith('_')
            )
            raise UnknownFilterError(model_key, unknown, field_names, ALLOWED_LOOKUPS,
                                     filterable=filterable)

        if hidden:
            raise NotViewableError(model_key, hidden, 'filter on')

        logger.info(f"[_parse_filters] Parsed filters: {filters}")
        return filters

    @staticmethod
    def _may_choose_by(model_key: str, ModelCls, path: str, criteria) -> bool:
        """May the caller choose rows by this path: a column by either of its names (customer,
        customer_id), a value inside a JSON field by its dotted path, or a whole branch of one
        (comments.process, as a list column names it) when the model declares leaves beneath it
        and the caller may choose by every one of them. A branch with no declared leaf
        (connection.encryption) is no one's. Never what no answer carries."""
        if services.is_never_served(model_key, path):
            return False
        names = {path}
        if '.' not in path:
            try:
                field = ModelCls._meta.get_field(path)
            except Exception:  # noqa: BLE001 - not a field of the model: no second name
                field = None
            names |= {n for n in (getattr(field, 'name', None), getattr(field, 'attname', None)) if n}
        if criteria is None or any(in_criteria(name, criteria) for name in names):
            return True
        from apps.core.services.field_leaves import model_leaves
        beneath = [leaf for leaf in model_leaves(model_key)['leaves'] if leaf.startswith(f'{path}.')]
        return bool(beneath) and all(in_criteria(leaf, criteria) for leaf in beneath)

    def _viewable_or_refuse(self, model_key: str, ModelCls, names, criteria, use: str) -> None:
        """Refuse, by name, the columns of ``names`` the caller may not choose rows by."""
        hidden = [name for name in (str(n).lstrip('-') for n in names)
                  if not self._may_choose_by(model_key, ModelCls, name, criteria)]
        if hidden:
            raise NotViewableError(model_key, hidden, use)


    def _validate_search_fields(self, model_key: str, ModelCls, raw_fields: Any) -> List[str]:
        """The text fields a caller asked the search to look in; a name that is not one is refused."""
        if raw_fields is None:
            return []

        if isinstance(raw_fields, str):
            requested = [f.strip() for f in raw_fields.split(",") if f.strip()]
        elif isinstance(raw_fields, list):
            requested = [str(f).strip() for f in raw_fields if str(f).strip()]
        else:
            return []

        allowed_types = {"CharField", "TextField", "EmailField", "URLField", "SlugField"}
        searchable = {f.name for f in ModelCls._meta.concrete_fields
                      if f.get_internal_type() in allowed_types}
        unknown = [name for name in requested if name not in searchable]
        if unknown:
            raise NotAFieldError(model_key, unknown, 'search in', searchable)
        return list(dict.fromkeys(requested))

    def _parse_search_fields(self, request, model_key: str, ModelCls) -> List[str]:
        raw = request.query_params.get("search_fields")
        return self._validate_search_fields(model_key, ModelCls, raw)

    def _resolve_saved_search(self, request, model_key: str) -> Optional[Dict[str, Any]]:
        """A stored search is a Report record with purpose 'search-stored'.

        Without that filter this matched any report on the model, so asking for
        a saved search could return a print form.

        A search belongs to no person (Bill, 2026-10-28); role_required, when set, says
        which role it is shared with.
        """
        search_id = request.query_params.get("saved_search_id") or request.query_params.get("search_id")
        search_name = request.query_params.get("saved_search") or request.query_params.get("saved_search_name")

        if not search_id and not search_name:
            return None

        from apps.core.models.report import Report
        from apps.core.services.report_registry import REPORT_PURPOSE_SEARCH

        qs = Report.objects.filter(
            is_active=True,
            target_model=model_key,
            purpose=REPORT_PURPOSE_SEARCH,
        )

        if search_id:
            if not str(search_id).isdigit():
                raise ValueError("saved_search_id must be numeric")
            qs = qs.filter(pk=int(search_id))
        elif search_name:
            qs = qs.filter(name=search_name)

        report = qs.order_by("-dt_modified").first()
        if not report:
            raise LookupError("saved search not found")

        data = report.config if isinstance(report.config, dict) else {}
        user = getattr(request, "user", None)
        required_role = str(report.role_required or "").strip().lower()
        user_role = str(getattr(user, "role", "") or "").strip().lower()
        role_open = required_role in {"", "all", "*"}
        if not role_open and not access.is_admin(Actor.from_request(request)) and user_role != required_role:
            raise PermissionError("saved search is not shared with your role")

        return {
            "id": report.id,
            "name": report.name,
            "role": report.role_required,
            "data": data,
            "source": "report",
        }

    def _parse_search(self, request, model_key: str, ModelCls) -> Optional[str]:
        """
        Get search query from 'q', 'search', or 'keyword' parameter.
        
        Returns search string or None if not provided.
        """
        search_query = (
            request.query_params.get('q')
            or request.query_params.get('search')
            or request.query_params.get('keyword')
            or ''
        ).strip()
        return search_query if search_query else None

    def _apply_search(
        self,
        qs,
        search_query: str,
        model_key: str,
        ModelCls,
        criteria,
        search_fields_override: Optional[List[str]] = None,
    ) -> Any:
        """
        Apply fragment-based search across configured search fields.

        Supports comma-separated fragments with AND logic:
        - Default: ``istartswith`` (prefix match, indexable)
        - ``@`` prefix: ``icontains`` (substring match)
        - ``refs.keywords`` always searched with ``icontains``

        Uses registry config to determine which fields are searchable.
        Falls back to common fields if not configured. The model's own search fields, and its
        keywords, are searched only where the caller may view them (``criteria``): a word found
        in a field the caller cannot read would say what that field holds.
        """
        if not search_query:
            return qs

        from common.search_utils import build_fragment_query

        search_fields = list(search_fields_override or [])

        # Get search fields from registry config
        if not search_fields:
            config = get_registry_config(model_key)
            search_fields = list(config.search_fields) if config and config.search_fields else []

        # Fallback to common searchable fields
        if not search_fields:
            fallback_fields = []
            for f in ModelCls._meta.get_fields():
                if hasattr(f, 'get_internal_type'):
                    ftype = f.get_internal_type()
                    if ftype in {'CharField', 'TextField', 'EmailField', 'URLField', 'SlugField'}:
                        fallback_fields.append(f.name)
                    elif f.name in {'name', 'title', 'email', 'code', 'reference', 'description'}:
                        fallback_fields.append(f.name)
            search_fields = fallback_fields[:10]

        if not search_fields_override:      # the caller's own were judged, and refused by name
            search_fields = [f for f in search_fields
                             if self._may_choose_by(model_key, ModelCls, f, criteria)]
        keywords = self._may_choose_by(model_key, ModelCls, 'refs.keywords', criteria)
        if not search_fields and not keywords:
            return qs.none()                # nothing this caller may read holds the word

        try:
            return build_fragment_query(
                qs, search_query, search_fields, ModelCls,
                include_refs_keywords=keywords,
            )
        except Exception as exc:
            # The unsearched list was the answer here: every row, as if each held the word.
            logger.exception("[wcapi] keyword search failed on %s", model_key)
            raise SearchFailedError(
                f"{model_key}: the search could not be run as typed. Try plainer words, or "
                f"filter on a column.") from exc

    def _apply_filters(self, qs, filters: Dict[str, Any], model_key: str) -> Any:
        """The queryset with every filter applied: equality and lookups, `__ne`, and `exclude__`.

        One the database cannot apply is refused by name (RefusedFilterError), never skipped.
        """
        from apps.core.services.dashboard.held_counts import COUNTED, LIST_WORD, counted
        from apps.transactions.services.validate_status import OPEN_WORD, open_documents
        for key, value in filters.items():
            if key == LIST_WORD:
                if value not in COUNTED:
                    raise RefusedFilterError(model_key, key, value, ValueError(f'one of: {", ".join(COUNTED)}'))
                qs = counted(qs, qs.model._meta.model_name, value)
                continue
            if key == OPEN_WORD:
                if str(value).lower() != 'true':
                    raise RefusedFilterError(model_key, key, value, ValueError('the only value is true'))
                qs = qs.filter(open_documents(qs.model._meta.model_name))
                continue
            path, leave_out = key, key.startswith(EXCLUDE)
            if leave_out:
                path = path[len(EXCLUDE):]
            if path.endswith('__ne'):
                path, leave_out = path[:-len('__ne')], not leave_out
            try:
                if leave_out:      # by id: a record without the value is kept, in an envelope too
                    matched = qs.model._base_manager.filter(**{path: value})
                    qs = qs.exclude(pk__in=matched.values('pk'))
                else:
                    qs = qs.filter(**{path: value})
            except (FieldError, ValidationError, ValueError, TypeError) as e:
                raise RefusedFilterError(model_key, key, value, e) from e
        return qs

    def _parse_pagination(self, request, defaults: Optional[Dict[str, Any]] = None) -> tuple[int, int]:
        """
        Parse pagination parameters (limit/offset or page/page_size).
        
        Returns (limit, offset) tuple.
        
        Supports:
        - limit + offset: ?limit=50&offset=100
        - page + page_size: ?page=2&page_size=50 (page is 1-indexed)
        """
        # Check for page-based pagination first
        defaults = defaults or {}

        page = request.query_params.get('page')
        page_size = request.query_params.get('page_size')
        if not page and defaults.get('page') is not None:
            page = str(defaults.get('page'))
        if not page_size and defaults.get('page_size') is not None:
            page_size = str(defaults.get('page_size'))
        
        if page and page_size:
            try:
                page_num = max(1, int(page))
                size = min(int(page_size), 1000)  # Max 1000 per page
                size = max(1, size)
                offset = (page_num - 1) * size
                return size, offset
            except (ValueError, TypeError):
                pass
        
        # Fall back to limit + offset
        limit = request.query_params.get('limit')
        offset = request.query_params.get('offset')
        if limit is None:
            limit = str(defaults.get('limit', '500'))
        if offset is None:
            offset = str(defaults.get('offset', '0'))
        
        try:
            limit_int = min(int(limit), 1000)  # Max 1000 records
            limit_int = max(1, limit_int)
            offset_int = max(0, int(offset))
            return limit_int, offset_int
        except (ValueError, TypeError):
            return 500, 0

    def _validate_ordering(self, ordering: str, model_key: str, ModelCls) -> Optional[list]:
        """The fields of a comma-separated ordering; one the model has no column for is refused."""
        ordering_map = {
            'created_at': 'dt_created',
            'updated_at': 'dt_modified',
        }
        fields = []
        for f in ordering.split(','):
            f = f.strip()
            if not f:
                continue
            sign = '-' if f.startswith('-') else ''
            fields.append(sign + ordering_map.get(f.lstrip('-'), f.lstrip('-')))
        known = list_order.valid(fields, ModelCls)
        unknown = [f.lstrip('-') for f in fields if f not in known]
        if unknown:
            columns = {n for c in ModelCls._meta.concrete_fields for n in (c.name, c.attname)}
            raise NotAFieldError(model_key, unknown, 'order by', columns)
        return known or None

    def _parse_ordering(self, request, model_key: str, ModelCls) -> Optional[list]:
        """
        Parse and validate ordering parameter.
        
        Supports: ?ordering=field_name or ?ordering=-field_name or ?order_by=...
        
        Returns the validated fields, or None.
        """
        ordering = request.query_params.get('ordering') or request.query_params.get('order_by')
        if not ordering:
            return None

        return self._validate_ordering(ordering, model_key, ModelCls)

    def _handle(
        self,
        model_key: str,
        record_id: Optional[Any],
        fields: Optional[List[str]],
        request,
    ) -> Response:
        """Main handler for GET requests with full filtering/search/pagination support."""

        # Special-case dashboard model: aggregate a concise snapshot from commonly-used models
        if model_key in {"dashboard", "dash", "home"}:
            return self._dashboard_snapshot(request)
        
        if not resolve(model_key):
                return api_response(
                success=False,
                status_code=status.HTTP_400_BAD_REQUEST,
                message="invalid model",
                error={"code": "invalid_model", "details": model_key},
            )

        # Single record retrieval — get_item reads through visible_queryset, so a record
        # this user may not see answers exactly like one that does not exist.
        if record_id is not None:
            obj = services.get_item(model_key, request=request, id=record_id)
            if not obj:
                # One of the company's own that nobody has published yet is said to its people (access.not_published_yet).
                waiting = services.unseen(Actor.from_request(request), model_key, record_id)
                answer = {"model_name": model_key, "record": None}
                if waiting.code == 'not_published':
                    answer["not_published"] = waiting.message
                return api_response(data=answer, status_code=status.HTTP_200_OK)

            allow = None
            logger = logging.getLogger(__name__)
            field_names: Set[str] = set()
            try:
                refs = getattr(obj, 'refs', {}) or {}
                email_bucket = refs.get('links', {}).get('email') if isinstance(refs.get('links', {}), dict) else None
                if email_bucket:
                    logger.info("WCAPIGetView: id=%s has %d denorm email links", getattr(obj, 'pk', None), len(email_bucket))
                try:
                    from apps.core.models import Contact as _Contact
                    db_refs = _Contact.objects.filter(pk=getattr(obj, 'pk', None)).values_list('refs', flat=True).first()
                    if isinstance(db_refs, dict) and db_refs.get('links', {}).get('email'):
                        logger.info("WCAPIGetView: id=%s DB has %d denorm email links", getattr(obj, 'pk', None), len(db_refs.get('links', {}).get('email')))
                except Exception:
                    pass
            except Exception:
                pass

            try:
                field_names = {f.name for f in obj._meta.get_fields()}
            except Exception:
                field_names = set()

            payload = services.to_dict(obj, allow=allow)
            try:
                from common.refs.contact_refs import normalize_refs_for_response
                payload["refs"] = normalize_refs_for_response(payload.get("refs"))
            except Exception:
                pass
            
            # An org's contacts are the contacts whose link points at it — served, never stored.
            from apps.orgs.services.contact_linking import contact_role, served_contact_links
            if contact_role(obj) and isinstance(payload.get("refs"), dict):
                payload["refs"].setdefault("links", {})["contact"] = served_contact_links(obj)

            # For contact records, include communications via FK relationship
            if model_key == 'contact':
                try:
                    from apps.communications.models import Email, Phone, Address, Domain
                    
                    # Fetch communications linked via FK
                    emails_qs = Email.objects.filter(contact_id=obj.pk)
                    phones_qs = Phone.objects.filter(contact_id=obj.pk)
                    addresses_qs = Address.objects.filter(contact_id=obj.pk)
                    domains_qs = Domain.objects.filter(contact_id=obj.pk)
                    
                    # Serialize each to dict
                    communications = {
                        'emails': [services.to_dict(e) for e in emails_qs],
                        'phones': [services.to_dict(p) for p in phones_qs],
                        'addresses': [services.to_dict(a) for a in addresses_qs],
                        'domains': [services.to_dict(d) for d in domains_qs],
                    }
                    payload['communications'] = communications
                    logger.info(f"WCAPIGetView: contact {obj.pk} has {len(communications['emails'])} emails, {len(communications['phones'])} phones via FK")
                except Exception as comm_err:
                    logger.warning(f"WCAPIGetView: Failed to load communications for contact {obj.pk}: {comm_err}")
            
            if self._should_include_lines(model_key):
                payload["lines"] = self._collect_lines(obj, model_key, request)
                if "results" in payload and "results" not in field_names and isinstance(payload["results"], list):
                    payload.pop("results", None)
            else:
                if "results" in payload and "results" not in field_names and isinstance(payload["results"], list):
                    payload.pop("results", None)

            if self._normalize_model_key(model_key) == "action":
                payload["attachments"] = self._action_attachments_map(
                    [obj.pk], actor=Actor.from_request(request)).get(obj.pk, [])
            
            # Apply RBAC field filtering for single record
            if request.user and request.user.is_authenticated:
                payload = filter_response_data(Actor.from_request(request), model_key, payload)
                if self._normalize_model_key(model_key) == 'setting':
                    from apps.core.services.field_projection import filter_setting_layout
                    from apps.core.services.select_lists import served
                    payload = served(Actor.from_request(request), filter_setting_layout(Actor.from_request(request), payload))

            if hasattr(obj, "parent_model") and hasattr(obj, "parent_id"):
                # A document's parent: its value and what is left on it, labelled as the
                # parent's on the child's Financials (Bill, 2026-11-08). Served, never stored.
                from apps.transactions.services.parent_summary import parent_summary
                payload["parent_summary"] = parent_summary(obj, Actor.from_request(request))
            if self._normalize_model_key(model_key) == 'invoice':
                # Once it is journalized its margin is worked from the ledger's cost (Q918). Served, never stored.
                from apps.accounts.services.posted_cost import posted_cost_for
                payload.update(posted_cost_for(Actor.from_request(request), obj))
            from apps.transactions.services.browser_totals import TOTALS_MODELS, calc_context
            # Beside the record, not on it: may this person edit it (save.may_edit), and what its own state
            # locks (journal_lock.py), which the form shows as not enterable.
            from apps.core.services.save import may_checklist, may_edit
            from apps.core.views.field_rules_view import locked_fields_for
            editable = may_edit(Actor.from_request(request), obj, self._normalize_model_key(model_key))
            if editable and self._normalize_model_key(model_key) in TOTALS_MODELS:
                # What the browser's totals engine reads from outside the document (readme 107): tax
                # policy, shipping services, the customer's exemption. For whoever may edit it, whose
                # screen works out the unsaved totals; a reader has the stored ones (S2-005). Served,
                # never stored.
                payload["calc_context"] = calc_context(obj)
            # A journalized document's form is closed; these are the words that say why and how it is corrected
            # (reversal.how_reversed: a credit memo for an invoice), the same its refusals give.
            from apps.transactions.services.reversal import KINDS, how_reversed
            return api_response(data={"model_name": model_key, "record": payload, "locked": locked_fields_for(obj),
                                      "how_reversed": how_reversed(obj) if self._normalize_model_key(model_key) in KINDS else None,
                                      "may_edit": editable,
                                      "may_checklist": may_checklist(Actor.from_request(request), obj, self._normalize_model_key(model_key))},
                                status_code=status.HTTP_200_OK)

        # List retrieval with filters, search, and pagination. visible_queryset applies the
        # role filter (RBAC query scoping, readmes/wcapi-query-scoping.md): an external user
        # sees only rows belonging to their org(s).
        actor = Actor.from_request(request)
        ModelCls, qs = services.visible_queryset(model_key, actor=actor)
        # What this caller may choose rows by: their view list and their own scope's fields.
        criteria = criteria_paths(actor, model_key)

        saved_search = None
        try:
            saved_search = self._resolve_saved_search(request, model_key)
        except LookupError as e:
            return api_response(
                success=False,
                status_code=status.HTTP_404_NOT_FOUND,
                message=str(e),
                error={"code": "saved_search_not_found"},
            )
        except PermissionError as e:
            return api_response(
                success=False,
                status_code=status.HTTP_403_FORBIDDEN,
                message=str(e),
                error={"code": "saved_search_forbidden"},
            )
        except ValueError as e:
            return api_response(
                success=False,
                status_code=status.HTTP_400_BAD_REQUEST,
                message=str(e),
                error={"code": "invalid_saved_search"},
            )

        saved_data = saved_search.get("data") if isinstance(saved_search, dict) else {}
        if not isinstance(saved_data, dict):
            saved_data = {}

        request_keyword = self._saved_request_keyword(request, saved_data)
        relative_filters = self._resolve_relative_period(saved_data.get("relative_period"))

        search_query = self._parse_search(request, model_key, ModelCls)
        if not search_query and request_keyword:
            search_query = request_keyword
        if not search_query and isinstance(saved_data.get("keyword"), str):
            candidate = str(saved_data.get("keyword") or "").strip()
            if candidate:
                search_query = candidate

        # Everything the rows are chosen and ordered by is read and judged before any of it is
        # applied: the caller's own criteria and a saved search's alike.
        try:
            saved_request_filters, consumed_filter_params = self._saved_request_filters(
                request, saved_data, ModelCls, model_key, criteria)
            period = saved_data.get("relative_period")
            if relative_filters and isinstance(period, dict):
                self._viewable_or_refuse(model_key, ModelCls, [str(period.get("field") or "").strip()],
                                         criteria, 'filter on')

            request_search_fields = self._parse_search_fields(request, model_key, ModelCls)
            saved_search_fields = self._validate_search_fields(model_key, ModelCls, saved_data.get("search_fields"))
            effective_search_fields = request_search_fields or saved_search_fields
            self._viewable_or_refuse(model_key, ModelCls, effective_search_fields, criteria, 'search in')

            # What was asked, else config.orderby, else sequence, else newest (services/list_order).
            ordering = self._parse_ordering(request, model_key, ModelCls)
            if not ordering and isinstance(saved_data.get("ordering"), str):
                ordering = self._validate_ordering(saved_data.get("ordering"), model_key, ModelCls)
            self._viewable_or_refuse(model_key, ModelCls, ordering or [], criteria, 'order by')

            # The saved search's own parameters (its keyword and request filters) are not fields.
            keyword_param = saved_data.get("request_keyword")
            reserved = consumed_filter_params | ({keyword_param} if isinstance(keyword_param, str) else set())
            filters = self._parse_filters(request.query_params, model_key, ModelCls, criteria,
                                          reserved_keys=reserved)
            saved = saved_data.get("filters")
            saved_filters = (self._parse_filters(saved, model_key, ModelCls, criteria)
                             if isinstance(saved, dict) else {})
        except NotViewableError as e:
            return api_response(
                success=False,
                status_code=status.HTTP_400_BAD_REQUEST,
                message=str(e),
                error={"code": "field_not_viewable",
                       "details": {"model_name": model_key, "fields": e.keys}},
            )
        except NotAFieldError as e:
            return api_response(
                success=False,
                status_code=status.HTTP_400_BAD_REQUEST,
                message=str(e),
                error={"code": "not_a_field",
                       "details": {"model_name": model_key, "fields": e.keys}},
            )
        except UnknownFilterError as e:
            # Alice tracks rejected filters and recommends the fix; repeats escalate
            # to WC_HQ, then to Bill (apps/ai_assistant/services/filter_coach.py).
            from apps.ai_assistant.services.filter_coach import observe_unknown_filter
            observe_unknown_filter(
                model_key, e.keys, e.hints,
                caller=request.META.get('HTTP_REFERER', '') or request.path,
                contact_id=getattr(getattr(request, 'user', None), 'pk', None),
            )
            return api_response(
                success=False,
                status_code=status.HTTP_400_BAD_REQUEST,
                message=str(e),
                error={"code": "unknown_filter",
                       "details": {"model_name": model_key, "fields": e.keys}},
            )

        # Search first (before filters for better performance with indexes)
        if search_query:
            try:
                qs = self._apply_search(
                    qs,
                    search_query,
                    model_key,
                    ModelCls,
                    criteria,
                    search_fields_override=effective_search_fields,
                )
            except SearchFailedError as e:
                return api_response(
                    success=False,
                    status_code=status.HTTP_400_BAD_REQUEST,
                    message=str(e),
                    error={"code": "search_failed", "details": {"model_name": model_key}},
                )

        explicit_filter_keys = set(filters.keys())
        for key, value in saved_filters.items():
            filters.setdefault(key, value)
        for key, value in relative_filters.items():
            filters.setdefault(key, value)
        for key, value in saved_request_filters.items():
            if key not in explicit_filter_keys:
                filters[key] = value
        try:
            qs = self._apply_filters(qs, filters, model_key)
        except RefusedFilterError as e:
            return api_response(
                success=False,
                status_code=status.HTTP_400_BAD_REQUEST,
                message=str(e),
                error={"code": "refused_filter",
                       "details": {"model_name": model_key, "fields": [e.key]}},
            )
        
        # Get total count before pagination
        total_count = qs.count()
        
        # The order that was judged above.
        qs = qs.order_by(*list_order.order(model_key, ModelCls, ordering))
        
        # Parse pagination
        pagination_defaults: Dict[str, Any] = {}
        if isinstance(saved_data.get("pagination"), dict):
            pagination_defaults.update(saved_data.get("pagination") or {})
        for key in ("limit", "offset", "page", "page_size"):
            if saved_data.get(key) is not None and key not in pagination_defaults:
                pagination_defaults[key] = saved_data.get(key)

        limit, offset = self._parse_pagination(request, defaults=pagination_defaults)
        
        # Apply pagination
        qs_paginated = qs[offset:offset + limit]
        items = list(qs_paginated)
        
        # Serialize results
        allow = None
        results = []
        for obj in items:
            payload = services.to_dict(obj, allow=allow)
            try:
                from common.refs.contact_refs import normalize_refs_for_response
                payload["refs"] = normalize_refs_for_response(payload.get("refs"))
            except Exception:
                pass
            # Apply RBAC field filtering
            if request.user and request.user.is_authenticated:
                payload = filter_response_data(Actor.from_request(request), model_key, payload)
                # Filter setting layout columns to role-allowed fields
                if self._normalize_model_key(model_key) == 'setting':
                    from apps.core.services.field_projection import filter_setting_layout
                    from apps.core.services.select_lists import served
                    payload = served(Actor.from_request(request), filter_setting_layout(Actor.from_request(request), payload))
            results.append(payload)

        # Calculated fields (config.calculated): the server works them out for this page.
        from apps.core.services import calculated
        calc = calculated.values(model_key, ModelCls, [p.get("id") for p in results if p.get("id") is not None],
                                 actor=Actor.from_request(request))
        for payload in results:
            payload.update(calc.get(payload.get("id"), {}))

        if self._normalize_model_key(model_key) == "action":
            action_ids = [obj.pk for obj in items if isinstance(getattr(obj, "pk", None), int)]
            attachment_map = self._action_attachments_map(action_ids, actor=Actor.from_request(request))
            for payload in results:
                action_id = payload.get("id")
                if isinstance(action_id, int):
                    payload["attachments"] = attachment_map.get(action_id, [])
        
        # Build response with pagination metadata
        page_number = (offset // limit) + 1 if limit > 0 else 1
        total_pages = (total_count + limit - 1) // limit if limit > 0 else 1
        
        response_data = {
            "model_name": model_key,
            "results": results,
            "count": len(results),
            "total": total_count,
            "limit": limit,
            "offset": offset,
            "page": page_number,
            "total_pages": total_pages,
            "has_next": offset + limit < total_count,
            "has_previous": offset > 0,
        }
        
        # Include query parameters echo for debugging
        if request.query_params:
            response_data["query"] = {
                "search": search_query,
                "search_fields": effective_search_fields,
                "filters": filters,
                "ordering": ordering,
                "pagination": {"limit": limit, "offset": offset},
                "saved_search": {
                    "id": saved_search.get("id") if saved_search else None,
                    "name": saved_search.get("name") if saved_search else None,
                    "role": saved_search.get("role") if saved_search else None,
                },
                "request_keyword": request_keyword,
            }
        
        return api_response(data=response_data, status_code=status.HTTP_200_OK)

    def _dashboard_snapshot(self, request) -> Response:
        def safe_count(model_key: str, filters: Optional[Dict[str, Any]] = None) -> Optional[int]:
            try:
                ModelCls, qs = services.visible_queryset(model_key, actor=Actor.from_request(request))
                if filters:
                    qs = qs.filter(**filters)
                return qs.count()
            except Exception:
                return None

        def safe_recent(model_key: str, limit: int = 5) -> List[Dict[str, Any]]:
            try:
                ModelCls, qs = services.visible_queryset(model_key, actor=Actor.from_request(request))
            except Exception:
                return []

            # Exclude status 'on hold' for actions
            if model_key == "action":
                qs = qs.exclude(status="on hold")

            try:
                qs = qs.order_by("-dt_created")
            except Exception:
                try:
                    qs = qs.order_by("-id")
                except Exception:
                    pass

            items = list(qs[:limit])
            results: List[Dict[str, Any]] = []
            for obj in items:
                try:
                    allow = None
                    payload = services.to_dict(obj, allow=allow)
                except Exception:
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}

                title = payload.get("name") or payload.get("title") or payload.get("code") or payload.get("reference")
                if not title:
                    ident = payload.get("id") or getattr(obj, "pk", None)
                    title = f"{model_key} #{ident}" if ident else model_key

                meta = payload.get("status") or payload.get("state") or payload.get("owner") or payload.get("assigned_to")
                detail = payload.get("description") or payload.get("note") or payload.get("summary")
                when = payload.get("dt_created") or payload.get("created_at") or payload.get("dt_modified")

                results.append(
                    {
                        "title": title,
                        "meta": meta or "",
                        "detail": detail or "",
                        "time": when,
                        "severity": payload.get("priority") or payload.get("severity"),
                        "owner": payload.get("owner") or payload.get("assigned_to"),
                    }
                )
            return results

        stats = []
        for label, model_key, filters in [
            ("Orders", "order", None),
            ("Invoices", "invoice", None),
            ("Quotes", "quote", None),
            ("Contacts", "contact", None),
        ]:
            count_val = safe_count(model_key, filters)
            if count_val is not None:
                stats.append({"label": label, "value": count_val})

        # Activities: prefer transactional signals first
        activities = safe_recent("order", limit=5) or safe_recent("quote", limit=5) or []

        # Notifications: reuse activities but keep lightweight; can be swapped to a dedicated model if available
        notifications = safe_recent("communication", limit=5) or safe_recent("support_ticket", limit=5) or activities[:5]

        # Actions: attempt to surface tasks/assignments
        actions = safe_recent("action", limit=5) or safe_recent("task", limit=5)

        # Quick shortcuts: synthesize from available models
        shortcuts = []
        for label, to in [
            ("Create Order", "/orders/create"),
            ("New Quote", "/quotes/create"),
            ("Add Contact", "/contacts/create"),
            ("Open Tasks", "/tasks"),
        ]:
            shortcuts.append({"label": label, "to": to})

        payload = {
            "stats": stats,
            "notifications": notifications,
            "activities": activities,
            "actions": actions,
            "shortcuts": shortcuts,
            "pulse": {
                "orders": stats[0]["value"] if len(stats) > 0 else 0,
                "invoices": stats[1]["value"] if len(stats) > 1 else 0,
            },
        }

        return api_response(data=payload, status_code=status.HTTP_200_OK)

    def get(self, request, **kwargs):
        model_key = request.query_params.get("model_name")
        if not model_key:
            return Response(
                {"detail": "model_name parameter is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )

        # Extract record_id from query params or request body
        record_id = request.query_params.get("id")
        if record_id is None:
            # Check request body for id field
            try:
                if request.content_type and 'application/json' in request.content_type:
                    import json
                    body_data = json.loads(request.body.decode('utf-8'))
                    record_id = body_data.get('id')
                    if record_id is None and 'data' in body_data:
                        record_id = body_data['data'].get('id')
            except (json.JSONDecodeError, UnicodeDecodeError, KeyError):
                pass

        if not (request.user and request.user.is_authenticated):
            return self._public(request, model_key, record_id)
        return self._handle(model_key, record_id, None, request)


class ModelNameListView(APIView):
    """The model names the caller's role may view, and no others: a role with no view on a
    model is not told the model exists (w1 review, check 6)."""

    http_method_names = ["get", "options", "head"]

    def get(self, request, **kwargs):
        from apps.core.constants.model_registry import MODEL_REGISTRY, SETTING_SECTIONS
        from apps.core.permissions import IsEmployee
        from apps.core.services.role_filter import get_allowed_fields
        from apps.core.views.view_query import views_to_offer
        actor = Actor.from_request(request)
        # Registry keys are the canonical names used in URLs and wcapi. Each model's app
        # (apps.<app>.models…) and kind: the parades group and filter by app.
        models = [{"name": k, "app": m.model.split('.')[1], "kind": m.kind, "label": m.plural}
                  for k, m in sorted(MODEL_REGISTRY.items())
                  if k not in SETTING_SECTIONS and get_allowed_fields(actor, k, mode="view")]
        # The database views a list can open, for the people /wcapi/_view/ answers.
        views = views_to_offer() if IsEmployee().has_permission(request, self) else {}
        model_names = [m["name"] for m in models]
        return Response({
            "status": "success",
            "code": 200,
            "message": "OK",
            "data": {"model_names": model_names, "models": models, "count": len(model_names), "views": views}
        }, status=status.HTTP_200_OK)


class SearchPresetListView(APIView):
    """List the role-visible saved searches (Report purpose search-stored) for a model."""

    http_method_names = ["get", "options", "head"]


    def get(self, request, **kwargs):
        model_key = (request.query_params.get("model_name") or "").strip().lower()
        if not model_key:
            return api_response(
                success=False,
                status_code=status.HTTP_400_BAD_REQUEST,
                message="model_name parameter is required",
                error={"code": "missing_model_name"},
            )

        user = getattr(request, "user", None)
        is_admin = access.is_admin(Actor.from_request(request))
        user_role = str(getattr(user, "role", "") or "").strip()

        presets = []

        from apps.core.models.report import Report
        from apps.core.services.report_registry import REPORT_PURPOSE_SEARCH

        rpt_qs = Report.objects.filter(
            is_active=True,
            target_model=model_key,
            purpose=REPORT_PURPOSE_SEARCH,
        )
        if not is_admin:
            rpt_qs = rpt_qs.filter(
                Q(role_required__isnull=True)
                | Q(role_required="")
                | Q(role_required="*")
                | Q(role_required__iexact="all")
                | (Q(role_required__iexact=user_role) if user_role else Q())
            )

        for report in rpt_qs.order_by("sort_order", "name"):
            payload = report.config if isinstance(report.config, dict) else {}
            presets.append(
                {
                    "id": report.id,
                    "name": report.name,
                    "role": report.role_required,
                    "model_name": report.target_model,
                    "source": "report",
                    "output_type": report.output_type,
                    "category": report.category,
                    "keyword": payload.get("keyword"),
                    "search_fields": payload.get("search_fields"),
                    "filters": payload.get("filters"),
                    "ordering": payload.get("ordering"),
                    "pagination": payload.get("pagination"),
                    "request_keyword": payload.get("request_keyword"),
                    "request_filters": payload.get("request_filters"),
                    "relative_period": payload.get("relative_period"),
                    "rules": payload.get("rules"),
                    "dt_modified": getattr(report, "dt_modified", None),
                }
            )

        return api_response(
            data={
                "results": presets,
                "count": len(presets),
                "model_name": model_key,
            },
            status_code=status.HTTP_200_OK,
        )


class ModelDetailView(APIView):
    """Get model details including fields."""

    http_method_names = ["get", "options", "head"]

    def get(self, request, **kwargs):
        from apps.core.utils.registry import resolve
        model_key = request.query_params.get("model_name")
        if not model_key:
            return Response({"detail": "model_name required"}, status=status.HTTP_400_BAD_REQUEST)

        ModelCls = resolve(model_key)
        if not ModelCls:
            return Response({"detail": "invalid model"}, status=status.HTTP_400_BAD_REQUEST)

        from apps.core.services.definition import period_field as _period_field
        # The columns the caller's role may view, not the model's (D1-05): a column is named
        # when the role's view list names it or a leaf inside it. A role with no view list on
        # the model gets no names.
        from apps.core.services.door import Actor
        from apps.core.services.field_projection import _reachable
        from apps.core.services.role_filter import get_allowed_fields
        actor = Actor.from_request(request)
        allowed = set(get_allowed_fields(actor, model_key, mode="view"))
        fields = []
        for f in ModelCls._meta.fields:
            if _reachable(f.name, allowed) or _reachable(f.attname, allowed):
                fields.append({"name": f.name, "type": f.__class__.__name__})
        # Calculated fields (config.calculated) are columns a list can name like any other,
        # for a role that may see what they are worked out from.
        from apps.core.services import calculated
        for name, spec in calculated.defined(model_key).items():
            if calculated.problem(ModelCls, name, spec) is None and calculated._may_see(actor, ModelCls, spec):
                fields.append({"name": name, "type": "Calculated", "calculated": spec})

        return Response(
            {
                "status": "success",
                "code": 200,
                "message": "OK",
                "data": {
                    "model": {
                        "model_name": model_key,
                        "fields": fields,
                        # Computed values a list is filtered by, each on the column it is
                        # (_parse_filters); under any other computed column no filter is offered.
                        "filters_as": {name: column
                                       for name, column in (getattr(ModelCls, 'COMPUTED_COLUMN', None) or {}).items()
                                       if _reachable(column, allowed)},
                        # What a list's From/To filters: the definition's config.period_field.
                        "period_field": _period_field(model_key),
                    }
                }
            },
            status=status.HTTP_200_OK,
        )

