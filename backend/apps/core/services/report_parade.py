"""
Parade of Reports — Alice-driven onboarding tool.

Alice walks new users through their reports, rendering each with polished
sample data and collecting feedback. The parade is itself a Report record
(category='onboarding', target_model='report').

Usage:
    From Alice (via manage endpoint):
        POST /wcapi/manage/
        {"action": "start_parade", "params": {"report_ids": [1,2,3]}}

    The parade:
    1. Queries selected Report records (or all active if none specified)
    2. Groups them by business flow (Selling → Getting Paid → Buying → Catalog)
    3. For each report that has sample data, builds the preview URL (/wcapi/_parade_preview/)
    4. Returns the parade manifest — Alice drives Chrome DevTools through it

The parade does NOT drive Chrome itself — it produces the manifest.
Alice uses Chrome DevTools MCP tools (navigate_page, take_screenshot,
evaluate_script) to walk through the manifest and collect feedback.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from django.apps import apps as django_apps

logger = logging.getLogger(__name__)

SAMPLE_DATA_DIR = Path(__file__).resolve().parent.parent / "sample_data"

# Business flow grouping — reports parade in this order
PARADE_GROUPS = [
    {
        "name": "Selling",
        "description": "Documents you send to customers",
        "models": ["invoice", "order", "quote", "workorder"],
        "report_patterns": [
            "invoice", "credit memo", "order confirmation",
            "packing slip", "pick", "bill of lading", "work order",
            "quote", "quote", "estimate", "proforma",
        ],
    },
    {
        "name": "Getting Paid",
        "description": "Tracking money in",
        "models": ["cash", "statement"],
        "report_patterns": [
            "cash", "receipt", "remittance", "statement",
            "aging", "past due",
        ],
    },
    {
        "name": "Buying",
        "description": "Documents you send to vendors",
        "models": ["purchase", "requisition"],
        "report_patterns": [
            "purchase order", "receiving", "vendor", "requisition",
        ],
    },
    {
        "name": "Catalog & Contacts",
        "description": "Your products and people",
        "models": ["item", "contact"],
        "report_patterns": [
            "item", "price list", "inventory", "customer",
            "contact", "label", "mailing",
        ],
    },
    {
        "name": "Analysis",
        "description": "Reports that summarize activity",
        "models": [],
        "report_patterns": [
            "commission", "sales", "summary", "analysis",
            "margin", "activity", "history",
        ],
    },
]


def _has_sample_data(model_name: str, report_name: str = "") -> bool:
    """Check if polished sample data exists for this model or report."""
    if (SAMPLE_DATA_DIR / f"{model_name}.json").exists():
        return True
    # Check by report name slug (e.g., "aging" for "Aging Report")
    if report_name:
        slug = report_name.lower().replace(" ", "_")
        if (SAMPLE_DATA_DIR / f"{slug}.json").exists():
            return True
        # Partial match — "aging" in "aging_report"
        for f in SAMPLE_DATA_DIR.glob("*.json"):
            if not f.name.startswith("_") and f.stem in slug:
                return True
    return False


def _classify_report(report) -> str:
    """Assign a report to a parade group based on name and model."""
    name_lower = (report.name or "").lower()
    model_lower = (report.target_model or "").lower()

    for group in PARADE_GROUPS:
        # Match by model
        if model_lower in group["models"]:
            return group["name"]
        # Match by name pattern
        for pattern in group["report_patterns"]:
            if pattern in name_lower:
                return group["name"]

    return "Other"


def build_parade_manifest(
    report_ids: Optional[List[int]] = None,
    base_url: str = "http://localhost:8000",
) -> Dict[str, Any]:
    """
    Build the parade manifest — a structured list of reports grouped
    by business flow, each with a render URL using sample data.

    Parameters
    ----------
    report_ids : list of int, optional
        Specific Report record IDs to include. If None, includes all
        active print reports that have sample data available.
    base_url : str
        The server base URL for building render URLs.

    Returns
    -------
    dict with:
        groups : list of group dicts, each with:
            name, description, reports (list of report entries)
        total_reports : int
        sample_models : list of models with sample data
        feedback_options : list of feedback choices
    """
    Report = django_apps.get_model("core", "Report")

    qs = Report.objects.filter(
        is_active=True,
        output_type="print",
    ).exclude(
        # A hook is a Report, but it is not a form — it has no layout to parade.
        config__hooks__isnull=False,
    ).order_by("target_model", "sort_order", "name")

    if report_ids:
        qs = qs.filter(id__in=report_ids)

    # Build grouped manifest
    groups: Dict[str, List[Dict]] = {}
    for report in qs:
        model = report.target_model or ""
        config = report.config or {}
        has_sample = bool(config.get("sample_data")) or _has_sample_data(model, report.name or "")

        group_name = _classify_report(report)

        entry = {
            "id": report.id,
            "name": report.name,
            "target_model": model,
            "category": report.category or "",
            "description": report.description or "",
            "has_sample_data": has_sample,
            # What the record can actually draw: a form layout, letter text with
            # tokens, or nothing yet. The parade should not promise a document it
            # cannot show.
            "layout_kind": (
                "form" if config.get("form")
                else "letter" if config.get("body")
                else "operation" if config.get("action")
                else "none"
            ),
            "render_url": (
                f"{base_url}/wcapi/_parade_preview/"
                f"?report_id={report.id}"
            ) if has_sample else None,
            "feedback": None,  # Alice fills this during parade
        }

        groups.setdefault(group_name, []).append(entry)

    # Order groups by PARADE_GROUPS sequence
    group_order = [g["name"] for g in PARADE_GROUPS] + ["Other"]
    ordered_groups = []
    for gname in group_order:
        if gname in groups:
            group_def = next(
                (g for g in PARADE_GROUPS if g["name"] == gname),
                {"name": gname, "description": ""},
            )
            ordered_groups.append({
                "name": gname,
                "description": group_def.get("description", ""),
                "reports": groups[gname],
                "count": len(groups[gname]),
            })

    # Available sample data models
    sample_models = [
        f.stem for f in SAMPLE_DATA_DIR.glob("*.json")
        if not f.name.startswith("_")
    ]

    return {
        "groups": ordered_groups,
        "total_reports": sum(g["count"] for g in ordered_groups),
        "sample_models": sample_models,
        "feedback_options": ["Keep", "Modify", "Don't Need"],
        "instructions": (
            "Alice navigates Chrome to each render_url. At each stop, "
            "the user chooses Keep / Modify / Don't Need and optionally "
            "adds notes. Feedback is saved on the Report by its parade_feedback command."
        ),
    }


DECISIONS = ('Keep', 'Modify', "Don't Need")


def parade_feedback(ctx) -> dict:
    """POST /wcapi/report/<id>/parade_feedback/ {decision, notes}: a reviewer's Keep, Modify or
    Don't Need on a report, kept on it in config.parade_feedback with who said it and when. Company
    staff walk the parade, so staff who do not edit reports leave this one thing on one they may read."""
    from datetime import datetime, timezone

    from apps.core.services.door import Refused
    from apps.core.services.record_serialize import visible_queryset
    report, decision = ctx.obj, ctx.data.get('decision')
    if ctx.actor.is_guarded and not visible_queryset('report', actor=ctx.actor)[1].filter(pk=report.pk).exists():
        raise Refused(404, 'not_found', 'Record not found', 'Record not found')
    if decision not in DECISIONS:
        raise Refused(400, 'decision_unknown', f"decision is one of {', '.join(DECISIONS)}.")
    report.config = {**(report.config or {}), 'parade_feedback': {
        'decision': decision, 'notes': str(ctx.data.get('notes') or '')[:2000], 'user_id': ctx.actor.user_id,
        'dt_feedback': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')}}
    report.save()
    return {'report_id': report.pk, 'decision': decision}


def register() -> None:
    from apps.core.services.access import STAFF_ROLES
    from apps.core.services.verbs import register_command
    register_command('report', 'parade_feedback', parade_feedback, roles=STAFF_ROLES,
                     admit=lambda actor: actor.role in STAFF_ROLES, says=('report_id', 'decision'))
