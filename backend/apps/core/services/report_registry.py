"""The report registry — Report records, and the executors behind the ones that run.

A report is a record (apps/core/models/report.py), one per report per model.
Most are templates: the record carries the layout and the content. Some
execute — the record names an action in config.action, and the table below
maps that name to the function that runs it.

What makes a report executable is the action on its record, not the category
it is filed under. ("Tally" was WC2's word for this class of report. There is
no Tally model here, so there is no tally category: an executable is a report.)

An installation with no reports has not failed — it has not been given them
yet. See apps/core/services/installation_init.py.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict

from apps.core.services.report_executors import (
    get_inventory_usage_by_month,
    get_inventory_yearly_summary,
    get_sales_by_customer_month,
    get_sales_by_customer_year,
    get_sales_by_manufacturer_month,
    get_summary_by_period,
)


# Why a report record exists (BaseModel.purpose).
REPORT_PURPOSE_EXECUTABLE = "report-executable"
REPORT_PURPOSE_SEARCH = "search-stored"

RegistryEntry = Dict[str, Any]
#: An executor is run by someone: (report_params, actor). It reads through the caller's role
#: (report_executors._seen); none runs without an actor.
ReportExecutor = Callable[[Dict[str, Any], Any], Dict[str, Any]]


EXECUTORS: dict[str, ReportExecutor] = {
    "summary_by_period": get_summary_by_period,
    "sales_by_customer_month": get_sales_by_customer_month,
    "sales_by_manufacturer_month": get_sales_by_manufacturer_month,
    "sales_by_customer_year": get_sales_by_customer_year,
    "inventory_usage_by_month": get_inventory_usage_by_month,
    "inventory_yearly_summary": get_inventory_yearly_summary,
}

# The Journalize reports: one per model that posts to the GL, from one generator (Bill,
# 2026-11-07: a report per model lists the unposted records; the person ticks and posts).
from apps.accounts.services.journalize_report import LABELS as _JOURNALIZE_LABELS
from apps.accounts.services.journalize_report import POSTING_MODELS as _POSTING_MODELS
from apps.accounts.services.journalize_report import executor as _journalize_executor

EXECUTORS.update({f"journalize_{m}": _journalize_executor(m) for m in _POSTING_MODELS})

# The manage actions that run a report — used to decide what Alice observes.
EXECUTOR_ACTIONS = frozenset(f"get_{key}" for key in EXECUTORS)


# This release's shipped executable reports. These are seeded into Report
# records, which is what the installation actually reads and what WC_HQ
# distributes in the recommended set. The tuple is the seed of last resort —
# when HQ is unreachable and the shipped bundle carries none.
SHIPPED_REPORTS: tuple[RegistryEntry, ...] = (
    {
        "report_key": "summary_by_period",
        "action": "get_summary_by_period",
        "label": "summary_by_period",
        "description": "period totals across core transaction models",
        "default_params": {},
    },
    {
        "report_key": "sales_by_customer_month",
        "action": "get_sales_by_customer_month",
        "label": "sales_by_customer_month",
        "description": "sales grouped by customer and month",
        "default_params": {},
    },
    {
        "report_key": "sales_by_manufacturer_month",
        "action": "get_sales_by_manufacturer_month",
        "label": "sales_by_manufacturer_month",
        "description": "sales grouped by manufacturer and month",
        "default_params": {},
    },
    {
        "report_key": "sales_by_customer_year",
        "action": "get_sales_by_customer_year",
        "label": "sales_by_customer_year",
        "description": "year-over-year sales grouped by customer and year",
        "default_params": {},
    },
    {
        "report_key": "inventory_usage_by_month",
        "action": "get_inventory_usage_by_month",
        "label": "inventory_usage_by_month",
        "description": "inventory movement grouped by item and month",
        "default_params": {},
    },
    {
        "report_key": "inventory_yearly_summary",
        "action": "get_inventory_yearly_summary",
        "label": "inventory_yearly_summary",
        "description": "yearly inventory usage summary and valuation metrics",
        "default_params": {},
    },
) + tuple(
    {
        "report_key": f"journalize_{m}",
        "action": "execute_report",
        "label": _JOURNALIZE_LABELS[m],
        "description": f"the {m}s not yet posted to the GL: tick the ready ones, preview, post",
        "default_params": {},
        "target_model": m,            # listed in the model's own Reports dialog
        "category": "function",
        "output_type": "screen",
        "screen_url": f"/journalize/{m}",
    }
    for m in _POSTING_MODELS
)


# Stable across every installation and WC_HQ, so the same report is the same
# record everywhere and the bundle's uuid-keyed merge lands on it.
REPORT_UUID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://www.webclerk.com/reports/")


def report_uuid(report_key: str) -> uuid.UUID:
    return uuid.uuid5(REPORT_UUID_NAMESPACE, report_key)


def _entry_from_report(report) -> RegistryEntry | None:
    """A registry entry from a Report record. config carries the registry fields."""
    config = report.config if isinstance(report.config, dict) else {}
    report_key = (config.get("report_key") or report.ida or "").strip()
    if not report_key:
        return None
    return {
        "report_key": report_key,
        "action": config.get("action") or f"get_{report_key}",
        "label": report.name or report_key,
        "description": report.description or "",
        "default_params": config.get("default_params") or {},
    }


def _reports_from_records(*, purpose: str | None = None,
                          executable: bool = False) -> list[RegistryEntry]:
    """Registry entries for Report records — all of them, or a narrowed set."""
    from django.apps import apps as dj_apps

    try:
        Report = dj_apps.get_model("core", "Report")
    except LookupError:
        return []
    rows = Report.objects.filter(is_active=True)
    if purpose:
        rows = rows.filter(purpose=purpose)
    rows = rows.order_by("category", "sort_order", "name")
    entries = [e for e in (_entry_from_report(r) for r in rows) if e]
    if executable:
        entries = [e for e in entries if e["report_key"] in EXECUTORS]
    return entries


def list_reports(*, purpose: str | None = None) -> Dict[str, Any]:
    """The reports this installation has, optionally of one purpose."""
    reports = _reports_from_records(purpose=purpose)
    return {"reports": reports, "count": len(reports)}


def seed_shipped_reports() -> list[RegistryEntry]:
    """Write this release's executable reports as Report records. Never overwrites."""
    from django.apps import apps as dj_apps

    try:
        Report = dj_apps.get_model("core", "Report")
    except LookupError:
        return list(SHIPPED_REPORTS)

    for order, entry in enumerate(SHIPPED_REPORTS):
        report_key = entry["report_key"]
        uuid_val = report_uuid(report_key)
        if Report.objects.filter(uuid=uuid_val).exists():
            continue
        config = {
            "report_key": report_key,
            "action": entry["action"],
            "default_params": entry.get("default_params") or {},
        }
        if entry.get("screen_url"):
            config["screen_url"] = entry["screen_url"]
        Report.objects.create(
            uuid=uuid_val,
            ida=report_key,
            name=entry["label"],
            description=entry["description"],
            category=entry.get("category") or "report",
            purpose=REPORT_PURPOSE_EXECUTABLE,
            output_type=entry.get("output_type") or "json",
            target_model=entry.get("target_model") or "report",
            sort_order=order,
            config=config,
            metadata={"foundational": True, "source": "shipped"},
        )
    return _reports_from_records(executable=True)


