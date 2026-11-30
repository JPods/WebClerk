"""
WCAPI Manage endpoint — administrative operations.

POST /wcapi/manage/
Body: { "action": "<action_name>", "params": { ... } }

Actions:
  (a record posts to the GL through its own door: POST /wcapi/<model>/<id>/journalize/)
  generate_kanban_projects  — bulk-create Project records with sequential kanban dates
  get_receivable_aging      — return per-customer aging summary for open AR ledgers
    get_summary_by_period — return period totals across core transaction models
    get_sales_by_customer_month — sales grouped by customer and month
    get_sales_by_manufacturer_month — sales grouped by manufacturer and month
    get_sales_by_customer_year — year-over-year sales grouped by customer and year
    get_inventory_usage_by_month — inventory movement grouped by item and month
    get_inventory_yearly_summary — yearly inventory usage and valuation summary
    get_report_registry — list the reports this installation can run
    execute_report — execute a report by report_key and params
    export_report — export report output as JSON
  Pricing Engine:
    price_lines                — both figures (price + cost) for items, as the browser shows them
    resolve_price              — sell price for item+customer+qty+level, with its cost and margin
    resolve_cost               — buy-side unit cost for item, with the list price it feeds
    get_price_matrix           — every level's price, qty breaks and cost for the item grid
    apply_line_pricing         — resolve and write price on a saved sell line
  Tax Calculation:
    get_tax_jurisdictions      — list active tax jurisdictions with rates
    lookup_tax_jurisdiction    — resolve the rate for a ZIP/state/jurisdiction id (record → company default → state rates)
  Totals Recalculation:
    recalculate_totals         — recompute header totals from all lines
    recalculate_line           — save one line and recompute its document's totals
  Document Conversion Chain (POST /wcapi/<source>/<id>/to_<target>/: quote~to_order and the rest):
    get_conversion_history         — trace parent/child chain for a transaction
  Shipping / Packing Workflow:
    generate_pick_list             — pick list with bin locations for an order
    confirm_pack                   — record packed lines with tracking/carrier/weight
    ship_order                     — complete shipment via conversion chain (order -> invoice)
    get_shipment_status            — what has shipped vs pending for an order
  EOM (End of Month) Close:
    run_eom_close                  — aging, GL verify, summary, lock period
    get_eom_status                 — check if period is closed, what is pending
    reopen_period                  — unlock a closed period (requires reason + contact)
  Letter / Email Template (Mail Merge):
    merge_template                 — merge a Document template with a record
    preview_merge                  — preview merge without sending
    send_email                     — merge + send via Django email backend
    bulk_send                      — send to multiple records
    get_available_templates        — list available templates
  Financial Reports (operational finance):
    get_aged_payables              — vendor aging by bucket (mirrors aged receivables)
    get_cash_forecast              — projected cash inflows/outflows from operational data + budget entries
    get_budget_vs_actual           — compare budget vs actual (GlJournal) for a period
  Report Parade (Alice onboarding):
    start_parade                   — build parade manifest with sample data URLs
    save_parade_feedback           — save Keep/Modify/Don't Need feedback on a report
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone as dt_tz
from decimal import Decimal
from typing import Any, Dict, Optional

from rest_framework import status
from rest_framework.views import APIView

from apps.core.permissions import IsStaffRole
from apps.core.services.access import (ACCOUNTING_ROLES, CONNECTION_CONSOLE_ROLES, EMPLOYEE_ROLES,
                                       OPERATIONS_ROLES)
from common.api_responses import api_response

logger = logging.getLogger(__name__)


# ── Allowlisted management commands for admin tools ──────────────────────
_ADMIN_TOOL_COMMANDS = {
    'audit_field_behaviors',
    'audit_select_lists',
    'seed_model_definitions',
    'seed_company_settings',
    'seed_freshstart',
    'load_demo_data',
    'remove_demo_data',
    'pack_demo_bundle',
    'seed_demo',
    'seed_demo_transactions',
}


def _run_admin_tool(params: Dict[str, Any]) -> Dict[str, Any]:
    """Run an allowlisted management command and capture its JSON output.

    Params:
        command: management command name (must be in allowlist)
        args: list of CLI arguments (e.g. ["--json", "--model", "order"])
    """
    import io
    import json
    from django.core.management import call_command

    command = params.get('command', '')
    args = params.get('args', [])

    if command not in _ADMIN_TOOL_COMMANDS:
        raise ValueError(f"Command '{command}' is not in the admin tool allowlist")

    # Capture stdout
    out = io.StringIO()
    call_command(command, *args, stdout=out)
    output = out.getvalue()

    # Try to parse as JSON; fall back to plain text
    try:
        result = json.loads(output)
    except (json.JSONDecodeError, ValueError):
        result = {'text': output}

    return {'command': command, 'args': args, 'result': result}


def _carrier_action(method_name: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """Dispatch a carrier API call via the Connection record.

    Params must include 'connection_id' (Connection PK with carrier config)
    plus method-specific fields. The Connection config.carrier_code selects
    the implementation (ups, fedex, usps, dhl).
    """
    from apps.sync.models.connection import Connection
    from apps.transactions.services.fulfillment.carriers.base import get_carrier, Address, Package
    from dataclasses import asdict

    conn_id = params.get('connection_id')
    if not conn_id:
        raise ValueError('connection_id required — the Connection record with carrier credentials')

    conn = Connection.objects.get(pk=conn_id, is_active=True)
    carrier = get_carrier(conn)

    if method_name == 'get_rates':
        rates = carrier.get_rates(
            origin=Address(**params.get('origin', {})),
            destination=Address(**params.get('destination', {})),
            packages=[Package(**p) for p in params.get('packages', [])],
        )
        return {'rates': [asdict(r) for r in rates]}

    elif method_name == 'create_shipment':
        shipment = carrier.create_shipment(
            origin=Address(**params.get('origin', {})),
            destination=Address(**params.get('destination', {})),
            packages=[Package(**p) for p in params.get('packages', [])],
            service_code=params.get('service_code', ''),
            reference=params.get('reference', ''),
        )
        result = asdict(shipment)
        # Don't send raw label bytes through JSON — base64 encode
        import base64
        if shipment.label_data:
            result['label_data'] = base64.b64encode(shipment.label_data).decode('ascii')
        return result

    elif method_name == 'track':
        tracking = carrier.track(params.get('tracking_number', ''))
        return asdict(tracking)

    elif method_name == 'validate_address':
        validation = carrier.validate_address(Address(**params.get('address', {})))
        result = {'valid': validation.valid, 'messages': validation.messages}
        if validation.corrected:
            result['corrected'] = asdict(validation.corrected)
        return result

    elif method_name == 'cancel_shipment':
        success = carrier.cancel_shipment(params.get('tracking_number', ''))
        return {'cancelled': success}

    raise ValueError(f'Unknown carrier method: {method_name}')


_NOT_OBSERVED = frozenset({"get_ui_config"})


def _log_report_observation(request, action_name: str, params: Dict[str, Any], result: Dict[str, Any]) -> None:
    """Persist a lightweight Alice log observation for report usage. A viewer's display
    settings being read (get_ui_config) is not one: 409 of 916 such rows said only that."""
    if action_name in _NOT_OBSERVED:
        return
    try:
        from apps.ai_assistant.services.notes import create_note

        rows = result.get("rows") if isinstance(result, dict) else []
        totals = result.get("totals") if isinstance(result, dict) else {}
        details = {
            "action": action_name,
            "start_date": params.get("start_date") or result.get("start_date"),
            "end_date": params.get("end_date") or result.get("end_date"),
            "row_count": len(rows) if isinstance(rows, list) else 0,
            "total_count": (totals or {}).get("count", 0) if isinstance(totals, dict) else 0,
            "total": (totals or {}).get("total", 0) if isinstance(totals, dict) else 0,
            "missing_models": result.get("missing_models", []),
            "source": "wcapi.manage",
        }
        if getattr(request, "user", None) and request.user.is_authenticated:
            details["user_id"] = request.user.pk

        create_note(
            "log",
            role="user_interaction",
            name=f"{action_name} viewed",
            parent_model="report",
            details=details,
        )
    except Exception:
        logger.exception("Failed to write the alice log for report action %s", action_name)


# ---------------------------------------------------------------------------
# Action registry
# ---------------------------------------------------------------------------

def _generate_kanban_projects(params: Dict[str, Any]) -> Dict[str, Any]:
    """Create N Project records with Wednesday-aligned dt_kanban dates.

    params:
        count        – number of projects to create (required, 1-100)
        start_date   – ISO date string used to find the first Wednesday on or after it
        interval_days – days between each project's dt_kanban (default 7)
    """
    from apps.transactions.models.project import Project
    from django.utils.dateparse import parse_date

    count = int(params.get("count", 0))
    if not (1 <= count <= 100):
        raise ValueError("count must be 1-100")

    start_str = params.get("start_date")
    if not start_str:
        raise ValueError("start_date is required (ISO format, e.g. '2026-03-01')")

    start = parse_date(start_str)
    if start is None:
        raise ValueError(f"Invalid start_date: {start_str}")

    # Normalize to the first Wednesday on or after the requested start date.
    days_until_wednesday = (2 - start.weekday()) % 7
    first_wednesday = start + timedelta(days=days_until_wednesday)

    interval = int(params.get("interval_days", 7))
    if interval < 1:
        raise ValueError("interval_days must be >= 1")

    created_ids = []
    for i in range(count):
        dt = datetime(
            first_wednesday.year, first_wednesday.month, first_wednesday.day,
            tzinfo=dt_tz.utc,
        ) + timedelta(days=i * interval)

        name = f"kanban-{dt.strftime('%Y-%m-%d')}"

        project = Project(
            name=name,
            dt_kanban=dt,
            status="active",
            attention="normal",
            priority=3,
        )
        project.save()
        created_ids.append(project.pk)
        logger.info("Created project %s (id=%s, dt_kanban=%s)", name, project.pk, dt.isoformat())

    return {
        "created": len(created_ids),
        "ids": created_ids,
        "requested_start_date": start_str,
        "start_date": first_wednesday.isoformat(),
        "interval_days": interval,
    }


def _get_receivable_aging(params: Dict[str, Any]) -> Dict[str, Any]:
    """Return per-customer aging summary for all open AR ledger records.

    params (all optional):
        as_of_date  – ISO date string (default: today)
        min_balance – Minimum absolute balance to include (default 0)

    Returns:
        { as_of_date, totals: {...}, rows: [ { org_id, org_name, ... } ] }
    """
    from django.apps import apps as dj_apps
    from django.db import models as dj_models
    from apps.accounts.services.ledger_balance import AGING_PERIODS

    Ledger = dj_apps.get_model('accounts', 'Ledger')
    OrgBase = dj_apps.get_model('orgs', 'OrgBase')

    # Parse optional as_of_date
    as_of_str = params.get('as_of_date')
    if as_of_str:
        from django.utils.dateparse import parse_date
        as_of = parse_date(as_of_str)
        if as_of is None:
            raise ValueError(f"Invalid as_of_date: {as_of_str}")
    else:
        as_of = date.today()

    min_balance = Decimal(str(params.get('min_balance', 0)))

    # ── Fetch all open AR ledgers with org FK ──────────────────────────
    ledgers = (
        Ledger.objects
        # No dt_applied filter: nothing ever set it, so this matched every row. What
        # makes a ledger open is value_available, which the excludes below already say.
        .filter(source='AR')
        .exclude(value_available=0)
        .exclude(value_available__isnull=True)
        .values('org_id', 'dt_due', 'value_available', 'parent_id', 'model_name')
    )

    # ── Build per-org buckets ──────────────────────────────────────────
    org_data: Dict[int, Dict[str, Any]] = {}

    for rec in ledgers:
        oid = rec['org_id']
        if oid is None:
            continue

        if oid not in org_data:
            org_data[oid] = {
                'future': Decimal('0'),
                'current': Decimal('0'),
                'period_1': Decimal('0'),
                'period_2': Decimal('0'),
                'period_3': Decimal('0'),
                'total': Decimal('0'),
                'count': 0,
            }

        bucket = org_data[oid]
        value = Decimal(str(rec['value_available'] or 0))
        bucket['total'] += value
        bucket['count'] += 1

        dt_due = rec['dt_due']
        if dt_due is None:
            bucket['current'] += value
            continue

        if isinstance(dt_due, datetime):
            due_date = dt_due.date()
        else:
            due_date = dt_due

        days = (as_of - due_date).days
        if days < -30:
            bucket['future'] += value
        elif days < 0:
            bucket['current'] += value
        elif days < 30:
            bucket['period_1'] += value
        elif days < 60:
            bucket['period_2'] += value
        else:
            bucket['period_3'] += value

    # ── Resolve org names in bulk ──────────────────────────────────────
    org_ids = list(org_data.keys())
    org_names: Dict[int, str] = {}
    if org_ids:
        for o in OrgBase.objects.filter(id__in=org_ids).values('id', 'company'):
            org_names[o['id']] = o['name'] or f"Org #{o['id']}"

    # ── Build result rows ──────────────────────────────────────────────
    rows = []
    grand = {
        'future': Decimal('0'), 'current': Decimal('0'),
        'period_1': Decimal('0'), 'period_2': Decimal('0'),
        'period_3': Decimal('0'), 'total': Decimal('0'), 'count': 0,
    }

    for oid, bucket in org_data.items():
        if abs(bucket['total']) < min_balance:
            continue
        row = {
            'org_id': oid,
            'org_name': org_names.get(oid, f"Org #{oid}"),
            'future': float(bucket['future']),
            'current': float(bucket['current']),
            'period_1': float(bucket['period_1']),
            'period_2': float(bucket['period_2']),
            'period_3': float(bucket['period_3']),
            'total': float(bucket['total']),
            'count': bucket['count'],
        }
        rows.append(row)
        for k in ('future', 'current', 'period_1', 'period_2', 'period_3', 'total'):
            grand[k] += bucket[k]
        grand['count'] += bucket['count']

    # Sort by total descending (biggest balances first)
    rows.sort(key=lambda r: r['total'], reverse=True)

    return {
        'as_of_date': as_of.isoformat(),
        'totals': {k: float(v) for k, v in grand.items()},
        'rows': rows,
    }


def _get_summary_by_period(params: Dict[str, Any]) -> Dict[str, Any]:
    """Return period totals across core transaction families."""
    from apps.core.services.report_executors import get_summary_by_period

    return get_summary_by_period(params)


def _get_sales_by_customer_month(params: Dict[str, Any]) -> Dict[str, Any]:
    """Return sales grouped by customer and month."""
    from apps.core.services.report_executors import get_sales_by_customer_month

    return get_sales_by_customer_month(params)


def _get_sales_by_manufacturer_month(params: Dict[str, Any]) -> Dict[str, Any]:
    """Return sales grouped by manufacturer and month."""
    from apps.core.services.report_executors import get_sales_by_manufacturer_month

    return get_sales_by_manufacturer_month(params)


def _get_sales_by_customer_year(params: Dict[str, Any]) -> Dict[str, Any]:
    """Return year-over-year sales grouped by customer and year."""
    from apps.core.services.report_executors import get_sales_by_customer_year

    return get_sales_by_customer_year(params)


def _get_inventory_usage_by_month(params: Dict[str, Any]) -> Dict[str, Any]:
    """Return inventory usage grouped by item and month."""
    from apps.core.services.report_executors import get_inventory_usage_by_month

    return get_inventory_usage_by_month(params)


def _get_inventory_yearly_summary(params: Dict[str, Any]) -> Dict[str, Any]:
    """Return yearly inventory usage summary and valuation metrics."""
    from apps.core.services.report_executors import get_inventory_yearly_summary

    return get_inventory_yearly_summary(params)


def _get_report_registry(params: Dict[str, Any]) -> Dict[str, Any]:
    """List the report keys this installation can run."""
    from apps.core.services.report_registry import list_executable_reports

    return list_executable_reports()


def _recorded_run(params: Dict[str, Any], output: str, run) -> Dict[str, Any]:
    """Run a registry report and record the run (services/report_use.py): who, when, how many
    rows; a failure is recorded with its reason and raised as before."""
    from apps.core.models import Contact
    from apps.core.services import report_use
    key = str(params.get('report_key') or '').strip()
    user = Contact.objects.filter(pk=params.get('_acting_user_id')).first()
    report = report_use.report_named(key) if key else None
    asked = params.get('report_params')
    try:
        result = run(params)
    except Exception as e:
        report_use.record(report, user, output=output, filters=asked, ok=False,
                          reason=str(e) or type(e).__name__, key=key)
        raise
    body = result.get('result', result) if isinstance(result, dict) else {}
    rows = body.get('rows') if isinstance(body, dict) else None
    count = result.get('row_count') if isinstance(result, dict) and 'row_count' in result else (
        len(rows) if isinstance(rows, list) else 0)
    report_use.record(report, user, output=output, model=getattr(report, 'target_model', '') or '',
                      count=int(count or 0), filters=asked, key=key)
    return result


def _execute_report(params: Dict[str, Any]) -> Dict[str, Any]:
    """Execute a report by key via the registry."""
    from apps.core.services.report_registry import execute_report

    return _recorded_run(params, 'execute', execute_report)


def _export_report(params: Dict[str, Any]) -> Dict[str, Any]:
    """Export report output as JSON."""
    from apps.core.services.report_registry import export_report

    return _recorded_run(params, 'export', export_report)


def _get_held_documents(params: Dict[str, Any]) -> Dict[str, Any]:
    """Documents held in quarantine and why, for an admin (Bill, 2026-11-29: an admin "can see the
    list of held documents and why each is held, and can delete one. Nothing more"). Clearing is
    Athena's alone; deleting goes through the document delete view."""
    from apps.docs.models import Document
    from apps.docs.services.document_sanitizer import held_reason
    limit = max(1, min(int(params.get('limit') or 100), 500))
    # Held: a document with a quarantine record that cannot be served, wherever its file lies (one
    # whose stamp failed after clearance is already in permanent storage).
    from apps.docs.services.athena_pass import waiting_legacy
    held = [d for d in Document.objects.filter(config__has_key='quarantine').order_by('-pk')[:limit * 5]
            if not d.downloadable][:limit]
    held += waiting_legacy()[:max(0, limit - len(held))]
    rows = []
    for doc in held:
        upload = (doc.config or {}).get('upload') or {}
        rows.append({'id': doc.pk, 'name': doc.name, 'mime_type': doc.mime_type, 'size_bytes': doc.size_bytes,
                     'parent': {'model': doc.target_model or '', 'id': doc.record_id},
                     'review_state': doc.review_state, 'why': held_reason(doc),
                     'uploaded_by': upload.get('contact_id'), 'dt_created': doc.dt_created})
    from apps.docs.services.athena_pass import athena_login
    athena = athena_login() is not None
    from apps.docs.services.review_queue import summary
    return {'results': rows, 'total': len(rows), 'athena': athena, 'queue': summary(),
            'note': '' if athena else ('This installation has no Athena login, so nothing is reviewed: '
                                       'every file stays held until one exists.')}


def _log_report_print(params: Dict[str, Any]) -> Dict[str, Any]:
    """A document printed in the browser (TransactionPrint, UniversalPrint), which the server never
    renders: the browser says which report, model and records; the login says who.

    Params: report_id (the print layout's Report, optional), report (its name, when no id),
    model, record_id or ids, count (default: one per id).
    """
    from apps.core.models import Contact, Report
    from apps.core.services import report_use
    user = Contact.objects.filter(pk=params.get('_acting_user_id')).first()
    report = Report.objects.filter(pk=params['report_id']).first() if params.get('report_id') else None
    ids = params.get('ids') or ([params['record_id']] if params.get('record_id') else [])
    try:
        ids = [int(i) for i in ids]
    except (TypeError, ValueError):
        raise ValueError('ids and record_id are record ids')
    count = int(params.get('count') or len(ids))
    report_use.record(report, user, output='print', model=str(params.get('model') or ''), count=count,
                      ids=ids, key=str(params.get('report') or ''))
    return {'logged': True, 'count': count}


def _get_orphan_counts(params: dict) -> dict:
    """Admin dashboard: orphan record counts by table.

    Returns list of models with null or dangling FK counts.
    Only includes relationships with orphans > 0.
    """
    from apps.core.services.record_orphans import get_orphan_counts
    results = get_orphan_counts()
    return {
        'orphans': results,
        'total_orphans': sum(r['total_orphans'] for r in results),
        'tables_with_orphans': len(results),
    }


def _get_orphan_detail(params: dict) -> dict:
    """Admin dashboard: list actual orphan records for a model.

    Params:
        app: Django app label (e.g. 'transactions')
        model: model name (e.g. 'OrderLine')
        fk_field: FK field name (e.g. 'order_id')
        type: 'null', 'dangling', or 'all' (default 'all')
        limit: max records (default 100)
        offset: pagination offset (default 0)
    """
    from apps.core.services.record_orphans import get_orphan_detail

    app = params.get('app', '')
    model = params.get('model', '')
    fk_field = params.get('fk_field', '')
    if not app or not model or not fk_field:
        raise ValueError("app, model, and fk_field are required")

    return get_orphan_detail(
        child_app=app,
        child_model_name=model,
        fk_field=fk_field,
        orphan_type=params.get('type', 'all'),
        limit=int(params.get('limit', 100)),
        offset=int(params.get('offset', 0)),
    )


def _file_small_sting(params: dict) -> dict:
    """File a Small-Sting: a fine a customer assesses on us for an unresolved problem.

    The complaint (an Action, as the person filing), its payable (a small_sting Receipt owed
    to the filer, $1.72 unless ``amount`` is given) and its journal (Dr 6550 / Cr 2230), in
    one transaction — apps/accounts/services/small_sting.py (Bill, 2026-10-22).

    Params:
        complaint: text description of the problem
        severity: 1-5 (1=minor annoyance, 5=business-stopping)
        amount: the sting's value (optional, default 1.72; with a class it must match the class)
        class: one of the company's sting classes (company profile config.small_stings.classes),
            which sets the amount and whether the payable waits for staff review (optional)
        model_name: which model/area the complaint is about (optional)
        record_id: specific record ID if applicable (optional)
        contact_id: who is filing (optional, defaults to the signed-in person) — the payee
    """
    from apps.accounts.services.small_sting import file_small_sting
    return file_small_sting(
        _acting_actor(params), complaint=params.get('complaint', ''),
        severity=params.get('severity', 3), model_name=params.get('model_name', ''),
        record_id=params.get('record_id', ''), contact_id=params.get('contact_id'),
        amount=params.get('amount'), sting_class_key=params.get('class', ''))


def _approve_small_sting(params: dict) -> dict:
    """Staff approve a sting under review; its payable may then be paid in cash.

    Params: action_id (the STING- Action) or receipt_id (its payable); note (optional).
    """
    from apps.accounts.services.small_sting import approve_small_sting
    return approve_small_sting(_acting_actor(params), action_id=params.get('action_id'),
                               receipt_id=params.get('receipt_id'), note=params.get('note', ''))


def _reject_small_sting(params: dict) -> dict:
    """Staff reject a sting under review: its journal is reversed and its payable closed,
    with nothing deleted.

    Params: action_id or receipt_id; reason (required).
    """
    from apps.accounts.services.small_sting import reject_small_sting
    return reject_small_sting(_acting_actor(params), action_id=params.get('action_id'),
                              receipt_id=params.get('receipt_id'), reason=params.get('reason', ''))


def _acting_actor(params):
    """The person running a command, as the door's Actor. A command that writes through
    the door needs someone to write as; none is a refusal, not a system write."""
    from apps.core.models import Contact
    from apps.core.services.door import Actor, Refused
    user_id = params.get('_acting_user_id')
    user = Contact.objects.filter(pk=user_id).first() if user_id else None
    if user is None:
        raise Refused(403, 'no_acting_user', 'This command writes records; sign in to run it.')
    return Actor(user=user, kind='user', source='command')


def _reassign_project(params):
    """Batch reassign actions to a different project.
    params: { action_ids: [int], project_id: int, project_name: str }
    """
    from apps.core.models import Action
    from apps.transactions.models.project import Project

    action_ids = params.get('action_ids', [])
    project_id = params.get('project_id')
    project_name = params.get('project_name', '')

    if not action_ids:
        raise ValueError("action_ids required")
    if not project_id:
        raise ValueError("project_id required")

    project = Project.objects.filter(id=project_id).first()
    if not project:
        raise ValueError(f"project {project_id} not found")

    # Use project name from the record if not supplied
    if not project_name:
        project_name = project.name or project.ida or str(project_id)

    updated = Action.objects.filter(id__in=action_ids).update(
        project_id=project_id,
        project_name=project_name,
    )

    return {
        'updated': updated,
        'project_id': project_id,
        'project_name': project_name,
        'action_ids': action_ids,
    }


# ---------------------------------------------------------------------------
# Frontend flush — bump dt_changed so all browser tabs reload cached data
# ---------------------------------------------------------------------------

def _flush_frontend(params):
    """Bump wc-flush so every open browser tab reloads its cached data. Alice calls this
    after seed_layouts or any Setting change that must reach tabs already open."""
    from apps.core.services.frontend_flush import flush_frontend
    return {'flushed': True, 'dt_changed': flush_frontend()['dt_changed'],
            'message': 'Frontend will reload within 60 seconds (or immediately on next poll)'}


def _get_bootstrap_dt(params):
    """Return the current flush timestamp. The frontend polls this every 60s."""
    from apps.core.models.setting import Setting

    try:
        flush_setting = Setting.objects.filter(ida='wc-flush').first()
        if flush_setting:
            dt = (flush_setting.config or {}).get('dt_changed', 0)
            return {'dt_changed': dt}
    except Exception:
        pass
    return {'dt_changed': 0}


def _door_command(params, verb: str, model_key: str, record_id, payload: dict):
    """Run one of the door's own commands as the person acting (verbs.run_command): it checks the
    record is theirs to see and their role edits the model, locks it, and runs its hooks."""
    from apps.core.services.verbs import run_command
    return run_command(_acting_actor(params), verb, model_key, int(record_id), payload)


#: What each operations write changes, so the door can check it first (row 9, 2026-11-29):
#: (model, the param naming the record or a list of them, required[, 'see']). Each record must be
#: one the person acting sees and their role edits, within its edit scope, and is locked for the
#: action; with 'see', only seen (a record the action reads, not changes). `None` as the model
#: means the param itself names the model (close_transaction's model_name). A create also needs
#: the role's create right on the model (DOOR_CREATES).
DOOR_TARGETS = {
    "spawn_workorder": [('order', 'order_id', True)],
    "record_production_action": [('order', 'order_id', True)],
    "fulfill_backorder": [('action', 'action_id', True)],
    "create_serial_on_receive": [('item', 'item_id', True), ('purchase', 'purchase_id', False)],
    "update_vendor_scorecard": [('vendor', 'vendor_id', True)],
    "create_draft_purchase": [('vendor', 'vendor_id', True)],
    "recalculate_totals": [(None, 'transaction_id', True)],
    "close_transaction": [(None, 'id', True)],
    "clone_record": [(None, 'record_id', True)],
    # Every action moved must be one they may edit; the project only one they can see.
    "reassign_project": [('action', 'action_ids', True), ('project', 'project_id', True, 'see')],
}
DOOR_CREATES = {
    "create_draft_purchase": 'purchase',
    "clone_record": None,            # the model it clones
}


def _door_gate(action_name: str, params: Dict[str, Any]) -> None:
    """The door's record checks for an operations write, before its handler runs; raises Refused.
    Locks the target rows: the caller holds the transaction."""
    from django.db.models import Q
    from apps.core.services.door import Refused, resolve_model
    from apps.core.services.record_serialize import visible_queryset
    from apps.core.services.role_filter import can_create, get_edit_filters, get_user_filter_config
    actor = _acting_actor(params)
    for target in DOOR_TARGETS.get(action_name, ()):
        model_key, param, required = target[:3]
        see_only = len(target) > 3 and target[3] == 'see'
        raw = params.get(param)
        if raw in (None, '', []):
            if required:
                raise Refused(400, 'record_required', f'{action_name} needs {param}.', param)
            continue
        try:
            ids = sorted({int(v) for v in (raw if isinstance(raw, (list, tuple)) else [raw])})
        except (TypeError, ValueError):
            raise Refused(400, 'invalid_id', f'{param} must be record ids.', param)
        model_key = model_key or params.get('model_name')
        try:
            model_cls, model_key, _norm = resolve_model(model_key or '')
        except Refused:
            raise
        except Exception:
            raise Refused(400, 'invalid_model', f'"{model_key}" is not a model.', model_key)
        rows = visible_queryset(model_key, actor=actor)[1].filter(pk__in=ids)
        missing = sorted(set(ids) - set(rows.values_list('pk', flat=True)))
        if missing:
            raise Refused(404, 'not_found', f'{model_key} {", ".join(f"#{m}" for m in missing)} not found.',
                          {'model_name': model_key, 'ids': missing})
        if see_only:
            continue
        if not (get_user_filter_config(actor, model_key) or {}).get('edit'):
            raise Refused(403, 'edit_not_permitted', f'Your role may not change {model_key} records.', model_key)
        edit_filters = get_edit_filters(actor, model_key)
        if edit_filters:
            allowed = set(rows.filter(Q(**edit_filters)).values_list('pk', flat=True))
            refused = sorted(set(ids) - allowed)
            if refused:
                raise Refused(403, 'edit_filter_denied',
                              f'You can only change {model_key} records assigned to you; not '
                              f'{", ".join(f"#{r}" for r in refused)}.', {'model_name': model_key, 'ids': refused})
        list(model_cls.objects.select_for_update().filter(pk__in=ids).values_list('pk', flat=True))
    if action_name in DOOR_CREATES:
        creates = DOOR_CREATES[action_name] or params.get('model_name')
        if not can_create(actor, creates):
            raise Refused(403, 'create_not_permitted', f'Your role may not create {creates} records.', creates)


_ACTION_DISPATCH = {
    "file_small_sting": _file_small_sting,
    "approve_small_sting": _approve_small_sting,
    "reject_small_sting": _reject_small_sting,
    "get_orphan_counts": _get_orphan_counts,
    "get_orphan_detail": _get_orphan_detail,
    "get_journal_exceptions": lambda params: __import__(
        'apps.accounts.services.accounting_dashboard',
        fromlist=['get_journal_exceptions']
    ).get_journal_exceptions(
        year=int(params['year']) if params.get('year') else None,
        month=int(params['month']) if params.get('month') else None,
    ),
    "force_to_balance": lambda params: __import__(
        'apps.accounts.services.journalize',
        fromlist=['force_to_balance']
    ).force_to_balance(
        source_id=int(params['source_id']),
        source_model=params['source_model'],
        user_statement=params['user_statement'],
        forced_by=int(params['forced_by']) if params.get('forced_by') else None,
        adjustment_account=params.get('adjustment_account', ''),
    ),
    "get_sales_pipeline": lambda params: __import__(
        'apps.transactions.services.pipeline_report',
        fromlist=['get_sales_pipeline']
    ).get_sales_pipeline(
        year=int(params['year']) if params.get('year') else None,
        month=int(params['month']) if params.get('month') else None,
        months=int(params.get('months', 1)),
        customer_id=int(params['customer_id']) if params.get('customer_id') else None,
    ),
    "get_cash_conversion": lambda params: __import__(
        'apps.accounts.services.cash_conversion',
        fromlist=['get_cash_conversion']
    ).get_cash_conversion(
        year=int(params['year']) if params.get('year') else None,
        month=int(params['month']) if params.get('month') else None,
    ),
    "get_inventory_velocity": lambda params: __import__(
        'apps.products.services.inventory.inventory_velocity',
        fromlist=['get_inventory_velocity']
    ).get_inventory_velocity(
        year=int(params['year']) if params.get('year') else None,
        month=int(params['month']) if params.get('month') else None,
        category=params.get('category'),
    ),
    "get_item_by_ida": lambda params: __import__(
        'apps.products.services.inventory.inventory_flight_sim',
        fromlist=['get_item_by_ida']
    ).get_item_by_ida(
        ida=params['ida'],
    ),
    "get_item_flight_state": lambda params: __import__(
        'apps.products.services.inventory.inventory_flight_sim',
        fromlist=['get_item_flight_state']
    ).get_item_flight_state(
        item_id=int(params['item_id']),
    ),
    "get_sim_header_defaults": lambda params: __import__(
        'apps.products.services.inventory.inventory_flight_sim',
        fromlist=['sim_header_defaults']
    ).sim_header_defaults(),
    "get_flight_transactions": lambda params: __import__(
        'apps.products.services.inventory.inventory_flight_sim',
        fromlist=['get_flight_transactions']
    ).get_flight_transactions(
        item_id=int(params['item_id']),
        since=int(params['since']) if params.get('since') else None,
    ),
    "get_flight_by_invoice": lambda params: __import__(
        'apps.products.services.inventory.inventory_flight_sim',
        fromlist=['get_flight_by_invoice']
    ).get_flight_by_invoice(
        invoice_ida=str(params['invoice_ida']),
    ),
    "get_collections_dashboard": lambda params: __import__(
        'apps.accounts.services.collections_dashboard',
        fromlist=['get_collections_dashboard']
    ).get_collections_dashboard(),
    "get_customer_health": lambda params: __import__(
        'apps.accounts.services.collections_dashboard',
        fromlist=['get_customer_health']
    ).get_customer_health(params.get('customer_id')),
    "export_vcard": lambda params: __import__(
        'apps.core.services.contact_vcard',
        fromlist=['export_vcard']
    ).export_vcard(params),
    "export_vcards": lambda params: __import__(
        'apps.core.services.contact_vcard',
        fromlist=['export_vcards']
    ).export_vcards(params),
    "generate_kanban_projects": _generate_kanban_projects,
    "get_receivable_aging": _get_receivable_aging,
    "get_summary_by_period": _get_summary_by_period,
    "get_sales_by_customer_month": _get_sales_by_customer_month,
    "get_sales_by_manufacturer_month": _get_sales_by_manufacturer_month,
    "get_sales_by_customer_year": _get_sales_by_customer_year,
    "get_inventory_usage_by_month": _get_inventory_usage_by_month,
    "get_inventory_yearly_summary": _get_inventory_yearly_summary,
    "get_report_registry": _get_report_registry,
    "execute_report": _execute_report,
    "log_report_print": _log_report_print,
    "get_held_documents": _get_held_documents,
    "export_report": _export_report,
    # ── Order Production (GAP-01) ──
    "spawn_workorder": lambda p: __import__('apps.transactions.services.production_fulfill', fromlist=['spawn_workorder']).spawn_workorder(p['order_id']),
    "record_production_action": lambda p: __import__('apps.transactions.services.production_fulfill', fromlist=['record_production_action']).record_production_action(p['order_id'], p['action_text'], p.get('assigned_to')),
    # Thin callers of the door commands order~complete and order~ship (services/order_commands.py).
    "complete_order": lambda p: _door_command(p, 'complete', 'order', p['order_id'],
                                              {k: p[k] for k in ('confirm_open_lines',) if k in p}),
    # ── Backorder Management (GAP-04) ──
    "get_open_backorders": lambda p: __import__('apps.transactions.services.fulfillment.fulfillment_backorder', fromlist=['get_open_backorders']).get_open_backorders(p.get('item_id')),
    "fulfill_backorder": lambda p: __import__('apps.transactions.services.fulfillment.fulfillment_backorder', fromlist=['fulfill_backorder']).fulfill_backorder(p['action_id'], p['qty_fulfilled']),
    "get_backorder_summary": lambda p: __import__('apps.transactions.services.fulfillment.fulfillment_backorder', fromlist=['get_backorder_summary_by_item']).get_backorder_summary_by_item(),
    # ── Inventory Stacks FIFO/LIFO (GAP-02) ──
    # One name, one meaning: get_inventory_summary is the commerce dashboard's (above); this is one item's.
    "get_item_inventory_summary": lambda p: __import__('apps.products.services.inventory.inventory_stacks', fromlist=['get_item_inventory_summary']).get_item_inventory_summary(p['item_id'], p.get('warehouse_id')),
    # ── Serial Lifecycle (GAP-03) ──
    "create_serial_on_receive": lambda p: __import__('apps.products.services.serial.serial_lifecycle', fromlist=['create_serial_on_receive']).create_serial_on_receive(p['item_id'], p['serial_number'], p.get('vendor_id'), p.get('purchase_id'), p.get('purchase_line_id'), p.get('unit_cost', '0'), p.get('warehouse_id'), p.get('model_ida', '')),
    # Thin callers of serial~issue and serial~return (services/serial/serial_commands.py).
    "assign_serial_on_ship": lambda p: _door_command(p, 'issue', 'serial', p['serial_id'], {
        k: p[k] for k in ('customer_id', 'invoice_id', 'invoice_line_id', 'warranty_months') if k in p}),
    "return_serial": lambda p: _door_command(p, 'return', 'serial', p['serial_id'], {
        k: p[k] for k in ('reason', 'warehouse_id') if k in p}),
    "get_serial_history": lambda p: __import__('apps.products.services.serial.serial_lifecycle', fromlist=['get_serial_history']).get_serial_history(p['serial_id']),
    "find_serials_by_customer": lambda p: __import__('apps.products.services.serial.serial_lifecycle', fromlist=['find_serials_by_customer']).find_serials_by_customer(p['customer_id']),
    # ── Campaigns: the support.Campaign records (apps/support/services/campaigns). A campaign is made,
    #    costed and closed through its door; a record names one in source_name. ──
    "tally_campaigns": lambda p: {'tallied': __import__('apps.support.services.campaigns', fromlist=['recount_all']).recount_all(p.get('ids'))},
    # ── Journalize: a record posts through its door command, POST /wcapi/<model>/<id>/journalize/
    #    (journal_commands). The Journalize report's run posts the ticked rows, each through that
    #    door on its own (Bill, 2026-11-07: never automatic — a person chooses and posts). ──
    "journalize_selected": lambda p: __import__('apps.accounts.services.journalize_report', fromlist=['post_selected']).post_selected(_acting_actor(p), p['model'], p.get('ids') or [], p.get('options') or {}),
    # ── Cash Pending (One Path) ──
    "apply_cash_to_invoice": lambda p: __import__('apps.transactions.services.cash.cash_pending', fromlist=['apply_cash_to_invoice']).apply_cash_to_invoice(p['cash_id'], p['invoice_id'], p['amount'], p.get('reason', ''), p.get('contact_id'), acted_by=p.get('_acting_user_id')),
    "apply_pending_cash_entries": lambda p: __import__('apps.transactions.services.cash.cash_pending', fromlist=['apply_pending_for_invoice']).apply_pending_for_invoice(p['invoice_id']),
    "apply_cash_to_receipt": lambda p: __import__('apps.transactions.services.cash.cash_pending_receipt', fromlist=['apply_cash_to_receipt']).apply_cash_to_receipt(p['cash_id'], p['receipt_id'], p['amount'], p.get('reason', ''), acted_by=p.get('_acting_user_id')),
    "unapply_cash_application": lambda p: __import__('apps.transactions.services.cash.cash_pending', fromlist=['unapply_cash_application']).unapply_cash_application(p['pending_id'], p.get('reason', '')),
    "transfer_credit": lambda p: __import__('apps.transactions.services.cash.cash_pending', fromlist=['transfer_credit']).transfer_credit(p['credit_invoice_id'], p['invoice_id'], p['amount'], p.get('reason', '')),
    # ── Commission ──
    "populate_commission": lambda p: __import__('apps.transactions.services.pricing.commission_compute', fromlist=['populate_transaction_commission']).populate_transaction_commission(p['transaction_id'], p['model_name']),
    "accrue_commission": lambda p: __import__('apps.transactions.services.pricing.commission_compute', fromlist=['accrue_commission']).accrue_commission(p['transaction_id'], p['model_name']),
    "get_commission_report": lambda p: __import__('apps.transactions.services.pricing.commission_compute', fromlist=['get_commission_report']).get_commission_report(p['period_start'], p['period_end'], p.get('rep_id'), p.get('model_name', 'invoice')),
    # ── Vendor Scorecard ──
    "compute_vendor_scorecard": lambda p: __import__('apps.orgs.services.vendor_scorecard', fromlist=['compute_vendor_scorecard']).compute_vendor_scorecard(p['vendor_id'], p.get('period_days', 90)),
    "update_vendor_scorecard": lambda p: __import__('apps.orgs.services.vendor_scorecard', fromlist=['update_vendor_scorecard']).update_vendor_scorecard(p['vendor_id']),
    "get_all_vendor_scores": lambda p: __import__('apps.orgs.services.vendor_scorecard', fromlist=['get_all_vendor_scores']).get_all_vendor_scores(),
    # ── Suggest Purchase ──
    "get_items_below_reorder": lambda p: __import__('apps.products.services.suggest_purchase', fromlist=['get_items_below_reorder']).get_items_below_reorder(p.get('warehouse_id')),
    "suggest_purchase_orders": lambda p: __import__('apps.products.services.suggest_purchase', fromlist=['suggest_purchase_orders']).suggest_purchase_orders(p.get('warehouse_id')),
    "create_draft_purchase": lambda p: __import__('apps.products.services.suggest_purchase', fromlist=['create_draft_purchase']).create_draft_purchase(p['vendor_id'], p['items']),
    # ── Credit Check ──
    "check_credit_limit": lambda p: __import__('apps.transactions.services.validate_credit', fromlist=['check_credit_limit']).check_credit_limit(p['customer_id'], p.get('new_amount', 0)),
    "acknowledge_credit_override": lambda p: __import__('apps.transactions.services.validate_credit', fromlist=['acknowledge_credit_override']).acknowledge_credit_override(p['transaction_id'], p['model_name'], p['contact_id'], p.get('reason', '')),
    # ── Manufacturer Rebate (ORG-07) ──
    "accrue_manufacturer_rebate": lambda p: __import__('apps.orgs.services.rebate_accrual', fromlist=['accrue_manufacturer_rebate']).accrue_manufacturer_rebate(p['manufacturer_id'], p.get('period_start_ms'), p.get('period_end_ms')),
    "get_rebate_summary": lambda p: __import__('apps.orgs.services.rebate_accrual', fromlist=['get_rebate_summary']).get_rebate_summary(),
    # ── MAP Enforcement (ORG-08) ──
    "check_map_violation": lambda p: __import__('apps.products.services.price_map_enforce', fromlist=['check_map_violation']).check_map_violation(p['item_id'], p['sell_price']),
    "check_order_map_violations": lambda p: __import__('apps.products.services.price_map_enforce', fromlist=['check_order_map_violations']).check_order_map_violations(p['order_id']),
    "get_map_violations_report": lambda p: __import__('apps.products.services.price_map_enforce', fromlist=['get_map_violations_report']).get_map_violations_report(p.get('period_days', 30)),
    # ── Pricing Engine ──
    "price_lines": lambda p: __import__('apps.products.services.price_resolver', fromlist=['price_lines']).price_lines(p['items'], customer_id=p.get('customer_id'), level=p.get('price_level')),
    "resolve_price": lambda p: __import__('apps.products.services.price_resolver', fromlist=['resolve_price']).resolve_price(p['item_id'], customer_id=p.get('customer_id'), qty=p.get('qty', 1), level=p.get('price_level')).as_dict(),
    "resolve_cost": lambda p: __import__('apps.products.services.price_resolver', fromlist=['resolve_cost']).resolve_cost(p['item_id'], basis=p.get('basis')).as_dict(),
    "get_price_matrix": lambda p: __import__('apps.products.services.price_resolver', fromlist=['get_price_matrix']).get_price_matrix(p['item_id']),
    "apply_line_pricing": lambda p: __import__('apps.products.services.price_resolver', fromlist=['apply_line_pricing']).apply_line_pricing(p['model_name'], p['line_id'], p.get('customer_id'), p.get('qty')),
    # ── Tax Calculation ──
    # calculate_transaction_tax removed — use recalculate_totals (single engine)
    "lookup_tax_jurisdiction": lambda p: __import__('apps.transactions.services.pricing.tax_resolve', fromlist=['lookup_tax_jurisdiction']).lookup_tax_jurisdiction(zip_code=p.get('zip_code', ''), state=p.get('state', ''), jurisdiction_id=int(p.get('jurisdiction_id') or 0)) or {},
    "get_tax_jurisdictions": lambda p: __import__('apps.accounts.services.tax_calculation', fromlist=['get_tax_jurisdictions']).get_tax_jurisdictions(),
    # ── Totals Recalculation ──
    "recalculate_totals": lambda p: __import__('apps.transactions.services.pricing.totals_compute', fromlist=['recalculate_totals']).recalculate_totals(p['transaction_id'], p['model_name']),
    "recalculate_line": lambda p: __import__('apps.transactions.services.pricing.totals_compute', fromlist=['recalculate_line']).recalculate_line(p['line_id'], p['model_name']),
    # ── Agent Message Bus ──
    "send_agent_message": lambda p: __import__('apps.core.services.agent_bus', fromlist=['send_to_bus']).send_to_bus(p.get('from', 'alice'), p['to'], p['subject'], p.get('body', ''), p.get('priority', 0), p.get('category'), p.get('context')),
    "check_agent_inbox": lambda p: __import__('apps.core.services.agent_bus', fromlist=['check_inbox']).check_inbox(p.get('agent', 'alice'), p.get('unread_only', True)),
    # ── Report Generation ──
    "render_report": lambda p: __import__('apps.core.services.render_report', fromlist=['render_report_action']).render_report_action(p['report_name'], p['model_name'], p.get('record_id'), p.get('filters'), p.get('format', 'pdf')),
    "get_available_reports": lambda p: __import__('apps.core.services.render_report', fromlist=['get_available_reports']).get_available_reports(p.get('model_name')),
    # ── User Pattern Tracking (Alice coaching) ──
    "log_user_navigation": lambda p: __import__('apps.ai_assistant.services.user_patterns', fromlist=['log_user_navigation']).log_user_navigation(p['contact_id'], p['entries']),
    "analyze_user_patterns": lambda p: __import__('apps.ai_assistant.services.user_patterns', fromlist=['analyze_user_patterns']).analyze_user_patterns(p['contact_id']),
    "get_all_user_patterns": lambda p: __import__('apps.ai_assistant.services.user_patterns', fromlist=['get_all_user_patterns']).get_all_user_patterns(),
    "save_alice_observation": lambda p: __import__('apps.ai_assistant.services.user_patterns', fromlist=['save_alice_observation']).save_alice_observation(p['contact_id'], p['observation'], p.get('category', 'workflow')),
    "log_user_search": lambda p: __import__('apps.ai_assistant.services.user_patterns', fromlist=['log_user_search']).log_user_search(p['contact_id'], p['model'], p['search_term'], p.get('result_count', 0)),
    "analyze_search_patterns": lambda p: __import__('apps.ai_assistant.services.user_patterns', fromlist=['analyze_search_patterns']).analyze_search_patterns(),
    "promote_search_preset": lambda p: __import__('apps.ai_assistant.services.user_patterns', fromlist=['promote_search_preset']).promote_search_preset(p['model'], p['term'], p.get('label', '')),
    # ── Code Standards (Alice enforcement) ──
    "scan_code_standards": lambda p: __import__('apps.ai_assistant.services.watch_code', fromlist=['scan_directory']).scan_directory(p.get('directory'), p.get('file_type', '.tsx')),
    "scan_changed_files": lambda p: __import__('apps.ai_assistant.services.watch_code', fromlist=['scan_changed_files']).scan_changed_files(p['files']),
    "get_migration_report": lambda p: __import__('apps.ai_assistant.services.watch_code', fromlist=['get_migration_report']).get_migration_report(),
    # ── Document Conversion Chain ──
    "get_conversion_history": lambda p: __import__('apps.transactions.services.convert.convert', fromlist=['get_conversion_history']).get_conversion_history(p['transaction_id'], p['model_name']),
    # ── Shipping / Packing Workflow ──
    # Thin callers of order~pick and order~pack (services/order_commands.py).
    "generate_pick_list": lambda p: _door_command(p, 'pick', 'order', p['order_id'], {})['lines'],
    "confirm_pack": lambda p: _door_command(p, 'pack', 'order', p['order_id'],
                                            {'packed_lines': p.get('packed_lines') or []}),
    "ship_order": lambda p: _door_command(p, 'ship', 'order', p['order_id'],
                                          {k: p[k] for k in ('shipping_data', 'contact_id') if k in p}),
    "get_shipment_status": lambda p: __import__('apps.transactions.services.fulfillment.fulfillment_ship', fromlist=['get_shipment_status']).get_shipment_status(p['order_id']),
    # ── Carrier API (rates, labels, tracking) ──
    "get_shipping_rates": lambda p: _carrier_action('get_rates', p),
    "create_carrier_shipment": lambda p: _carrier_action('create_shipment', p),
    "track_shipment": lambda p: _carrier_action('track', p),
    "validate_ship_address": lambda p: _carrier_action('validate_address', p),
    "cancel_carrier_shipment": lambda p: _carrier_action('cancel_shipment', p),
    # ── EOM (End of Month) Close ──
    "run_eom_close": lambda p: __import__('apps.accounts.services.period_close', fromlist=['run_eom_close']).run_eom_close(p['period_year'], p['period_month'], p.get('contact_id')),
    "get_eom_status": lambda p: __import__('apps.accounts.services.period_close', fromlist=['get_eom_status']).get_eom_status(p['period_year'], p['period_month']),
    "reopen_period": lambda p: __import__('apps.accounts.services.period_close', fromlist=['reopen_period']).reopen_period(p['period_year'], p['period_month'], p['contact_id'], p['reason']),
    # ── Letter / Email Template (Mail Merge) ──
    "merge_template": lambda p: __import__('apps.communications.services.mail_merge', fromlist=['merge_template']).merge_template(p['template_id'], p['record_model'], p['record_id']),
    "preview_merge": lambda p: __import__('apps.communications.services.mail_merge', fromlist=['preview_merge']).preview_merge(p['template_id'], p['record_model'], p['record_id']),
    "send_email": lambda p: __import__('apps.communications.services.mail_merge', fromlist=['send_email']).send_email(p['template_id'], p['record_model'], p['record_id'], p.get('to_email'), p.get('contact_id')),
    "bulk_send": lambda p: __import__('apps.communications.services.mail_merge', fromlist=['bulk_send']).bulk_send(p['template_id'], p['record_model'], p['record_ids']),
    "get_available_templates": lambda p: __import__('apps.communications.services.mail_merge', fromlist=['get_available_templates']).get_available_templates(p.get('model_name')),
    # ── Clone / Duplicate ──
    "clone_record": lambda p: __import__('apps.core.services.record_clone', fromlist=['clone_record']).clone_record(p['model_name'], p['record_id'], p.get('include_children', True), p.get('contact_id')),
    # ── Inventory Pending (ONE PATH — Pending.try_apply on save) ──
    "get_pending_for_item": lambda p: list(
        __import__('apps.core.models', fromlist=['Pending']).Pending.objects.filter(
            model_name='item', record_id=str(p['item_id']),
        ).order_by('-dt_created').values('id', 'purpose', 'changes', 'dt_processed', 'dt_created')[:50]
    ),
    # ── Field Change Requests ──
    "request_field_change": lambda p: __import__('apps.ai_assistant.services.field_change_requests', fromlist=['request_field_change']).request_field_change(p.get('model',''), p.get('field',''), p.get('change_type','select'), p.get('values_source','static'), p.get('options'), p.get('query_model',''), p.get('query_field',''), p.get('query_filter',''), p.get('setting_name',''), p.get('reason',''), p.get('field_label',''), p.get('contact_id')),
    "approve_field_change": lambda p: __import__('apps.ai_assistant.services.field_change_requests', fromlist=['approve_field_change']).approve_field_change(p['action_id'], p['contact_id']),
    # ── UI Configuration (config.ui on Contact) ──
    "save_ui_config": lambda p: __import__('apps.core.services.ui_config', fromlist=['save_ui_config']).save_ui_config(p.get('config_ui', {}), p.get('_acting_user_id') or p.get('contact_id')),
    "get_ui_config": lambda p: __import__('apps.core.services.ui_config', fromlist=['get_ui_config']).get_ui_config(p.get('_acting_user_id') or p.get('contact_id')),
    "save_wcui_prefs": lambda p: __import__('apps.core.services.ui_config', fromlist=['save_ui_config']).save_ui_config(p.get('prefs', {}), p.get('_acting_user_id') or p.get('contact_id')),  # legacy alias
    # ── Dedup (any model) ──
    "find_duplicates": lambda p: __import__('apps.core.services.record_dedup', fromlist=['find_duplicates']).find_duplicates(p['model'], p.get('match_fields', ['name_first+name_last']), p.get('limit', 500)),
    "merge_records": lambda p: __import__('apps.core.services.record_dedup', fromlist=['merge_records']).merge_records(p['model'], p['winner_id'], p['loser_ids'], p.get('merge_strategy', 'fill_empty')),
    "journal_dedup_delete": lambda p: __import__('apps.core.services.record_dedup', fromlist=['journal_delete']).journal_delete(p['model'], p['record_ids']),
    # ── Feature Lifecycle (Alice + Allie + Andi) ──
    "lifecycle_record": lambda p: __import__('apps.core.services.action_lifecycle', fromlist=['lifecycle_record']).lifecycle_record(p),
    # ── Dashboard Batch Counts ──
    "get_dashboard_counts": lambda p: __import__('apps.core.services.dashboard.dashboard_counts', fromlist=['get_dashboard_counts']).get_dashboard_counts(p),
    # ── Report Parade (Alice onboarding) ──
    "start_parade": lambda p: __import__('apps.core.services.report_parade', fromlist=['build_parade_manifest']).build_parade_manifest(p.get('report_ids'), p.get('base_url', 'http://localhost:8000')),
    "save_parade_feedback": lambda p: __import__('apps.core.services.report_parade', fromlist=['save_parade_feedback']).save_parade_feedback(p['report_id'], p['feedback'], p.get('notes', ''), p.get('user_id')),
    # ── CodeMap Architecture API ──
    "get_architecture_node": lambda p: __import__('apps.core.services.codemap', fromlist=['get_architecture_node']).get_architecture_node(p),
    "get_architecture_map": lambda p: __import__('apps.core.services.codemap', fromlist=['get_architecture_map']).get_architecture_map(p),
    "get_architecture_svg": lambda p: __import__('apps.core.services.codemap', fromlist=['get_architecture_svg']).get_architecture_svg(p),
    "list_architecture_flowcharts": lambda p: __import__('apps.core.services.codemap', fromlist=['list_architecture_flowcharts']).list_architecture_flowcharts(p),
    # ── Address formatting/validation ──
    "format_address": lambda p: __import__('apps.core.services.format_address', fromlist=['format_address_full']).format_address_full(**p),
    "validate_address": lambda p: __import__('apps.core.services.format_address', fromlist=['validate_and_format']).validate_and_format(type('Addr', (), p)()),
    # ── Contact Health ──
    "get_contact_health": lambda p: __import__('apps.core.services.contact_health', fromlist=['get_contact_health']).get_contact_health(p),
    # ── Action Horizon ──
    # ── Dashboard card summaries ──
    "get_action_summary": lambda p: __import__('apps.core.services.action_report', fromlist=['get_action_summary']).get_action_summary(p),
    "get_item_summary": lambda p: __import__('apps.core.services.dashboard.dashboard_item', fromlist=['get_item_summary']).get_item_summary(p),
    "get_inventory_log_check": lambda p: __import__('apps.products.services.inventory.log_check', fromlist=['reconcile_inventory_log']).reconcile_inventory_log(int(p.get('days', 30))),
    "get_customer_summary": lambda p: __import__('apps.core.services.dashboard.dashboard_customer', fromlist=['get_customer_summary']).get_customer_summary(p),
    "get_vendor_summary": lambda p: __import__('apps.core.services.dashboard.dashboard_vendor', fromlist=['get_vendor_summary']).get_vendor_summary(p),
    "get_rep_summary": lambda p: __import__('apps.core.services.dashboard.dashboard_rep', fromlist=['get_rep_summary']).get_rep_summary(p),
    "get_pending_summary": lambda p: __import__('apps.core.services.dashboard.dashboard_pending', fromlist=['get_pending_summary']).get_pending_summary(p),
    "get_dbsr_health": lambda p: __import__('apps.core.services.dashboard.dashboard_dbsr', fromlist=['get_dbsr_health']).get_dbsr_health(p),
    "get_email_health": lambda p: __import__('apps.core.services.dashboard.dashboard_email', fromlist=['get_email_health']).get_email_health(p),
    # ── Dashboard cards (DDCard): the server computes the figure ──
    "dd_card_metrics": lambda p: __import__('apps.core.services.dashboard.dd_card_metrics', fromlist=['card_metrics']).card_metrics(p, _acting_actor(p)),
    # ── Commerce Dashboard ──
    "get_sales_dashboard": lambda p: __import__('apps.core.services.dashboard.dashboard_commerce', fromlist=['get_sales_dashboard']).get_sales_dashboard(p),
    "get_purchasing_dashboard": lambda p: __import__('apps.core.services.dashboard.dashboard_commerce', fromlist=['get_purchasing_dashboard']).get_purchasing_dashboard(p),
    "get_inventory_summary": lambda p: __import__('apps.core.services.dashboard.dashboard_commerce', fromlist=['get_inventory_summary']).get_inventory_summary(p),
    "get_velocity_report": lambda p: __import__('apps.core.services.dashboard.dashboard_commerce', fromlist=['get_velocity_report']).get_velocity_report(p),
    "get_accounting_dashboard": lambda p: __import__('apps.core.services.dashboard.dashboard_commerce', fromlist=['get_accounting_dashboard']).get_accounting_dashboard(p),
    # ── Batch Reassign Project ──
    "reassign_project": lambda p: _reassign_project(p),
    # ── Admin Tools (management commands via Report records) ──
    "run_admin_tool": _run_admin_tool,
    # ── Support Q&A (search → ask → answer → score → escalate) ──
    "search_support_qa": lambda p: __import__('apps.ai_assistant.services.support_qa', fromlist=['search_qa']).search_qa(p),
    "ask_support_qa": lambda p: __import__('apps.ai_assistant.services.support_qa', fromlist=['ask_qa']).ask_qa(p),
    "answer_support_qa": lambda p: __import__('apps.ai_assistant.services.support_qa', fromlist=['answer_qa']).answer_qa(p),
    "score_support_qa": lambda p: __import__('apps.ai_assistant.services.support_qa', fromlist=['score_qa']).score_qa(p),
    "escalate_support_qa": lambda p: __import__('apps.ai_assistant.services.support_qa', fromlist=['escalate_qa']).escalate_qa(p),
    "post_qa_to_wchq": lambda p: __import__('apps.ai_assistant.services.support_qa', fromlist=['post_qa_to_wchq']).post_qa_to_wchq(p),
    # ── Frontend Cache Flush ──
    "flush_frontend": _flush_frontend,
    "get_bootstrap_dt": _get_bootstrap_dt,
    "get_aged_payables": lambda p: __import__(
        'apps.accounts.services.aged_payables', fromlist=['aged_payables_report']
    ).aged_payables_report(
        as_of_date=__import__('datetime').date.fromisoformat(p['as_of']) if p.get('as_of') else None,
        vendor_ids=[int(p['vendor_id'])] if p.get('vendor_id') else None,
    ),
    "get_cash_forecast": lambda p: __import__(
        'apps.accounts.services.forecast', fromlist=['cash_flow_forecast']
    ).cash_flow_forecast(
        months_ahead=min(max(int(p.get('months', 6)), 1), 24),
    ),
    # Allocation is a person's act, recorded with who and why (Bill, 2026-09-19).
    # The item's own door commands (POST /wcapi/item/<id>/allocate/, /unallocate/): the door
    # checks the item, locks it and names who acted (row 9, 2026-11-29).
    "allocate_inventory": lambda p: _door_command(p, 'allocate', 'item', p['item_id'],
                                                  {k: p.get(k) for k in ('qty', 'reason', 'order_id')}),
    "release_allocation": lambda p: _door_command(p, 'unallocate', 'item', p['item_id'],
                                                  {k: p.get(k) for k in ('qty', 'reason', 'order_id')}),
    "allocation_history": lambda p: __import__(
        'apps.products.services.inventory.inventory_allocate', fromlist=['allocation_history']
    ).allocation_history(int(p['item_id']), limit=int(p.get('limit', 50))),
    "commitment_gaps": lambda p: __import__(
        'apps.products.management.commands.rebuild_commitment_buckets',
        fromlist=['commitment_gaps']
    ).commitment_gaps(item_id=int(p['item_id']) if p.get('item_id') else None),
    # Alice's weekly housekeeping — she raises these and asks; she never acts alone.
    "housekeeping_weekly": lambda p: __import__(
        'apps.transactions.services.housekeeping', fromlist=['weekly_list']
    ).weekly_list(),
    # One door for commitments (Bill, 2026-09-19): cancel, complete and close all
    # release through close_transaction; nothing else writes commitment buckets.
    "close_transaction": lambda p: __import__(
        'apps.transactions.services.close_transaction', fromlist=['close_transaction']
    ).close_transaction(
        p['model_name'], int(p['id']),
        reason=p.get('reason', ''), acted_by=p['_acted_by'],
        status=p.get('status', 'complete'),
    ),
    "stale_commitments": lambda p: __import__(
        'apps.transactions.services.close_transaction', fromlist=['stale_commitments']
    ).stale_commitments(days=int(p.get('days', 30))),
    # The Connection Console (Bill, 2026-11-29): employees read every bundle; admin acts.
    "get_connection_console": lambda p: __import__(
        'apps.sync.services.connection_console', fromlist=['console']
    ).console(p),
    "get_budget_vs_actual": lambda p: __import__(
        'apps.accounts.services.forecast', fromlist=['budget_vs_actual']
    ).budget_vs_actual(
        period=p['period'],
        dt_start=int(p['dt_start']) if p.get('dt_start') else None,
        dt_end=int(p['dt_end']) if p.get('dt_end') else None,
        division=p.get('division', ''),
    ),
}

# ---------------------------------------------------------------------------
# Who may run an action, by role (security audit H1; step one and the full table, row 9,
# Bill 2026-11-29 and the lead's rulings of the same day).
#
# `_manage` handlers did not take an Actor, so the door's gates never applied to them; this table
# is the gate. Bill's rule: people must be able to do their job, so an action is restricted only
# where a reason was found, and every action not named below stays open to the staff roles
# (IsStaffRole). Each group is one named constant, so a ruling changes one line.
#
# The role read is the login's own (access.own_role), never an act-as role: an agent acting as
# accounting does not move money. A refusal names the roles that may.
# ---------------------------------------------------------------------------
#: Who sends paid carrier requests (buy or void postage): the people who ship.
CARRIER_ROLES = ('superuser', 'admin', 'warehouse', 'sales', 'support')
#: Who sends one email to many: admin, sales, support.
BULK_EMAIL_ROLES = ('superuser', 'admin', 'sales', 'support')
#: Admin authority: superuser or a login whose own role is admin.
ADMIN_ROLES = ('superuser', 'admin')

#: Actions that move money or write journals: admin, accounting and superuser.
ACCOUNTS_WRITE_ACTIONS = frozenset({
    "apply_cash_to_invoice", "apply_pending_cash_entries", "apply_cash_to_receipt",
    "unapply_cash_application", "transfer_credit",
    "journalize_selected", "force_to_balance",
    "run_eom_close", "reopen_period",
    "approve_small_sting", "reject_small_sting",
    "populate_commission", "accrue_commission", "accrue_manufacturer_rebate",
})

#: Actions that read accounts (receivables, payables, journals, cash, commissions): employees.
ACCOUNTS_READ_ACTIONS = frozenset({
    "get_collections_dashboard", "get_customer_health", "get_receivable_aging",
    "get_aged_payables", "get_cash_conversion", "get_cash_forecast", "get_budget_vs_actual",
    "get_accounting_dashboard", "get_journal_exceptions", "get_eom_status",
    "get_commission_report", "get_rebate_summary", "check_credit_limit",
})

#: Company decisions any employee may make (Bill, 2026-11-29: a credit override "is an internal
#: company issue"): employees, not rep, agent or portal.
EMPLOYEE_DECISION_ACTIONS = frozenset({
    "acknowledge_credit_override",
})

#: Reports over every customer, vendor or user, with no row scope (ruling 1): employees, no rep.
#: A rep's door scope is their own customers; these return everyone's.
ALL_RECORD_REPORT_ACTIONS = frozenset({
    "get_sales_by_customer_month", "get_sales_by_customer_year", "get_sales_by_manufacturer_month",
    "get_summary_by_period", "get_sales_pipeline", "get_sales_dashboard", "get_customer_summary",
    "get_rep_summary", "find_serials_by_customer", "get_vendor_summary", "get_all_vendor_scores",
    "compute_vendor_scorecard", "get_purchasing_dashboard", "get_map_violations_report",
    "get_inventory_usage_by_month", "get_inventory_yearly_summary", "analyze_user_patterns",
    "get_all_user_patterns", "analyze_search_patterns", "get_pending_summary", "get_dbsr_health",
    "get_email_health", "execute_report", "export_report",
})

#: The whole address book as vCards (ruling 2): employees.
CONTACT_EXPORT_ACTIONS = frozenset({"export_vcard", "export_vcards"})

#: Operations writes — inventory, fulfillment, production, serials, pricing a document (ruling 3):
#: employees plus agent, no rep. Each also writes through the door as the person acting.
OPERATIONS_WRITE_ACTIONS = frozenset({
    "complete_order", "fulfill_backorder", "generate_pick_list", "confirm_pack", "ship_order",
    "allocate_inventory", "release_allocation", "create_serial_on_receive", "assign_serial_on_ship",
    "return_serial", "spawn_workorder", "record_production_action", "close_transaction",
    "create_draft_purchase", "update_vendor_scorecard", "recalculate_totals", "recalculate_line",
    "apply_line_pricing", "lifecycle_record", "clone_record", "reassign_project",
})

#: Carrier requests that spend money (ruling 4).
CARRIER_SPEND_ACTIONS = frozenset({"create_carrier_shipment", "cancel_carrier_shipment"})

#: Email to one person (ruling 5): employees.
EMAIL_ACTIONS = frozenset({"send_email"})
#: Email to many (ruling 5).
BULK_EMAIL_ACTIONS = frozenset({"bulk_send"})

#: Answering and grading support questions, and Alice's observations (rulings 6, 7): employees
#: plus agent.
SUPPORT_WORK_ACTIONS = frozenset({
    "answer_support_qa", "score_support_qa", "escalate_support_qa", "save_alice_observation",
})

#: System tools, and changes others live with that cannot be taken back: admin.
ADMIN_ACTIONS = frozenset({
    "run_admin_tool", "flush_frontend", "scan_code_standards", "scan_changed_files",
    "get_migration_report", "merge_records", "journal_dedup_delete", "approve_field_change",
    "promote_search_preset", "post_qa_to_wchq", "generate_kanban_projects", "get_held_documents",
})

#: (actions, roles, what the refusal calls them) — the one table the gate and its words read.
_ACTION_GROUPS = (
    (ACCOUNTS_WRITE_ACTIONS, ACCOUNTING_ROLES, 'moves money or writes journals'),
    (ACCOUNTS_READ_ACTIONS, EMPLOYEE_ROLES, 'reads the accounts'),
    (EMPLOYEE_DECISION_ACTIONS, EMPLOYEE_ROLES, 'is a company decision'),
    (frozenset({"get_connection_console"}), CONNECTION_CONSOLE_ROLES, 'is the Connection Console, for employees'),
    (ALL_RECORD_REPORT_ACTIONS, EMPLOYEE_ROLES, "reports on every customer's or vendor's records"),
    (CONTACT_EXPORT_ACTIONS, EMPLOYEE_ROLES, 'exports the address book'),
    (OPERATIONS_WRITE_ACTIONS, OPERATIONS_ROLES, 'is operations work'),
    (CARRIER_SPEND_ACTIONS, CARRIER_ROLES, 'buys or voids postage'),
    (EMAIL_ACTIONS, EMPLOYEE_ROLES, 'sends email for the company'),
    (BULK_EMAIL_ACTIONS, BULK_EMAIL_ROLES, 'sends email to many people'),
    (SUPPORT_WORK_ACTIONS, OPERATIONS_ROLES, 'is support work'),
    (ADMIN_ACTIONS, ADMIN_ROLES, 'is an admin tool'),
)

_ACTION_ROLES = {name: roles for actions, roles, _kind in _ACTION_GROUPS for name in actions}
_ACTION_KIND = {name: kind for actions, _roles, kind in _ACTION_GROUPS for name in actions}


def _role_refusal(action_name: str, role) -> Optional[str]:
    """Why this role may not run the action, naming who may; None when it may."""
    allowed = _ACTION_ROLES.get(action_name)
    if allowed is None or role in allowed:
        return None
    who = ', '.join(r for r in allowed if r != 'superuser')
    return (f"'{action_name}' {_ACTION_KIND[action_name]}: it is for {who} (and superuser). "
            f"Your role is {role or 'none'}; ask an admin if your job needs it.")




# ---------------------------------------------------------------------------
# View
# ---------------------------------------------------------------------------

class ManageWcapiView(APIView):
    """Administrative operations via POST { action, params }.

    Every action is staff-only (Bill, 2026-09-28). The handlers never see the Actor, so none
    of them is scoped: a portal login here reached every org's cash and reports (audit
    A4-H-1)."""

    permission_classes = [IsStaffRole]
    http_method_names = ["post", "options", "head"]

    def post(self, request, *args, **kwargs):
        body = request.data or {}
        action_name = body.get("action")
        params = body.get("params") or {}

        if not action_name:
            return api_response(
                success=False,
                status_code=status.HTTP_400_BAD_REQUEST,
                message="missing 'action' field",
                error={"code": "missing_action"},
            )

        # Money and journals go by role (H1 step one): the login's own role, not act-as.
        from apps.core.services.access import own_role
        refusal = _role_refusal(action_name, own_role(getattr(request, 'user', None)))
        if refusal:
            return api_response(
                success=False,
                status_code=status.HTTP_403_FORBIDDEN,
                message=refusal,
                error={"code": "role_required",
                       "details": {"action": action_name, "roles": list(_ACTION_ROLES[action_name])}},
            )

        handler = _ACTION_DISPATCH.get(action_name)
        if handler is None:
            return api_response(
                success=False,
                status_code=status.HTTP_400_BAD_REQUEST,
                message=f"unknown action: {action_name}",
                error={"code": "unknown_action", "details": {"action": action_name}},
            )

        # Who is acting — set by the server, never taken from the client.
        params = dict(params or {})
        params['_acting_user_id'] = request.user.pk if getattr(request, 'user', None) and request.user.is_authenticated else None

        # Who acted, from the login, never from the client (row 9): handlers that record it read this.
        user = getattr(request, 'user', None)
        params['_acted_by'] = (getattr(user, 'email', '') or str(getattr(user, 'pk', ''))) if user else ''

        from django.db import transaction
        from apps.core.services.door import Refused
        try:
            if action_name in DOOR_TARGETS or action_name in DOOR_CREATES:
                with transaction.atomic():
                    _door_gate(action_name, params)
                    result = handler(params)
            else:
                result = handler(params)
        except Refused as refused:
            # A door's refusal is the answer, with its own status and code — not a 500.
            return api_response(success=False, status_code=refused.status,
                                message=refused.message, error=refused.as_error())
        except (ValueError, TypeError) as exc:
            return api_response(
                success=False,
                status_code=status.HTTP_400_BAD_REQUEST,
                message=str(exc),
                error={"code": "invalid_params", "details": {"action": action_name}},
            )
        except Exception as exc:
            logger.exception("manage action %s failed", action_name)
            return api_response(
                success=False,
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                message=f"action '{action_name}' failed: {exc}",
                error={"code": "action_failed", "details": {"action": action_name}},
            )

        if action_name.startswith("get_"):
            _log_report_observation(request, action_name, params, result)

        return api_response(
            data=result,
            message=f"action '{action_name}' completed",
        )
