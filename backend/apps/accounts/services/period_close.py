"""
Closing the books
=================

A close has an END DATE, and the books are closed through it (Bill, 2026-12-20: "In JPods
construction companies their accounting period is 1 week"). The next period begins the moment
after. A week, a month or three closes in a month are the same thing; the company profile's
``accounting.period`` only suggests the next date.

A day is the company's (``regional.timezone``): it runs from its midnight to the next, and the
moments are stored as UTC epoch ms. The close record keeps them, so a later change of the
company's time zone moves no period.

A closed period takes no new GL row (Bill, 2026-12-20, Q426). An entry that belongs in one is
dated at the first moment after the last close: ``open_date``, which GlJournal.save asks for
every new row.

Closing: aging at the end date, GL balance, summary, the cash not applied and the documents not
journalized, a mark on the period's documents, and the close record that keeps them all. All of
it stands or none of it: a step that fails is an error, and nothing is closed.

WebClerk is commerce, not accounting. The close produces summary data that feeds cleanly into an
accounting program. It does not produce financial statements.
"""
from __future__ import annotations

import calendar
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, Optional

from django.apps import apps as dj_apps
from django.db import connection, transaction
from django.db.models import F, Q, Sum

from apps.accounts.services.aging import GROUPS, age_group, days_late

#: A close record is a Document with this target_model; its status says whether it stands.
CLOSE = "period_close"
STANDS, SUPERSEDED, REOPENED = "active", "superseded", "reopened"
WEEKDAYS = [day.lower() for day in calendar.day_name]          # monday first, as date.weekday()


def _now_ms() -> int:
    return int(time.time() * 1000)


def day_span(day: date) -> tuple:
    """(first, last) moment of the company's day, as UTC epoch ms."""
    from apps.transactions.services.time_sheet import company_zone
    zone, after = company_zone(), day + timedelta(days=1)
    return tuple(int(datetime(d.year, d.month, d.day, tzinfo=zone).timestamp() * 1000) - less
                 for d, less in ((day, 0), (after, 1)))


def day_name(day) -> str:
    day = date.fromisoformat(day) if isinstance(day, str) else day
    return f"{day:%B} {day.day}, {day.year}"


# ---------------------------------------------------------------------------
# What is closed
# ---------------------------------------------------------------------------

def _closes():
    return dj_apps.get_model("docs", "Document").objects.filter(target_model=CLOSE)


def last_close():
    """The close that stands: the books are closed through its dt_through. None when none does."""
    return _closes().filter(status=STANDS).order_by("-config__dt_through", "-pk").first()


def closed_through() -> int:
    """The last closed moment (UTC epoch ms), 0 when the books are open from the start. The one
    answer to what is closed: a moment is closed when it is not after this."""
    last = last_close()
    return last.config["dt_through"] if last else 0


def open_date(ms: int) -> int:
    """The date (UTC epoch ms) a GL entry that belongs at ``ms`` takes: the same, or the first moment
    after the last close when its own is closed."""
    return max(ms, closed_through() + 1)


_PERIODS_LOCK = 20261220      # any constant: the advisory lock closing and posting share


def hold_periods(closing: bool = False) -> None:
    """Until this transaction ends, nothing closes while an entry posts, and nothing posts while the
    books close: an entry never lands in a period whose totals were just recorded."""
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT pg_advisory_xact_lock{'' if closing else '_shared'}(%s)", [_PERIODS_LOCK])


# ---------------------------------------------------------------------------
# Which day to close through next
# ---------------------------------------------------------------------------

def _usual_end(day: date, length: str, week_ends: str) -> date:
    """The end of the usual period ``day`` is in."""
    if length == "month":
        return day.replace(day=calendar.monthrange(day.year, day.month)[1])
    return day + timedelta(days=(WEEKDAYS.index(week_ends) - day.weekday()) % 7)