def list_executable_reports() -> Dict[str, Any]:
    """The executable reports this installation has.

    An installation with none has not been given them yet. Ask WC_HQ for the
    reports bundle; if that cannot be reached, seed this release's own. Either
    way the caller gets a list, not a failure.
    """
    reports = _reports_from_records(executable=True)

    if not reports:
        from apps.core.services.installation_init import ensure_defined

        if ensure_defined("executable_reports"):
            reports = _reports_from_records(executable=True)

    if not reports:
        reports = seed_shipped_reports()

    return {
        "reports": reports,
        "count": len(reports),
    }


def _get_executor(report_key: str) -> ReportExecutor:
    executor = EXECUTORS.get(report_key)
    if executor is None:
        raise ValueError(f"Unknown report_key: {report_key}")
    return executor


def run_report(report_key: str, report_params: Dict[str, Any], actor) -> Dict[str, Any]:
    """One registry report's result, run as ``actor``. Execute, export and the direct manage
    actions (get_<report_key>) all come through here, so each is held to the caller's fields and
    rows alike (report_executors._seen)."""
    if actor is None:
        raise ValueError("A report is run by someone: pass the actor")
    return _get_executor(report_key)(report_params, actor)


def execute_report(params: Dict[str, Any], actor) -> Dict[str, Any]:
    report_key = str(params.get("report_key") or "").strip()
    if not report_key:
        raise ValueError("report_key is required")

    report_params = params.get("report_params")
    if report_params is None:
        report_params = {}
    if not isinstance(report_params, dict):
        raise ValueError("report_params must be an object")

    result = run_report(report_key, report_params, actor)

    return {
        "report_key": report_key,
        "report_params": report_params,
        "result": result,
    }


def export_report(params: Dict[str, Any], actor) -> Dict[str, Any]:
    """Export a report's output as JSON.

    JSON, and only JSON (Bill, 2026-09-20). A report's result is a nested thing —
    rows, totals, the period it covers, which models were missing — and CSV could
    carry none of that: it flattened the nesting to a JSON string inside a cell and
    dropped everything that was not a row. The export is the report, whole.

    `columns`, when given, narrows each row. It does not flatten anything.
    """
    report_key = str(params.get("report_key") or "").strip()
    if not report_key:
        raise ValueError("report_key is required")

    report_params = params.get("report_params")
    if report_params is None:
        report_params = {}
    if not isinstance(report_params, dict):
        raise ValueError("report_params must be an object")

    columns = params.get("columns")
    if columns is not None and not isinstance(columns, list):
        raise ValueError("columns must be a list when provided")

    result = run_report(report_key, report_params, actor)
    rows = result.get("rows") if isinstance(result, dict) else []
    if not isinstance(rows, list):
        rows = []

    if columns:
        wanted = [str(c) for c in columns]
        payload = dict(result) if isinstance(result, dict) else {"result": result}
        payload["rows"] = [{k: r.get(k) for k in wanted}
                           for r in rows if isinstance(r, dict)]
    else:
        payload = result

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    content = json.dumps(payload, indent=2, sort_keys=False, default=str)

    return {
        "report_key": report_key,
        "format": "json",
        "filename": f"{report_key}_{stamp}.json",
        "row_count": len(rows),
        "content": content,
    }
