"""
PDF report download endpoint.

GET /wcapi/report/?report=Invoice&model=invoice&id=62
GET /wcapi/report/?report=Statement&model=customer&id=15
GET /wcapi/report/?report=Pick+/+Pull+Request&model=order&id=100&format=html
GET /wcapi/report/?report=Invoice&model=invoice&sample=true&format=html

Query params:
    report  — report name (matches reports.name)
    model   — model slug (e.g. invoice, order, customer)
    id      — optional record id for single-record reports
    format  — 'pdf' (default) or 'html'
    filters — optional JSON-encoded filter dict for list reports
    sample  — 'true' to use polished sample data instead of DB (parade onboarding)
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from django.http import HttpResponse
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from common.api_responses import api_response

logger = logging.getLogger(__name__)

SAMPLE_DATA_DIR = Path(__file__).resolve().parent.parent / "sample_data"


class ReportDownloadView(APIView):
    """Serve a rendered PDF (or HTML) for a named report."""

    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        report_name = request.query_params.get("report", "").strip()
        model_name = request.query_params.get("model", "").strip()
        record_id = request.query_params.get("id")
        # Do not send ?format=: DRF reads it as a renderer choice (URL_FORMAT_OVERRIDE) and answers
        # 404 before this view runs, so format=html cannot reach here (2026-11-29). Nothing sends
        # it today; the HTML output needs that parameter renamed or the override turned off.
        fmt = request.query_params.get("format", "pdf").strip().lower()
        filters_raw = request.query_params.get("filters")

        if not report_name:
            return api_response(
                success=False,
                status_code=400,
                message="'report' query parameter is required",
                error={"code": "missing_report"},
            )

        if not model_name:
            return api_response(
                success=False,
                status_code=400,
                message="'model' query parameter is required",
                error={"code": "missing_model"},
            )

        if record_id:
            try:
                record_id = int(record_id)
            except (ValueError, TypeError):
                return api_response(
                    success=False,
                    status_code=400,
                    message="'id' must be an integer",
                    error={"code": "invalid_id"},
                )

        filters = None
        if filters_raw:
            try:
                filters = json.loads(filters_raw)
            except json.JSONDecodeError:
                return api_response(
                    success=False,
                    status_code=400,
                    message="'filters' must be valid JSON",
                    error={"code": "invalid_filters"},
                )

        # Who may run it, on which record (services/report_access.py): the door decides.
        from apps.core.services import report_access, report_use as _ru
        from apps.core.services.door import Actor
        refused = report_access.refusal(Actor.from_request(request), _ru.report_named(report_name, model_name),
                                        model_name, record_id)
        if refused:
            code_status, code, message = refused
            return api_response(success=False, status_code=code_status, message=message, error={"code": code})

        # Load sample data if requested (parade onboarding)
        use_sample = request.query_params.get("sample", "").lower() == "true"
        sample_data = None
        if use_sample:
            # Primary: config.sample_data on the Report record itself
            from apps.core.models import Report as ReportModel
            report_obj = ReportModel.objects.filter(
                name=report_name, target_model=model_name,
                is_active=True, ).first()
            if report_obj and isinstance(report_obj.config, dict):
                sample_data = report_obj.config.get("sample_data")

            # Fallback: filesystem sample data files
            if not sample_data:
                sample_file = SAMPLE_DATA_DIR / f"{model_name}.json"
                if sample_file.exists():
                    sample_data = json.loads(sample_file.read_text())
                    sample_data.pop("_meta", None)

            if not sample_data:
                return api_response(
                    success=False, status_code=404,
                    message=f"No sample data for report: {report_name}",
                    error={"code": "no_sample_data"},
                )

        from apps.core.services import report_use
        try:
            from apps.core.services.render_report import ReportRefused, render_report
            from apps.core.views.wcapi import RefusedFilterError, UnknownFilterError
            result = render_report(
                report_name, model_name, record_id, filters, fmt,
                sample_data=sample_data, actor=Actor.from_request(request),
            )
        except ReportRefused as e:
            report_use.record(report_use.report_named(report_name, model_name), request.user,
                              output=fmt, model=model_name, ids=[], filters=filters, ok=False,
                              reason=f'field not viewable: {", ".join(e.fields)}', key=report_name)
            return api_response(success=False, status_code=403, message=str(e),
                                error={"code": "field_not_viewable", "fields": e.fields})
        except (UnknownFilterError, RefusedFilterError) as e:
            # A filter the list read would not take either: named, with the same coaching (400).
            report_use.record(report_use.report_named(report_name, model_name), request.user,
                              output=fmt, model=model_name, ids=[], filters=filters, ok=False,
                              reason='filter not applied', key=report_name)
            return api_response(success=False, status_code=400, message=str(e),
                                error={"code": "invalid_filters"})
        except ValueError as e:
            if not use_sample:
                report_use.record(report_use.report_named(report_name, model_name), request.user,
                                  output=fmt, model=model_name, ids=[record_id] if record_id else [],
                                  filters=filters, ok=False, reason=str(e), key=report_name)
            return api_response(
                success=False,
                status_code=404,
                message=str(e),
                error={"code": "report_not_found"},
            )
        except Exception as e:
            logger.exception("Report rendering failed: %s / %s", report_name, model_name)
            if not use_sample:
                report_use.record(report_use.report_named(report_name, model_name), request.user,
                                  output=fmt, model=model_name, ids=[record_id] if record_id else [],
                                  filters=filters, ok=False, reason=f'render failed: {type(e).__name__}',
                                  key=report_name)
            return api_response(
                success=False,
                status_code=500,
                message="Report rendering failed",
                error={"code": "render_error"},
            )

        # The record of use (services/report_use.py); sample data is not records and is not counted.
        if not use_sample:
            used = result.get("used") or {}
            report_use.record(used.get("report"), request.user, output=fmt, model=used.get("model", model_name),
                              count=used.get("count", 0), ids=used.get("ids", []), filters=filters,
                              key=report_name)

        if fmt == "html":
            response = HttpResponse(result["html"], content_type="text/html")
            response["Content-Disposition"] = f'inline; filename="{result["filename"]}"'
            return response

        # PDF
        response = HttpResponse(result["pdf_bytes"], content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{result["filename"]}"'
        response["X-Report-Pages"] = str(result.get("pages", 0))
        return response
