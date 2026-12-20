"""
Sending a closed period to accounting
=====================================

The period sent is the stretch between two closes (Bill, 2026-12-20, Q438). Sending picks the period's
GL entries that were never sent, and keeps them as one send: a Document with target_model ``period_send``
and, on each entry, ``metadata.sent`` {id: <the send>, dt}. An entry is sent once, whatever happens after:

- A late entry is dated in the next period, so it goes with that one.
- A period closed again has the same entries: there is nothing new to send.
- A period reopened after it was sent takes new entries (a correction, a reversal). Closed again, only
  those are left to send. What was sent stays as sent, because accounting has it.

A file is made from a send, never from a date range, so every download of a send holds the same entries.
Each download is kept on the send: who, when, which format.
"""
from __future__ import annotations

from typing import Any, Dict, List

from django.apps import apps as dj_apps
from django.db import transaction
from django.db.models import Count, F, Sum

from apps.accounts.services.period_close import STANDS, _closes, _in_period, _now_ms, hold_periods

SEND = "period_send"


def all_sends():
    return dj_apps.get_model("docs", "Document").objects.filter(target_model=SEND)


def entries_of(send_id: int):
    """The GL entries of one send, by date."""
    return dj_apps.get_model("accounts", "GlJournal").objects.filter(
        metadata__sent__id=send_id).order_by("dt_document", "id")


def _unsent(period: Dict[str, Any], division: str = ""):
    rows = dj_apps.get_model("accounts", "GlJournal").objects.filter(
        is_active=True, **_in_period(period, "dt_document")).exclude(metadata__has_key="sent")
    return rows.filter(division=division) if division else rows


def _totals(rows) -> Dict[str, Any]:
    t = rows.aggregate(n=Count("id"), d=Sum("debit"), c=Sum("credit"))
    return {"entries": t["n"], "total_debits": round(t["d"] or 0, 2), "total_credits": round(t["c"] or 0, 2)}


def _said(send) -> Dict[str, Any]:
    return {"id": send.pk, "dt_created": send.dt_created,
            **{k: send.config[k] for k in ("close_id", "start_date", "end_date", "dt_start", "dt_through", "division",
                                          "entries", "total_debits", "total_credits", "sent_by", "downloads")}}


def sends_of(closes) -> Dict[int, Dict[str, Any]]:
    """For each close: ``sends``, and for one that stands ``unsent``, the entries still to send. A send
    shows under every standing close whose days it touches: it may have been made under a record since
    replaced or reopened. Such a record shows the sends made under it."""
    sends = [_said(s) for s in all_sends().order_by("dt_created", "pk")]
    out = {}
    for close in closes:
        stands, c = close.status == STANDS, close.config
        out[close.pk] = {
            "sends": [s for s in sends if (s["dt_start"] <= c["dt_through"] and s["dt_through"] >= c["dt_start"]
                                           if stands else s["close_id"] == close.pk)],
            "unsent": _totals(_unsent(c)) if stands else None}
    return out


def _standing(close_id):
    """The close, locked, when it stands."""
    from apps.core.services.door import Refused
    close = _closes().select_for_update().filter(pk=close_id).first()
    if close is None or close.status != STANDS:
        raise Refused(409, "not_closed", "That period is not closed. Close it, then send it: an open period still "
                      "takes entries.", {"close_id": close_id})
    return close


@transaction.atomic
def send_period(close_id: int, division: str = "", sent_by: str = "") -> Dict[str, Any]:
    """Send the period's entries that were never sent. Answers the send; its file is GET
    /wcapi/reports/gl-export/?send=<id>. Nothing left to send is 409 ``already_sent``, which names the
    sends so far: download one of those again instead."""
    from apps.core.services.door import Refused
    hold_periods(closing=True)
    close = _standing(close_id)
    period, rows = close.config, _unsent(close.config, division)
    totals = _totals(rows)
    if not totals["entries"]:
        sends = sends_of([close])[close.pk]["sends"]
        if not sends:
            raise Refused(409, "nothing_to_send", "This period has no GL entries to send.", {"close_id": close.pk})
        raise Refused(409, "already_sent", "Every entry of this period was sent. Download the earlier send again if "
                      "the file was lost.", {"sends": sends})
    send = dj_apps.get_model("docs", "Document")(
        name=f"Sent to accounting: period through {period['end_date']}", target_model=SEND, status="active",
        config={"close_id": close.pk, **{k: period[k] for k in ("start_date", "end_date", "dt_start", "dt_through")},
                "division": division, **totals, "sent_by": sent_by, "downloads": []})
    send.save()
    mark = {"id": send.pk, "dt": _now_ms()}
    for row in rows.only("pk", "metadata"):
        # An update, not a save: the mark changes no figure of a posted entry.
        type(row).objects.filter(pk=row.pk).update(metadata={**(row.metadata or {}), "sent": mark},
                                                   dt_modified=mark["dt"], version=F("version") + 1)
    return _said(send)


@transaction.atomic
def keep_download(send_id: int, file_format: str, by: str) -> None:
    """Who took this send's file, when and in which format."""
    send = all_sends().select_for_update().get(pk=send_id)
    send.config = {**send.config, "downloads": [*send.config["downloads"], {"by": by, "dt": _now_ms(), "format": file_format}]}
    send.save(update_fields=["config", "dt_modified", "version"])


@transaction.atomic
def reconcile_period(close_id: int, reconciled: bool = True, reconciled_by: str = "") -> Dict[str, Any]:
    """A person says accounting's books agree with this period, or takes that back. It is kept on the close
    record, so a period closed again or reopened is to be confirmed again."""
    close = _standing(close_id)
    entry = {"by": reconciled_by, "dt": _now_ms()} if reconciled else None
    close.config = {**close.config, "reconciled": entry}
    close.save(update_fields=["config", "dt_modified", "version"])
    return {"close_id": close.pk, "end_date": close.config["end_date"], "reconciled": entry}


def closes_touching(first: int, last: int) -> List[Any]:
    """The standing closes that cover any moment from ``first`` to ``last``, oldest first."""
    return list(_closes().filter(status=STANDS, config__dt_start__lte=last, config__dt_through__gte=first)
                .order_by("config__dt_through"))