def suggestion() -> Dict[str, Any]:
    """{end_date, usual_end, length, week_ends, today}: the next date to close through, from the company
    profile's accounting.period {length: week|month, week_ends: <weekday>}. The usual end when that day
    is over, else yesterday, else today. ``usual_end`` is the usual end of the period now open."""
    from apps.core.services.company_profile import company_config
    from apps.core.services.door import Refused
    from apps.transactions.services.time_sheet import company_day
    usual = company_config("accounting").get("period") or {}
    length, week_ends = usual.get("length"), usual.get("week_ends")
    if length not in ("week", "month") or (length == "week" and week_ends not in WEEKDAYS):
        raise Refused(409, "accounting_period", 'The company profile does not say how long an accounting period is. '
                      'Set accounting.period to {"length": "month"} or {"length": "week", "week_ends": "sunday"}.',
                      {"period": usual})
    today = company_day(_now_ms())
    yesterday, last = today - timedelta(days=1), last_close()
    if last:
        begins = date.fromisoformat(last.config["end_date"]) + timedelta(days=1)
        usual_end = _usual_end(begins, length, week_ends)
        end = usual_end if usual_end < today else max(yesterday, begins) if begins <= today else begins - timedelta(days=1)
    else:
        usual_end = _usual_end(today, length, week_ends)
        end = (today.replace(day=1) if length == "month" else usual_end - timedelta(days=6)) - timedelta(days=1)
    return {"end_date": end.isoformat(), "usual_end": usual_end.isoformat(), "length": length,
            "week_ends": week_ends if length == "week" else None, "today": today.isoformat()}


def _period(end_date) -> Dict[str, Any]:
    """The period a close through ``end_date`` covers: {start_date, end_date, dt_start, dt_through,
    closes_again}. It begins the moment after the close before it; with none, start_date is None
    and dt_start 0. Closing the last period again is the same period."""
    from apps.core.services.door import Refused
    from apps.transactions.services.time_sheet import company_day
    try:
        end = date.fromisoformat(str(end_date))
    except ValueError:
        raise Refused(400, "end_date", f'"{end_date}" is not a date; send end_date as YYYY-MM-DD.', {"end_date": end_date})
    if end > company_day(_now_ms()):
        raise Refused(409, "end_date_future", f"{day_name(end)} is not here yet. Close through today or an earlier day.",
                      {"end_date": end.isoformat()})
    last = last_close()
    if last and end.isoformat() == last.config["end_date"]:
        return {**{k: last.config[k] for k in ("start_date", "end_date", "dt_start", "dt_through")}, "closes_again": last.pk}
    through = day_span(end)[1]
    if last and through <= last.config["dt_through"]:
        raise Refused(409, "already_closed", f"The books are closed through {day_name(last.config['end_date'])}. Choose that "
                      f"day to close it again, or a later one.", None)
    return {"start_date": company_day(last.config["dt_through"] + 1).isoformat() if last else None,
            "end_date": end.isoformat(), "dt_start": last.config["dt_through"] + 1 if last else 0,
            "dt_through": through, "closes_again": None}


def _in_period(period: Dict[str, Any], field: str) -> Dict[str, int]:
    return {f"{field}__gte": period["dt_start"], f"{field}__lte": period["dt_through"]}


# ---------------------------------------------------------------------------
# What the close record keeps
# ---------------------------------------------------------------------------

def aging_at(source: str, end_date: str, through: int) -> Dict[str, Any]:
    """What is open on the documents made by ``through``, aged to ``end_date``: 'AR' customers'
    invoices, 'AP' vendors' receipts. The same groups as a customer's and vendor's live aging
    (ledger_balance.open_documents_aging), which it does not touch. Money applied before the close
    runs counts as applied.

    {orgs: [{id, name, <groups>, total}], contacts: {contact_id: <groups>, total}, totals}. A payable
    owed to a contact rather than an org is a Small-Sting's filer's (Bill, 2026-10-22).
    """
    Ledger = dj_apps.get_model("accounts", "Ledger")
    as_of = date.fromisoformat(end_date)
    later = Q()
    for name in ("Invoice", "Receipt", "Cash"):
        later |= Q(model_name=name.lower(), parent_id__in=dj_apps.get_model("transactions", name).objects
                   .filter(dt_created__gt=through).values("pk"))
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


