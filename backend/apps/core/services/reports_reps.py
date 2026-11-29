"""Alice tells the admin, once, that reps are outside the report loop (Bill, 2026-11-29).

Bill: "We can have an alert for admin that reps are not in the report loop. They will need to
adjust it if they have reps to at least print individual order confirmations."

Daily, Alice keeps ONE Action to the system administrator while the company has an active rep
login (the flagged_delete pattern): what reps may print, and where an admin widens it. It closes
when there are no rep logins (Alice marks it closed by her). An Action an admin closed is never
reopened: that admin has read it. If reps come back after Alice closed it herself, it opens again.
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

PURPOSE = 'reports_reps'
CLOSED_BY_ALICE = 'alice'


def rep_logins() -> int:
    """Active rep logins: role rep, active, with a password set (a login, not just a contact)."""
    from apps.core.models import Contact
    return (Contact.objects.filter(role='rep', is_active=True).exclude(password='')
            .exclude(password__startswith='!').count())


def _latest():
    from apps.core.models import Action
    return Action.objects.filter(purpose=PURPOSE).order_by('-id').first()


def _is_open(action) -> bool:
    from apps.core.services.access import PORTAL_CLOSED_ACTION_STATUSES
    return action.status not in PORTAL_CLOSED_ACTION_STATUSES


def _closed_by_alice(action) -> bool:
    refs = action.refs if isinstance(action.refs, dict) else {}
    return ((refs.get('alice') or {}).get('closed_by') == CLOSED_BY_ALICE)


def _text(n: int) -> tuple[str, str]:
    from apps.core.services.report_access import REP_SETTING
    return (f'Reps are outside the report loop ({n} rep login{"s" if n != 1 else ""})',
            f"Reps are not in the report groups: they cannot run list reports or reports over every "
            f"customer. A rep can print one record at a time, for their own customers, of the reports "
            f"in the company profile's {REP_SETTING} (by default the Order Confirmation). To let reps "
            f"print another report for one record (an invoice, a quote), add that report's ida to "
            f"{REP_SETTING}; an empty list means reps print nothing. Close this when you have read it: "
            f"Alice will not open it again.")


def tell_admin() -> Optional[int]:
    """Alice's daily look: the one Action made, updated, closed or left closed. Returns its id."""
    from apps.core.models import Action
    from apps.core.services import select_lists, system_admin
    n = rep_logins()
    action = _latest()
    if not n:
        if action is not None and _is_open(action):
            refs = dict(action.refs or {})
            refs['alice'] = {**(refs.get('alice') or {}), 'source': PURPOSE, 'closed_by': CLOSED_BY_ALICE}
            action.refs, action.status = refs, 'complete'
            action.save()
        return None
    if action is not None and not _is_open(action) and not _closed_by_alice(action):
        return None                                  # an admin closed it: told, once
    admin = system_admin.current()
    if admin is None:
        logger.warning('reports_reps: %d rep login(s) and no system administrator', n)
        return None
    if select_lists.unlisted('action', {'purpose': PURPOSE}):
        select_lists.add_value('action', 'purpose', PURPOSE, label='Reps and reports')
    if action is None or not _is_open(action):
        action = Action(purpose=PURPOSE, status='planned', priority=3, assigned_to=[{'id': admin['id']}],
                        refs={'alice': {'source': PURPOSE}})
    title, body = _text(n)
    action.action = {'en': title}
    action.description = {'en': body}
    action.refs = {**(action.refs or {}), 'alice': {'source': PURPOSE, 'rep_logins': n}}
    action.save()
    return action.pk
