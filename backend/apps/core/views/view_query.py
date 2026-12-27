"""
ViewQueryView — query PostgreSQL VIEWs directly for DataBrowser display.

Registered VIEWs are defined in the 'wc-views' Setting.
Returns paginated results with standard sort/filter support.
Read-only — all writes go through the source model.
"""
import json
import logging
from django.db import DataError, connection
from apps.core.permissions import IsEmployee
from rest_framework.response import Response
from rest_framework.views import APIView
from common.api_responses import api_response

logger = logging.getLogger('console')

# Safe sort/filter characters — prevent SQL injection
SAFE_FIELD = set('abcdefghijklmnopqrstuvwxyz_0123456789')


def _safe_field(name: str) -> bool:
    """Only allow lowercase alphanumeric + underscore field names."""
    return bool(name) and all(c in SAFE_FIELD for c in name)


#: The comparisons a view's filter may name, and their SQL; `in` and `icontains` are their own.
COMPARE = {'exact': '=', 'gt': '>', 'lt': '<', 'gte': '>=', 'lte': '<='}


def _filter_clause(key: str, value: str, columns: list[str]) -> tuple[str, list] | None:
    """(SQL, parameters) for column=value or column__comparison=value; with exclude__ in front, the
    rows it does not match. None when the view has no such column or comparison."""
    leave_out = key.startswith('exclude__')
    field, _, op = key.removeprefix('exclude__').partition('__')
    if not _safe_field(field) or field not in columns:
        return None
    op = op or 'exact'
    if op in COMPARE:
        sql, params = f'{field} {COMPARE[op]} %s', [value]
    elif op == 'in':
        params = value.split(',')
        sql = f"{field} IN ({','.join(['%s'] * len(params))})"
    elif op == 'icontains':
        text = value.replace('\\', '\\\\').replace('%', r'\%').replace('_', r'\_')
        sql, params = f'CAST({field} AS TEXT) ILIKE %s', [f'%{text}%']
    else:
        return None
    return (f'({sql}) IS NOT TRUE' if leave_out else sql), params


def _registered_views() -> dict:
    """The VIEW definitions of the wc-views Setting, by name."""
    from apps.core.models import Setting
    s = Setting.objects.filter(ida='wc-views', is_active=True).first()
    return (s.config.get('views') or {}) if s and isinstance(s.config, dict) else {}


def views_to_offer() -> dict:
    """The registered views this database has, by name: one that was never made opens nothing."""
    return {name: config for name, config in _registered_views().items() if _get_view_columns(name)}


def _get_view_columns(view_name: str) -> list[str]:
    """Get column names from the VIEW via information_schema."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = %s ORDER BY ordinal_position",
            [view_name]
        )
        return [row[0] for row in cursor.fetchall()]


class ViewQueryView(APIView):
    """Query a registered PostgreSQL VIEW with pagination, sort, filter.

    Employees only (security audit M10, 2026-11-29): a view's rows carry no role field list and
    no row scope, so this is an all-customer read; any login reached it before.
    """
    permission_classes = [IsEmployee]

    def get(self, request):
        view_name = request.query_params.get('view', '').strip().lower()
        if not view_name or not _safe_field(view_name):
            return api_response(error={'code': 'invalid_view', 'details': 'Missing or invalid view name'}, status_code=400)

        # Check registry
        config = _registered_views().get(view_name)
        if not config:
            return api_response(error={'code': 'unknown_view', 'details': f'View "{view_name}" not registered in wc-views'}, status_code=404)

        # Get actual columns from the VIEW
        try:
            columns = _get_view_columns(view_name)
        except Exception as e:
            return api_response(error={'code': 'view_error', 'details': str(e)}, status_code=500)

        if not columns:
            return api_response(error={'code': 'view_error', 'details': f'View "{view_name}" has no columns or does not exist'}, status_code=404)

        # Pagination
        limit = min(int(request.query_params.get('limit', 200)), 1000)
        offset = int(request.query_params.get('offset', 0))

        # Sort
        sort_field = request.query_params.get('sort', config.get('default_sort', 'id'))
        sort_dir = request.query_params.get('dir', 'asc').upper()
        if sort_dir not in ('ASC', 'DESC'):
            sort_dir = 'ASC'
        if not _safe_field(sort_field) or sort_field not in columns:
            sort_field = 'id' if 'id' in columns else columns[0]

        # Search/keyword filter
        keyword = request.query_params.get('keyword', '').strip()

        # Build query
        where_clauses = []
        params = []

        if keyword:
            # Search across text columns
            text_cols = [c for c in columns if c in ('title', 'status', 'purpose', 'detail_text', 'source_model', 'icon')]
            if text_cols:
                or_parts = [f"CAST({c} AS TEXT) ILIKE %s" for c in text_cols]
                where_clauses.append(f"({' OR '.join(or_parts)})")
                params.extend([f'%{keyword}%'] * len(text_cols))

        # Every other parameter is a filter; one this view cannot apply is refused, never skipped.
        for key, val in request.query_params.items():
            if key in ('view', 'limit', 'offset', 'sort', 'dir', 'keyword', 'format'):
                continue
            clause = _filter_clause(key, val, columns)
            if clause is None:
                return api_response(
                    status_code=400,
                    message=f'{view_name}: no filter {key[:60]!r}. Its columns are {", ".join(columns)}; '
                            f'a comparison is written column__icontains (or {", ".join(sorted(COMPARE))}, in).',
                    error={'code': 'unknown_filter', 'details': {'view': view_name, 'fields': [key[:60]]}})
            where_clauses.append(clause[0])
            params.extend(clause[1])

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        # Count
        count_sql = f"SELECT COUNT(*) FROM {view_name} {where_sql}"
        # Data
        data_sql = f"SELECT * FROM {view_name} {where_sql} ORDER BY {sort_field} {sort_dir} LIMIT %s OFFSET %s"

        try:
            with connection.cursor() as cursor:
                cursor.execute(count_sql, params)
                total = cursor.fetchone()[0]

                cursor.execute(data_sql, params + [limit, offset])
                col_names = [desc[0] for desc in cursor.description]
                rows = [dict(zip(col_names, row)) for row in cursor.fetchall()]
        except DataError as e:
            return api_response(status_code=400, message=f'{view_name}: a filter cannot be applied. {e}',
                                error={'code': 'refused_filter', 'details': {'view': view_name}})
        except Exception as e:
            logger.error(f'[ViewQuery] Error querying {view_name}: {e}')
            return api_response(error={'code': 'query_error', 'details': str(e)}, status_code=500)

        return api_response(data={
            'results': rows,
            'count': len(rows),
            'total': total,
            'limit': limit,
            'offset': offset,
            'view': view_name,
            'columns': columns,
            'config': config,
        })
