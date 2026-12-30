"""Who may run a report, on which records (Bill, 2026-11-29; the lead's ruling 2a).

GET /wcapi/report/run/ never asked the door about the record: any login printed any record by
id. Now, for every role:

- portal roles print nothing here (their documents are in the portal's Files dialog);
- a single-record run must name a record visible_queryset shows the login (else not found);
- a list run (no record) is the employees' (all-customer reports, ruling 1);
- a rep runs single-record reports only, and only those in company profile
  config.reports.rep_single_record — report idas, which a rename does not change. Unset, it is
  the company's Order Confirmation (the report whose config.template is order_confirmation); an
  empty list means none (Bill: "They will need to adjust it if they have reps to at least print
  individual order confirmations");
- the Balance Check (services/balance_report.py) is accounting's, an admin's and a superuser's (Q868), whatever
  record the list has selected.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

from django.db.models import Q

REP_SETTING = 'config.reports.rep_single_record'
DEFAULT_TEMPLATE = 'order_confirmation'


def rep_allowance() -> List[str]:
    """The idas of the reports a rep may print for one record."""
    from apps.core.models import Report
    from apps.core.services.company_profile import company_config
    section = company_config('reports')
    if 'rep_single_record' in section:
        value = section.get('rep_single_record')
        return [str(v) for v in value] if isinstance(value, list) else []
    return [r for r in Report.objects.filter(is_active=True, config__template=DEFAULT_TEMPLATE)
            .values_list('ida', flat=True) if r]


def rep_sees() -> Q:
    """The reports a rep is listed: those they may print, and the email of a document they may email (Q848)."""
    from apps.transactions.services.email_documents import ROLES
    return Q(ida__in=rep_allowance()) | Q(config__action='email_documents', target_model__in=[m for m, who in ROLES.items() if 'rep' in who])


def refusal(actor, report, model: str, record_id) -> Optional[Tuple[int, str, str]]:
    """(status, code, message) when this login may not run this report here; None when it may."""
    from apps.core.services import access
    role = actor.role
    if role is None or role in access.PORTAL_ROLES:
        return (403, 'staff_required', 'Reports are printed by company staff. Your own documents are on '
                'your portal page, under Files.')
    from apps.core.services import balance_report
    if balance_report.is_this(report):                  # of the whole books, for the roles it names; no record narrows it
        return balance_report.refusal(actor)
    if record_id:
        from apps.core.services.record_serialize import visible_queryset
        try:
            visible = visible_queryset(model, actor=actor)[1].filter(pk=int(record_id)).exists()
        except (TypeError, ValueError):
            visible = False
        if not visible:
            return (404, 'not_found', f'{model} #{record_id} not found.')
    elif role not in access.EMPLOYEE_ROLES:
        who = ', '.join(r for r in access.EMPLOYEE_ROLES if r != 'superuser')
        return (403, 'role_required', f'A report over a list of records is for employees ({who}). '
                'Open one record and print it.')
    if role == 'rep':
        if not record_id:
            return (403, 'role_required', 'A rep prints one record at a time.')
        if getattr(report, 'ida', None) not in rep_allowance():
            return (403, 'role_required', f'"{getattr(report, "name", "This report")}" is not one a rep '
                    f'prints. An admin adds its ida to {REP_SETTING} in the company profile.')
    return None
