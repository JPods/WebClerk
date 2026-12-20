"""
End of Month (EOM) Close Service
=================================

Period closing procedure: month-end aging, GL balance verification, period summary, the
cash not yet applied, transaction locking, and the close record that keeps them. All of it
stands or none of it: a step that fails is an error, and nothing is closed.

A closed month takes no new GL row (Bill, 2026-12-20, Q426). An entry that belongs in one is
dated in the next open month: ``open_date``, which GlJournal.save asks for every new row.

WebClerk is commerce, not accounting. EOM produces summary data and locks
transactions so they feed cleanly into an accounting program. It does not
produce financial statements.

All datetimes are UTC (Axiom 14).
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone as dt_tz
from decimal import Decimal
from typing import Any, Dict, Optional

from django.apps import apps as dj_apps
from django.db import connection, transaction
from django.db.models import F, Q, Sum

from apps.accounts.services.aging import GROUPS, age_group, days_late

def _now_ms() -> int:
    return int(time.time() * 1000)


def _period_range(year: int, month: int):
    """Return (start_dt, end_dt) as timezone-aware datetimes for a period."""
    start = datetime(year, month, 1, tzinfo=dt_tz.utc)
    # End of month: first day of next month
    if month == 12:
        end = datetime(year + 1, 1, 1, tzinfo=dt_tz.utc)
    else:
        end = datetime(year, month + 1, 1, tzinfo=dt_tz.utc)
    return start, end


def _period_range_ms(year: int, month: int):
    """Return (start_ms, end_ms) as epoch milliseconds for a period."""
    start, end = _period_range(year, month)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)


# ---------------------------------------------------------------------------
# Which month an entry falls in
# ---------------------------------------------------------------------------

def _close_record(year: int, month: int):
    """The last close of a month, reopened or not."""
    return (dj_apps.get_model("docs", "Document").objects
            .filter(target_model="eom_close", config__period=f"{year}-{month:02d}")
            .order_by("-dt_created", "-pk").first())


def is_period_closed(period_year: int, period_month: int) -> bool:
    """The month was closed and not reopened since."""
    last = _close_record(period_year, period_month)
    return last is not None and not (last.config or {}).get("reopened")


def open_date(ms: int) -> int:
    """The date (UTC epoch ms) a GL entry that belongs at ``ms`` takes: the same, or the first moment
    of the next open month when its own is closed."""
    at = datetime.fromtimestamp(ms / 1000, dt_tz.utc)
    year, month = at.year, at.month
    while is_period_closed(year, month):
        ms = _period_range_ms(year, month)[1]
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return ms


def month_name(ms: int) -> str:
    return f"{datetime.fromtimestamp(ms / 1000, dt_tz.utc):%B %Y}"


_PERIODS_LOCK = 20261220      # any constant: the advisory lock closing and posting share


def hold_periods(closing: bool = False) -> None:
    """Until this transaction ends, no month closes while an entry posts, and none posts while one
    closes: an entry never lands in a month whose totals were just recorded."""
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT pg_advisory_xact_lock{'' if closing else '_shared'}(%s)", [_PERIODS_LOCK])


# ---------------------------------------------------------------------------
# What the close record keeps
# ---------------------------------------------------------------------------

def month_end_aging(source: str, as_of: date) -> Dict[str, Any]:
    """What is open on the documents made by the end of ``as_of``, aged to that day: 'AR' customers'
    invoices, 'AP' vendors' receipts. The same groups as a customer's and vendor's live aging
    (ledger_balance.open_documents_aging), which it does not touch. Money applied before the close
    runs counts as applied.

    {orgs: [{id, name, <groups>, total}], contacts: {contact_id: <groups>, total}, totals}. A payable
    owed to a contact rather than an org is a Small-Sting's filer's (Bill, 2026-10-22).
    """
    Ledger = dj_apps.get_model("accounts", "Ledger")
    end = int(datetime(as_of.year, as_of.month, as_of.day, tzinfo=dt_tz.utc).timestamp() * 1000) + 86_400_000
    later = Q()
    for name in ("Invoice", "Receipt", "Cash"):
        later |= Q(model_name=name.lower(), parent_id__in=dj_apps.get_model("transactions", name).objects
                   .filter(dt_created__gte=end).values("pk"))
    entries = (Ledger.objects.filter(source=source, value_available__isnull=False)
               .exclude(value_available=0).exclude(later))
    document = {"AR": "invoice", "AP": "receipt"}[source]

    def blank():
        return dict.fromkeys((*GROUPS, "total"), Decimal("0"))
    orgs, contacts, totals = {}, {}, blank()
    for row in entries.values("org_id", "contact_id", "model_name", "dt_due", "value_available"):
        if row["org_id"] and row["model_name"] == document:
            mine = orgs.setdefault(row["org_id"], blank())
        elif source == "AP" and not row["org_id"] and row["contact_id"]:
            mine = contacts.setdefault(str(row["contact_id"]), blank())
        else:
            continue                                     # unapplied cash is listed apart
        group = age_group(days_late(row["dt_due"], as_of))
        for part in (mine, totals):
            part[group] += row["value_available"]
            part["total"] += row["value_available"]

    def said(part):
        return {key: float(value) for key, value in part.items()}
    names = dict(dj_apps.get_model("orgs", "OrgBase").objects.filter(pk__in=orgs).values_list("pk", "company"))
    return {"orgs": [{"id": pk, "name": names.get(pk) or "", **said(part)} for pk, part in sorted(orgs.items())],
            "contacts": {pk: said(part) for pk, part in contacts.items()}, "totals": said(totals)}


def unapplied_cash(year: int, month: int) -> Dict[str, Any]:
    """The cash made by the end of the month with money left to apply, for receivables and for payables
    (Bill, 2026-12-20, Q426). Amounts carry cash's own sign: money paid out is negative. Whose it is, and
    that an expense is nobody's, is cash_account_of's answer, as it is the ledger's.

    {receivables|payables: {count, total, parties: [{model, id, name, count, total, cash: [...]}]}}
    """
    from apps.accounts.services.terms_ledger import cash_account_of
    Cash = dj_apps.get_model("transactions", "Cash")
    OrgBase = dj_apps.get_model("orgs", "OrgBase")
    Contact = dj_apps.get_model("core", "Contact")
    _, end = _period_range_ms(year, month)
    sides = {"AR": {}, "AP": {}}
    for cash in (Cash.objects.filter(dt_created__lt=end).exclude(available=0).exclude(available__isnull=True)
                 .select_related("invoice").order_by("pk")):
        account = cash_account_of(cash, cash.invoice)
        if account is None:
            continue
        side, org_id, contact_id = account
        sides[side].setdefault((org_id, contact_id), []).append({
            "id": cash.pk, "ida": cash.ida, "path": f"/cash/{cash.pk}", "dt_created": cash.dt_created,
            "method": cash.method or "", "amount": float(cash.amount), "available": float(cash.available)})

    def total(rows):
        return round(sum(row["available"] for row in rows), 2)
    parties = [key for found in sides.values() for key in found]
    orgs = {pk: (kind, name) for pk, kind, name in OrgBase.objects.filter(
        pk__in=[org for org, _ in parties if org]).values_list("pk", "org_type", "company")}
    contacts = {c.pk: str(c) for c in Contact.objects.filter(pk__in=[c for org, c in parties if c and not org])}

    def party(org_id, contact_id):
        if org_id:
            model, name = orgs.get(org_id, ("", ""))
            return {"model": model or "", "id": org_id, "name": name or ""}
        if contact_id:
            return {"model": "contact", "id": contact_id, "name": contacts.get(contact_id, "")}
        return {"model": "", "id": None, "name": "(no customer or vendor)"}

    def said(found):
        rows = [row for group in found.values() for row in group]
        return {"count": len(rows), "total": total(rows), "parties": sorted(
            ({**party(*key), "count": len(group), "total": total(group), "cash": group} for key, group in found.items()),
            key=lambda p: (p["id"] is None, p["name"].lower()))}
    return {"receivables": said(sides["AR"]), "payables": said(sides["AP"])}


def unapplied_warning(year: int, month: int, unapplied: Dict[str, Any]) -> str:
    """The warning in words; '' when all cash is applied."""
    said = [f"{name} {side['count']} ({side['total']:,.2f})" for name, side in unapplied.items() if side["count"]]
    if not said:
        return ""
    return (f"Cash made by the end of {date(year, month, 1):%B %Y} is not applied yet: {', '.join(said)}. The month can "
            f"be closed and the books balance; an entry that applying it later needs is dated in the next open month.")


def _verify_gl_balance(year: int, month: int) -> Dict[str, Any]:
    """Verify GL balance for a period: total debits must equal total credits.

    Uses the GlJournal entries whose document belongs to the period (dt_document), whenever
    they were posted.
    """
    GlJournal = dj_apps.get_model("accounts", "GlJournal")
    start, end = _period_range_ms(year, month)  # UTC epoch ms (Axiom 14)

    totals = GlJournal.objects.filter(
        dt_document__gte=start, dt_document__lt=end
    ).aggregate(
        total_debits=Sum("debit"),
        total_credits=Sum("credit"),
    )

    debits = totals["total_debits"] or Decimal("0")
    credits = totals["total_credits"] or Decimal("0")
    diff = debits - credits

    return {
        "balanced": abs(diff) < Decimal("0.01"),
        "total_debits": float(debits),
        "total_credits": float(credits),
        "difference": float(diff),
    }


def _generate_period_summary(year: int, month: int) -> Dict[str, Any]:
    """Generate summary totals for the period."""
    start, end = _period_range_ms(year, month)  # dt_created is UTC epoch ms (Axiom 14)

    summary = {
        "total_sales": 0,
        "total_purchases": 0,
        "total_cash_entries": 0,
        "total_commissions": 0,
        "invoice_count": 0,
        "purchase_count": 0,
        "cash_count": 0,
    }

    # No try/except here: a month-end summary that fails must say so, not report zeros
    # (every close reported 0 sales/purchases/cash after Invoice.total was removed).
    from common.json_lookups import totals_total
    Invoice = dj_apps.get_model("transactions", "Invoice")
    Purchase = dj_apps.get_model("transactions", "Purchase")
    Cash = dj_apps.get_model("transactions", "Cash")
    in_period = {"dt_created__gte": start, "dt_created__lt": end}

    invoices = Invoice.objects.filter(**in_period)
    summary["total_sales"] = float(invoices.aggregate(t=Sum(totals_total()))["t"] or 0)
    summary["invoice_count"] = invoices.count()

    purchases = Purchase.objects.filter(**in_period)
    summary["total_purchases"] = float(purchases.aggregate(t=Sum(totals_total()))["t"] or 0)
    summary["purchase_count"] = purchases.count()

    # A write-off (discount, FX…) is negative cash received (Bill, 2026-09-26): money in, less
    # the adjustments. Each adjustment kind is also reported on its own line, so accounting can
    # put it in another pocket.
    from apps.transactions.services.cash.cash_pending import ADJUSTMENT_METHODS
    cash_entries = Cash.objects.filter(**in_period)
    money = cash_entries.exclude(method__in=ADJUSTMENT_METHODS)
    adjustments = {row['method']: float(row['t'] or 0) for row in
                   cash_entries.filter(method__in=ADJUSTMENT_METHODS)
                   .values('method').annotate(t=Sum('amount'))}
    summary["total_cash_entries"] = float(money.aggregate(t=Sum("amount"))["t"] or 0) - sum(adjustments.values())
    summary["adjustments"] = adjustments
    summary["cash_count"] = cash_entries.count()

    # Commissions — sum from invoice commission JSON where accrued
    total_comm = Decimal("0")
    for comm in (invoices.filter(commission__isnull=False).exclude(commission={})
                 .values_list("commission", flat=True)):
        comm = comm or {}
        total_comm += Decimal(str(comm.get("amount") or comm.get("total") or 0))
    summary["total_commissions"] = float(total_comm)

    return summary


def _lock_period_transactions(year: int, month: int) -> int:
    """Mark the journalized documents whose GL rows are in the period (metadata.eom.period_locked).

    The GL row says the month, not the document's dt_created: a December document posted after
    December closed is in January's GL, and it is January's close that marks it. One already marked by
    an earlier month keeps that mark. Returns the count marked.
    """
    from apps.accounts.models.gl_journal import DOCUMENTS
    GlJournal = dj_apps.get_model("accounts", "GlJournal")
    start, end = _period_range_ms(year, month)
    posted = GlJournal.objects.filter(dt_document__gte=start, dt_document__lt=end, source_id__isnull=False)
    marked = 0
    for source_model, name in DOCUMENTS.items():
        Model = dj_apps.get_model("transactions", name)
        for pk, metadata in Model.objects.filter(
                pk__in=posted.filter(source_model=source_model).values("source_id"), dt_journaled__gt=0,
        ).select_for_update().values_list("pk", "metadata"):
            eom = (metadata or {}).get("eom") or {}
            if eom.get("period_locked"):
                continue
            # An update, not a save: the mark changes no figure, so nothing is recomputed or sent.
            Model.objects.filter(pk=pk).update(
                metadata={**(metadata or {}), "eom": {**eom, "period_locked": f"{year}-{month:02d}",
                                                      "dt_period_locked": _now_ms()}},
                dt_modified=_now_ms(), version=F("version") + 1)
            marked += 1
    return marked


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def _check_period(year: int, month: int) -> None:
    if not (1 <= month <= 12):
        raise ValueError("period_month must be 1-12")
    if year < 2000 or year > 2100:
        raise ValueError("period_year must be 2000-2100")


@transaction.atomic
def run_eom_close(
    period_year: int,
    period_month: int,
    contact_id: Optional[int] = None,
    proceed: bool = False,
) -> Dict[str, Any]:
    """Close a month. Every step stands or none does.

    Cash not yet applied is a warning, not a barrier (Bill, 2026-12-20, Q426): without ``proceed`` the
    answer is 409 ``unapplied_cash`` with the list, and nothing has run; with it the month closes and
    the close record keeps the list.

    Steps: month-end aging, customers and vendors, kept on the close record (an org's own aging stays
    live); GL balance (debits = credits); period summary; the mark on the period's documents; the close
    record, a Document.

    Args:
        period_year, period_month: the month
        contact_id: who initiated the close (for audit)
        proceed: the person has seen the unapplied cash
    """
    from apps.core.services.door import Refused
    _check_period(period_year, period_month)
    hold_periods(closing=True)
    period_key = f"{period_year}-{period_month:02d}"
    unapplied = unapplied_cash(period_year, period_month)
    warning = unapplied_warning(period_year, period_month, unapplied)
    if warning and not proceed:
        raise Refused(409, "unapplied_cash", f'{warning} Nothing is closed yet. To close it, send "proceed": true.',
                      {"period": period_key, "unapplied_cash": unapplied})

    last_day = _period_range(period_year, period_month)[1].date() - timedelta(days=1)
    customers, vendors = month_end_aging("AR", last_day), month_end_aging("AP", last_day)
    gl_result = _verify_gl_balance(period_year, period_month)
    summary = _generate_period_summary(period_year, period_month)
    result = {
        "period": period_key,
        "gl_balanced": gl_result["balanced"],
        "gl_debits": gl_result["total_debits"],
        "gl_credits": gl_result["total_credits"],
        "total_sales": summary["total_sales"],
        "total_purchases": summary["total_purchases"],
        "total_cash_entries": summary["total_cash_entries"],
        "total_commissions": summary["total_commissions"],
        "customers_aged": len(customers["orgs"]),
        "vendors_aged": len(vendors["orgs"]),
        "contact_payables": vendors["contacts"],
        "transactions_locked": _lock_period_transactions(period_year, period_month),
        "warning": warning,
        "unapplied_cash": unapplied,
    }
    record = dj_apps.get_model("docs", "Document")(
        name=f"EOM Close — {period_key}",
        target_model="eom_close",
        status="active",
        body=f"End of month close for {period_key}",
        config={
            **result,
            "period_year": period_year,
            "period_month": period_month,
            "gl_difference": gl_result["difference"],
            "invoice_count": summary["invoice_count"],
            "purchase_count": summary["purchase_count"],
            "cash_count": summary["cash_count"],
            "aging": {"as_of": last_day.isoformat(), "customers": customers, "vendors": vendors},
            "dt_closed": _now_ms(),
            "closed_by_contact_id": contact_id,
        },
    )
    record.save()
    return {**result, "document_id": record.pk, "contacts_aged": len(vendors["contacts"])}


def get_eom_status(
    period_year: int,
    period_month: int,
) -> Dict[str, Any]:
    """Check if EOM has been run for a period and what is pending.

    Returns:
        {closed, dt_closed, pending_invoices, pending_cash_entries, gl_balance, warning, unapplied_cash}
    """
    _check_period(period_year, period_month)
    start, end = _period_range_ms(period_year, period_month)  # dt_created is UTC epoch ms (Axiom 14)
    last = _close_record(period_year, period_month)
    waiting = {"dt_created__gte": start, "dt_created__lt": end, "dt_journaled": 0}
    unapplied = unapplied_cash(period_year, period_month)
    return {
        "period": f"{period_year}-{period_month:02d}",
        "closed": is_period_closed(period_year, period_month),
        "dt_closed": (last.config or {}).get("dt_closed") if last else None,
        "pending_invoices": dj_apps.get_model("transactions", "Invoice").objects.filter(**waiting).count(),
        "pending_cash_entries": dj_apps.get_model("transactions", "Cash").objects.filter(**waiting).count(),
        "gl_balance": _verify_gl_balance(period_year, period_month),
        "warning": unapplied_warning(period_year, period_month, unapplied),
        "unapplied_cash": unapplied,
    }


@transaction.atomic
def reopen_period(
    period_year: int,
    period_month: int,
    contact_id: int,
    reason: str,
) -> Dict[str, Any]:
    """Unlock a closed period for corrections.

    Requires reason for audit trail. Removes period_locked from transaction
    metadata and marks the EOM document as reopened.

    Args:
        period_year: 4-digit year
        period_month: 1-12
        contact_id: who is reopening (required for audit)
        reason: why the period is being reopened (required)

    Returns:
        {period, reopened, transactions_unlocked, reason}
    """
    if not reason or not reason.strip():
        raise ValueError("reason is required to reopen a period")
    if not contact_id:
        raise ValueError("contact_id is required to reopen a period")
    _check_period(period_year, period_month)
    hold_periods(closing=True)
    period_key = f"{period_year}-{period_month:02d}"
    if not is_period_closed(period_year, period_month):
        raise ValueError(f"{period_key} is not closed")
    reopened = {"contact_id": contact_id, "reason": reason.strip(), "dt_reopened": _now_ms()}

    from apps.accounts.models.gl_journal import DOCUMENTS
    unlocked = 0
    for name in DOCUMENTS.values():
        Model = dj_apps.get_model("transactions", name)
        for pk, metadata in (Model.objects.filter(metadata__eom__period_locked=period_key)
                             .select_for_update().values_list("pk", "metadata")):
            eom = {k: v for k, v in metadata["eom"].items() if k not in ("period_locked", "dt_period_locked")}
            eom["reopens"] = [*(eom.get("reopens") or []), reopened]
            Model.objects.filter(pk=pk).update(metadata={**metadata, "eom": eom},
                                               dt_modified=_now_ms(), version=F("version") + 1)
            unlocked += 1

    record = _close_record(period_year, period_month)
    record.config = {**record.config, "reopened": True, "dt_reopened": reopened["dt_reopened"],
                     "reopened_by_contact_id": contact_id, "reopen_reason": reopened["reason"]}
    record.status = "reopened"
    record.save(update_fields=["config", "status", "dt_modified", "version"])

    return {
        "period": period_key,
        "reopened": True,
        "transactions_unlocked": unlocked,
        "reason": reason.strip(),
        "contact_id": contact_id,
    }
