"""
GL Export view — serves accounting program formatted downloads.

The file of one send of a closed period (accounts/services/period_send.py, _manage send_period). A send
holds the same entries however often it is downloaded; each download is kept on it.

GET /wcapi/reports/gl-export/?report=GL+Export+—+Generic+CSV&send=2061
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
        asked_send = request.query_params.get('send', '').strip()

        if not report_name:
            return api_response(
                success=False, status_code=400,
                message="'report' query parameter is required",
                # The formats, from the one list (REPORT_NAME_MAP): the screen asks rather than copies.
                error={'code': 'missing_report', 'available': list(REPORT_NAME_MAP.keys())},
            )

        from apps.accounts.services.period_send import all_sends, keep_download
        send = all_sends().filter(pk=int(asked_send)).first() if asked_send.isdigit() else None
        if send is None:
            return api_response(
                success=False, status_code=404 if asked_send else 400,
                message="'send' is the id of a send of a closed period. Send the period first (Close the books).",
                error={'code': 'unknown_send' if asked_send else 'missing_send'},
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
        asked = {'send': send.pk, 'period': send.config['end_date'], 'division': send.config['division']}
        try:
            content, filename, content_type = gl_export(send.pk, adapter)
        except Exception as e:
            logger.exception("GL export failed: %s / %s", report_name, send.pk)
            report_use.record(report, request.user, output='export', model='gl_journal', filters=asked,
                              ok=False, reason=f'export failed: {type(e).__name__}', key=report_name)
            return api_response(
                success=False, status_code=500,
                message="GL export failed",
                error={'code': 'export_error'},
            )

        # The record of use (services/report_use.py) and the send's own list: who took which file.
        keep_download(send.pk, adapter, getattr(request.user, 'email', '') or str(request.user.pk))
        report_use.record(report, request.user, output='export', model='gl_journal',
                          count=send.config['entries'], filters=asked, key=report_name)

        response = HttpResponse(content, content_type=content_type)
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response