def unapplied_cash(through: int) -> Dict[str, Any]:
    """The cash made by ``through`` with money left to apply, for receivables and for payables
    (Bill, 2026-12-20, Q426). The figures are as money moved: paid out is negative. Whose it is, and
    that an expense is nobody's, is cash_account_of's answer, as it is the ledger's.

    {receivables|payables: {count, total, parties: [{model, id, name, count, total, cash: [...]}]}}
    """
    from apps.accounts.services.terms_ledger import cash_account_of
    Cash = dj_apps.get_model("transactions", "Cash")
    OrgBase = dj_apps.get_model("orgs", "OrgBase")
    Contact = dj_apps.get_model("core", "Contact")
    sides = {"AR": {}, "AP": {}}
    for cash in (Cash.objects.filter(dt_created__lte=through).exclude(available=0).exclude(available__isnull=True)
                 .select_related("invoice").order_by("pk")):
        account = cash_account_of(cash, cash.invoice)
        if account is None:
            continue
        side, org_id, contact_id = account
        sides[side].setdefault((org_id, contact_id), []).append({
            "id": cash.pk, "ida": cash.ida, "dt_created": cash.dt_created,
            "method": cash.method or "", "amount": float(cash.signed_amount), "available": float(cash.signed_available)})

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


def not_journalized(through: int) -> Dict[str, Any]:
    """The documents made by ``through`` that are not in the GL yet, as the Journalize reports count
    them. Posted after the close, they are in the next period. Those their status keeps out of the GL are
    counted apart (journal_blocks). {count, documents: [...], held: [{model, status, count, ...}]}"""
    from apps.transactions.services import journal_blocks
    from apps.accounts.services.journalize_report import POSTING_MODELS, party_name, total_of, unposted_query
    rows = [{"model": model, "id": doc.pk, "ida": doc.ida, "dt_created": doc.dt_created, "status": doc.status or "",
             "party": party_name(doc), "total": total_of(doc)}
            for model in POSTING_MODELS for doc in journal_blocks.postable(unposted_query(model, end=through), model)]
    held = [{"model": model, **entry} for model in POSTING_MODELS
            for entry in journal_blocks.counts(unposted_query(model, end=through), model)]
    return {"count": len(rows), "documents": rows, "held": held}


def _warnings(end_date: str, unapplied: Dict[str, Any], unposted: Dict[str, Any]) -> list:
    """What to know before closing, in words. A warning never stops a close (Bill: "We coach, not police")."""
    day, said = day_name(end_date), []
    sides = [f"{name} {side['count']} ({side['total']:,.2f})" for name, side in unapplied.items() if side["count"]]
    if sides:
        said.append(f"Cash made through {day} is not applied yet: {', '.join(sides)}. The books balance either way. "
                    f"Applied after the close, its entry is dated in the next period.")
    if unposted["count"]:
        said.append(f"Documents made through {day} are not journalized yet: {unposted['count']}. "
                    f"Once the period is closed they post to the next one.")
    said.extend(entry["message"] for entry in unposted["held"] if entry["count"])
    return said


def gl_balance(period: Dict[str, Any]) -> Dict[str, Any]:
    """Debits and credits of the rows dated in the period (dt_document), whenever they were posted, and
    the entries that do not balance when the two differ."""
    rows = dj_apps.get_model("accounts", "GlJournal").objects.filter(**_in_period(period, "dt_document"))

    def cents(value) -> Decimal:
        return Decimal(str(value or 0)).quantize(Decimal("0.01"))
    whole = rows.aggregate(debit=Sum("debit"), credit=Sum("credit"))
    debits, credits = cents(whole["debit"]), cents(whole["credit"])
    out = []
    if debits != credits:
        for entry in (rows.values("ida", "source_model", "source_id").annotate(d=Sum("debit"), c=Sum("credit"))
                      .order_by("ida", "source_model", "source_id")):
            if cents(entry["d"]) != cents(entry["c"]):
                out.append({"ida": entry["ida"], "source_model": entry["source_model"], "source_id": entry["source_id"],
                            "difference": float(cents(entry["d"]) - cents(entry["c"]))})
    return {"balanced": debits == credits, "total_debits": float(debits), "total_credits": float(credits),
            "difference": float(debits - credits), "out_of_balance": out[:50]}


