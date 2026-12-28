"""How late a document is, and the group that puts it in: the one rule for the receivables and
payables reports, the customer's statement and stored aging, and the period close.

Day 30 is the last of 1-30 (2026-12-20); a document due today is not late. One with no due date cannot
be late. A payment is never late: a report shows what is not applied as a credit.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional

#: not due for more than 30 days · due within 30 · 1-30 late · 31-60 late · 61 and over
GROUPS = ('future', 'current', 'period_1', 'period_2', 'period_3')


def company_today() -> date:
    """The company's calendar day now: a document is late by its day, not by the server's."""
    from django.utils import timezone

    from apps.transactions.services.time_sheet import company_day
    return company_day(int(timezone.now().timestamp() * 1000))


def days_late(dt_due, as_of: date) -> Optional[int]:
    """Days past due on as_of: negative before it is due, None when it has no due date."""
    if dt_due is None:
        return None
    return (as_of - (dt_due.date() if isinstance(dt_due, datetime) else dt_due)).days


def age_group(days: Optional[int]) -> str:
    """The GROUPS entry for a document this many days late."""
    if days is None:
        return 'current'
    if days < -30:
        return 'future'
    if days <= 0:
        return 'current'
    if days <= 30:
        return 'period_1'
    return 'period_2' if days <= 60 else 'period_3'
