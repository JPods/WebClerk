"""
common.sync_wcreact — r25 ↔ wc3 data synchronization package.

Centralizes canonical data definitions and sync logic for keeping
the React2025 frontend (r25) and WebClerk3 backend (wc3) aligned.

Modules:
    reports        Canonical report definitions + sync to Report model

Management commands (thin wrappers):
    python manage.py sync_reports       → common.sync_wcreact.reports
"""

from .reports import (
    REPORT_DEFS,
    SYNC_FIELDS as REPORT_SYNC_FIELDS,
    sync_reports,
    list_reports,
    show_reports_for_r25,
)

__all__ = [
    # Reports
    "REPORT_DEFS",
    "REPORT_SYNC_FIELDS",
    "sync_reports",
    "list_reports",
    "show_reports_for_r25",
]