def period_summary(period: Dict[str, Any]) -> Dict[str, Any]:
    """Totals of the documents made in the period (dt_created), journalized or not, and the commission
    posted in it."""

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
    in_period = _in_period(period, "dt_created")

    # A document that ended out of the GL (void, canceled) is worth nothing and is not counted, and a payment that
    # failed holds no money (ended.worth_nothing; Bill, Q875). A canceled payment and a canceled purchase keep the
    # amount that was typed on them, so they are left out by what they are, not by their figure.
    from apps.transactions.services.ended import worth_nothing
    invoices = Invoice.objects.filter(**in_period).exclude(worth_nothing(Invoice))
    summary["total_sales"] = float(invoices.aggregate(t=Sum(totals_total()))["t"] or 0)
    summary["invoice_count"] = invoices.count()

    purchases = Purchase.objects.filter(**in_period).exclude(worth_nothing(Purchase))
    summary["total_purchases"] = float(purchases.aggregate(t=Sum(totals_total()))["t"] or 0)
    summary["purchase_count"] = purchases.count()

    # A write-off (discount, FX…) is negative cash received (Bill, 2026-09-26): money in, less
    # the adjustments. Each adjustment kind is also reported on its own line, so accounting can
    # put it in another pocket.
    from apps.transactions.services.cash.cash_pending import ADJUSTMENT_METHODS
    from apps.transactions.models.cash import signed_sum
    cash_entries = Cash.objects.filter(**in_period).exclude(worth_nothing(Cash))
    money = cash_entries.exclude(method__in=ADJUSTMENT_METHODS)
    adjustments = {row['method']: float(row['t'] or 0) for row in
                   cash_entries.filter(method__in=ADJUSTMENT_METHODS)
                   .values('method').annotate(t=signed_sum())}
    summary["total_cash_entries"] = float(money.aggregate(t=signed_sum())["t"] or 0) - sum(adjustments.values())
    summary["adjustments"] = adjustments
    summary["cash_count"] = cash_entries.count()

    summary["refunds"] = _refunds(cash_entries)

    summary["total_commissions"] = float(_posted_commission(period))

    return summary


def _posted_commission(period: Dict[str, Any]) -> Decimal:
    """The commission the period's GL holds: posted, less what was taken back. Each entry is one debit
    and one credit of the same amount, so its debits are what it posted and a reversal's what it took."""
    GlJournal = dj_apps.get_model("accounts", "GlJournal")
    rows = GlJournal.objects.filter(source_model__contains="_commission", **_in_period(period, "dt_document"))
    taken_back = Q(source_model__endswith="_reversal")
    out = rows.aggregate(posted=Sum("debit", filter=~taken_back), back=Sum("debit", filter=taken_back))
    return Decimal(str(out["posted"] or 0)) - Decimal(str(out["back"] or 0))


#: The cash category of a refund that returns nothing (Bill, 2026-12-20, Q431).
REFUND_EXPENSE = "refund-expense"


def _refunds(cash_entries) -> Dict[str, Any]:
    """Money paid back to customers, by count and amount, the two kinds apart (Bill, 2026-12-20, Q431):
    ``credit_memo`` waits for or cleared a credit memo, on the customer's account; ``expense`` had nothing
    returned and is an expense. The figures are as money moved: paid out is negative."""
    from apps.accounts.services.terms_ledger import cash_account_of
    from apps.transactions.services.cash.cash_pending import ADJUSTMENT_METHODS
    kinds = {"credit_memo": [], "expense": []}
    for cash in cash_entries.filter(type="cash-out", amount__gt=0).exclude(method__in=ADJUSTMENT_METHODS).select_related("invoice"):
        if cash.category == REFUND_EXPENSE:
            kinds["expense"].append(cash.signed_amount)
        elif (cash_account_of(cash, cash.invoice) or ("",))[0] == "AR":
            kinds["credit_memo"].append(cash.signed_amount)
    return {kind: {"count": len(amounts), "amount": float(sum(amounts))} for kind, amounts in kinds.items()}


