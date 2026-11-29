"""
GL Export view — serves accounting program formatted downloads.

Called when user selects a GL Export report from the gl_journal report menu.

GET /wcapi/accounts/gl-export/?report=GL+Export+—+Generic+CSV&period=2026-08
GET /wcapi/accounts/gl-export/?report=GL+Export+—+QuickBooks+IIF&period=2026-08&division=10
"""
import logging

from django.http import HttpResponse
from rest_framework.views import APIView

from apps.core.permissions import IsAccountingRole

from common.api_responses import api_response

logger = logging.getLogger(__name__)


class GlExportView(APIView):
    """Serve a GL journal export in a specific accounting format."""

    permission_classes = [IsAccountingRole]   # the books leave with accounting only

    def get(self, request, *args, **kwargs):
        from apps.accounts.services.gl_export import gl_export, REPORT_NAME_MAP

        report_name = request.query_params.get('report', '').strip()
        period = request.query_params.get('period', '').strip()
        division = request.query_params.get('division', '').strip()

        if not report_name:
            return api_response(
                success=False, status_code=400,
                message="'report' query parameter is required",
                # The formats, from the one list (REPORT_NAME_MAP): the screen asks rather than copies.
                error={'code': 'missing_report', 'available': list(REPORT_NAME_MAP.keys())},
            )

        if not period:
            return api_response(
                success=False, status_code=400,
                message="'period' query parameter is required (YYYY-MM)",
                error={'code': 'missing_period'},
            )

        # Validate period format
        try:
            parts = period.split('-')
            if len(parts) != 2:
                raise ValueError
            year, month = int(parts[0]), int(parts[1])
            if not (2000 <= year <= 2099 and 1 <= month <= 12):
                raise ValueError
        except (ValueError, IndexError):
            return api_response(
                success=False, status_code=400,
                message="'period' must be YYYY-MM format (e.g. 2026-08)",
                error={'code': 'invalid_period'},
            )

        adapter = REPORT_NAME_MAP.get(report_name)
        if not adapter:
            return api_response(
                success=False, status_code=404,
                message=f"Unknown GL export format: {report_name}",
                error={'code': 'unknown_format', 'available': list(REPORT_NAME_MAP.keys())},
            )

        from apps.core.services import report_use
        report = report_use.report_named(report_name, 'gl_journal')
        asked = {'period': period, 'division': division}
        try:
            content, filename, content_type = gl_export(period, adapter, division)
        except Exception as e:
            logger.exception("GL export failed: %s / %s", report_name, period)
            report_use.record(report, request.user, output='export', model='gl_journal', filters=asked,
                              ok=False, reason=f'export failed: {type(e).__name__}', key=report_name)
            return api_response(
                success=False, status_code=500,
                message="GL export failed",
                error={'code': 'export_error'},
            )

        # The record of use (services/report_use.py): who exported which period.
        rows = content.count(b'\n' if isinstance(content, bytes) else '\n')
        report_use.record(report, request.user, output='export', model='gl_journal',
                          count=max(rows - 1, 0), filters=asked, key=report_name)

        response = HttpResponse(content, content_type=content_type)
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response