def _mark_documents(period: Dict[str, Any]) -> int:
    """Mark the journalized documents whose GL rows are in the period (metadata.period_close). The GL
    row says the period, not the document's dt_created: a document posted after its own period closed is
    in the next one's GL, and that close marks it. One marked by an earlier close keeps that mark.
    Returns how many documents the period's mark is on."""
    from apps.accounts.models.gl_journal import DOCUMENTS
    GlJournal = dj_apps.get_model("accounts", "GlJournal")
    posted = GlJournal.objects.filter(source_id__isnull=False, **_in_period(period, "dt_document"))
    marked = 0
    for source_model, name in DOCUMENTS.items():
        Model = dj_apps.get_model("transactions", name)
        for pk, metadata in Model.objects.filter(
                pk__in=posted.filter(source_model=source_model).values("source_id"), dt_journaled__gt=0,
        ).select_for_update().values_list("pk", "metadata"):
            mark = (metadata or {}).get("period_close") or {}
            if not mark.get("end_date"):
                # An update, not a save: the mark changes no figure, so nothing is recomputed or sent.
                Model.objects.filter(pk=pk).update(
                    metadata={**(metadata or {}), "period_close": {**mark, "end_date": period["end_date"],
                                                                   "dt_marked": _now_ms()}},
                    dt_modified=_now_ms(), version=F("version") + 1)
            marked += mark.get("end_date") in (None, period["end_date"])
    return marked


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def _look(period: Dict[str, Any]) -> Dict[str, Any]:
    """What a person reads before closing, and what the close record keeps."""
    unapplied, unposted = unapplied_cash(period["dt_through"]), not_journalized(period["dt_through"])
    return {"gl": gl_balance(period), "summary": period_summary(period), "unapplied_cash": unapplied,
            "not_journalized": unposted, "warnings": _warnings(period["end_date"], unapplied, unposted)}


def get_period_status(end_date: Optional[str] = None) -> Dict[str, Any]:
    """What closing through ``end_date`` (the suggested day when none is given) would cover, and the
    closes so far, latest first. Reads only."""
    from apps.core.services.access import ACCOUNTING_ROLES, own_role
    from apps.core.services.door import acting_actor
    suggested, last = suggestion(), last_close()
    period = _period(end_date or suggested["end_date"])
    actor, closes = acting_actor(), list(_closes().order_by("-dt_created", "-pk")[:50])
    from apps.accounts.services.period_send import sends_of
    sends = sends_of(closes)
    from apps.accounts.services.journalize_report import POSTING_MODELS
    from apps.core.services.dashboard.held_counts import held_counts
    counts = held_counts(actor, POSTING_MODELS, {"dt_created__lte": period["dt_through"]}) if actor else []
    return {"suggested": suggested, "period": period, **_look(period), "held_counts": counts,
            "closed_through": last.config["end_date"] if last else None, "last_close": last.pk if last else None,
            "reopen_warning": reopen_warning(sends.get(last.pk, {}).get("sends"), last.config.get("reconciled")) if last else "",
            "may_close": actor is not None and own_role(actor.user) in ACCOUNTING_ROLES,
            "closes": [{"id": c.pk, "name": c.name, "status": c.status, "dt_created": c.dt_created,
                        **{k: c.config.get(k) for k in ("start_date", "end_date", "closed_by", "gl", "summary",
                                                        "reopened", "reconciled")}, **sends[c.pk]} for c in closes]}


@transaction.atomic
def close_period(end_date: str, closed_by: str = "", proceed: bool = False) -> Dict[str, Any]:
    """Close the books through ``end_date``. Every step stands or none does.

    Cash not applied and documents not journalized are warnings, not barriers: without ``proceed`` the
    answer is 409 ``confirm_close`` with the lists, and nothing has run; with it the period closes and
    the close record keeps the lists as they stood. Debits that do not equal credits are an error: the
    correction belongs in this period, and a closed one takes none.

    Closing the last period again replaces its record: the new one stands, the one before is kept as
    superseded.
    """
    from apps.core.services.door import Refused
    hold_periods(closing=True)
    period = _period(end_date)
    found, day = _look(period), day_name(period["end_date"])
    if not found["gl"]["balanced"]:
        gl = found["gl"]
        raise Refused(409, "gl_out_of_balance", f"The GL does not balance through {day}: debits {gl['total_debits']:,.2f}, "
                      f"credits {gl['total_credits']:,.2f}, difference {gl['difference']:,.2f}. Correct the entries, then "
                      f"close. Nothing is closed.", {"gl": gl})
    if found["warnings"] and not proceed:
        raise Refused(409, "confirm_close", f"{' '.join(found['warnings'])} Nothing is closed yet. To close anyway, send "
                      f'"proceed": true.', {"period": period, **found})

    aging = {side: aging_at(source, period["end_date"], period["dt_through"])
             for side, source in (("customers", "AR"), ("vendors", "AP"))}
    marked = _mark_documents(period)
    if period["closes_again"]:
        _closes().filter(pk=period["closes_again"]).update(status=SUPERSEDED, dt_modified=_now_ms(), version=F("version") + 1)
    record = dj_apps.get_model("docs", "Document")(
        name=f"Books closed through {period['end_date']}", target_model=CLOSE, status=STANDS,
        config={**period, **found, "aging": aging, "documents_marked": marked, "closed_by": closed_by})
    record.save()
    return {"document_id": record.pk, "documents_marked": marked, **period, **found}


def reopen_warning(sends, reconciled) -> str:
    """What to know before reopening a period accounting already has, '' when it has nothing."""
    said = []
    if sends:
        said.append(f"This period was sent to accounting ({sum(s['entries'] for s in sends)} entries). What was sent stays "
                    f"sent; entries added now go in a further send when the period is closed again.")
    if reconciled:
        said.append("It was marked as agreeing with accounting; confirm that again after the next close.")
    return " ".join(said)


@transaction.atomic
def reopen_period(reason: str, reopened_by: str = "", proceed: bool = False) -> Dict[str, Any]:
    """Take back the last close: its period is open again, and the books are closed through the one
    before. Entries already dated in the next period stay there. Reopen again to go further back.

    A period already sent to accounting, or confirmed as agreeing with it, is a warning and no barrier: 409
    ``confirm_reopen`` until ``proceed``. What was sent stays sent; entries added now go in a further send."""
    from apps.accounts.models.gl_journal import DOCUMENTS
    from apps.core.services.door import Refused
    if not (reason or "").strip():
        raise Refused(400, "reason_required", "Say why the period is reopened.", None)
    hold_periods(closing=True)
    record = last_close()
    if record is None:
        raise Refused(409, "nothing_closed", "No period is closed.", None)
    end_date = record.config["end_date"]
    from apps.accounts.services.period_send import sends_of
    sends = sends_of([record])[record.pk]["sends"]
    if (sends or record.config.get("reconciled")) and not proceed:
        raise Refused(409, "confirm_reopen", f"{reopen_warning(sends, record.config.get('reconciled'))} Nothing is reopened "
                      f'yet. To reopen anyway, send "proceed": true.', {"sends": sends})
    entry = {"reason": reason.strip(), "by": reopened_by, "dt": _now_ms()}
    unmarked = 0
    for name in DOCUMENTS.values():
        Model = dj_apps.get_model("transactions", name)
        for pk, metadata in (Model.objects.filter(metadata__period_close__end_date=end_date)
                             .select_for_update().values_list("pk", "metadata")):
            mark = {"reopens": [*(metadata["period_close"].get("reopens") or []), {**entry, "end_date": end_date}]}
            Model.objects.filter(pk=pk).update(metadata={**metadata, "period_close": mark},
                                               dt_modified=_now_ms(), version=F("version") + 1)
            unmarked += 1
    record.config = {**record.config, "reopened": entry}
    record.status = REOPENED
    record.save(update_fields=["config", "status", "dt_modified", "version"])
    last = last_close()
    return {"reopened": end_date, "documents_unmarked": unmarked,
            "closed_through": last.config["end_date"] if last else None}
