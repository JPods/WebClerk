"""The Balance Check report: every check of balance_checker.check_balances, on a page a bookkeeper reads.

Bill, Q868: the balance check was a server command and no screen ran it. "We balance. We do not over police":
people may do what is discouraged, and this report is how the company sees that every action left the books
balanced. It is a Report record (ida RPT-BALANCE-CHECK, on the GL Journal list's Reports) whose config.template
names this page; render_report hands the run here, through GET /wcapi/report/run/ as every server-drawn report.

It only reads. It calls ``check_balances()`` with nothing narrowed, the same call ``manage.py check_balances``
makes, and adds no figure of its own: ``laid_out`` sorts the findings under the words balance_checker.EXPLAINED
keeps beside the checks, and ``page`` draws them. Who runs it: ``ROLES``.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

#: Report.config.template of the report this module draws.
TEMPLATE = 'balance_check'
#: The models with a record page at /<model>/<id> (frontend routes/recordRoutes.tsx): what a link may open.
PAGES = frozenset({'order', 'invoice', 'quote', 'purchase', 'workorder', 'receipt', 'requisition', 'cash',
                   'item', 'customer', 'vendor', 'manufacturer', 'employee', 'rep', 'package', 'ledger', 'pending'})
#: The kinds listed again under "Ended documents that still count".
ENDED = ('document.ended_but_counted', 'document.ended_but_moved', 'document.ended_but_standing')


def roles() -> Tuple[str, ...]:
    """Who runs the balance check: accounting, admin and a superuser (Q868). It shows every customer's and
    vendor's figures, whatever rows the role's lists show."""
    from apps.core.services.access import ACCOUNTING_ROLES
    return ACCOUNTING_ROLES


def is_this(report) -> bool:
    config = getattr(report, 'config', None)
    return isinstance(config, dict) and config.get('template') == TEMPLATE


def refusal(actor) -> Optional[Tuple[int, str, str]]:
    """(status, code, message) when this login may not run the balance check; None when it may."""
    role = getattr(actor, 'role', None)
    if role in roles():
        return None
    return (403, 'role_required', 'The Balance Check is run by accounting or an admin: it shows every customer\'s and '
            f'vendor\'s figures. Your role is {role or "none"}.')


def read(actor) -> Dict[str, Any]:
    """The whole check, for a role that may run it. Nothing is narrowed: every area, item, customer and vendor."""
    from apps.core.services.balance_checker import check_balances
    from apps.core.services.door import Refused
    refused = refusal(actor)
    if refused:
        raise Refused(*refused)
    return check_balances()


def laid_out(result: Dict[str, Any]) -> Dict[str, Any]:
    """``check_balances``' answer in the order a person reads it: a verdict, then every kind of check with its
    words and its findings. No figure is worked out here."""
    from apps.core.services.balance_checker import ADVISORY, AREAS, COULD_NOT_READ, COULD_NOT_RUN, EXPLAINED
    by_kind: Dict[str, List[dict]] = {}
    for finding in result['findings']:
        by_kind.setdefault(finding['check'], []).append(finding)
    stopped = {f['model']: f['message'] for f in by_kind.get(COULD_NOT_RUN, [])}
    ran = set(result['checked'])
    checks = []
    for kind, (area, name, coaching) in EXPLAINED.items():
        if kind == COULD_NOT_RUN or area not in ran:
            continue
        found = by_kind.pop(kind, [])
        state = ('could not run' if area in stopped else 'clean' if not found
                 else 'to look at' if kind in ADVISORY else 'differs')
        checks.append({'check': kind, 'area': area, 'area_name': AREAS[area], 'name': name, 'coaching': coaching,
                       'advice': kind in ADVISORY, 'state': state, 'findings': found})
    by_kind.pop(COULD_NOT_RUN, None)
    # Records a figure of which is no number: not compared, so not known to balance.
    unread = by_kind.pop(COULD_NOT_READ, [])
    checks.append({'check': COULD_NOT_READ, 'area': None, 'area_name': 'The check itself', 'name': EXPLAINED[COULD_NOT_READ][1],
                   'coaching': EXPLAINED[COULD_NOT_READ][2], 'advice': False, 'state': 'not read' if unread else 'clean',
                   'findings': unread})
    # A kind the checks write and EXPLAINED does not name is still a difference: shown under its own code.
    for kind, found in by_kind.items():
        checks.append({'check': kind, 'area': None, 'area_name': 'Other', 'name': kind, 'advice': kind in ADVISORY,
                       'coaching': 'No words are written for this kind of difference yet: report it as shown.',
                       'state': 'to look at' if kind in ADVISORY else 'differs', 'findings': found})
    differing = [c for c in checks if c['state'] == 'differs']
    verdict = 'not verified' if stopped or unread else 'balanced' if result['balanced'] else 'not balanced'
    assert (verdict == 'balanced') == (result['balanced'] and not differing), 'the page and the check disagree'
    return {'verdict': verdict, 'dt_checked': result['dt_checked'], 'database': result['database'],
            'stopped': stopped, 'unread': len(unread), 'checks': checks,
            'differences': sum(len(c['findings']) for c in differing),
            'advice': sum(len(c['findings']) for c in checks if c['state'] == 'to look at')}


# ── the page ────────────────────────────────────────────────────────────────────────────────────────────────────

_CSS = """
.verdict { font-size: 13pt; font-weight: bold; padding: 8pt 10pt; margin: 8pt 0 4pt 0; border: 1.5pt solid #222; }
.verdict.balanced { border-color: #1a7f37; color: #1a7f37; }
.verdict.out { border-color: #b42318; color: #b42318; }
.ran { color: #555; margin-bottom: 10pt; }
h2 { font-size: 11.5pt; margin: 14pt 0 4pt 0; border-bottom: 0.75pt solid #999; }
h2, h3, .coach { page-break-after: avoid; }
tr { page-break-inside: avoid; }
h3 { font-size: 10.5pt; margin: 12pt 0 2pt 0; }
.coach { margin: 2pt 0 5pt 0; }
.state-clean { color: #1a7f37; }
.state-differs, .state-could-not-run, .state-not-read { color: #b42318; font-weight: bold; }
.state-to-look-at { color: #9a6700; font-weight: bold; }
.words { color: #444; font-size: 8.5pt; }
a { color: #0b57d0; }
"""


def _figure(value) -> str:
    if value is None:
        return ''
    text = f'{float(value):,.4f}'.rstrip('0')
    whole, _, cents = text.partition('.')
    return f'{whole}.{cents.ljust(2, "0")}'


def _times(dt_checked: str) -> str:
    """When it ran, from the stored UTC stamp: in the company's time (company profile regional.timezone) with the
    UTC beside it, or in UTC alone, saying so, when the profile names no zone that can be read."""
    from apps.core.services.door import Refused
    from apps.transactions.services.time_sheet import company_zone
    at = datetime.strptime(dt_checked, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    utc = f'{at:%Y-%m-%d %H:%M:%S} UTC'
    try:
        zone = company_zone()
    except Refused:
        zone = timezone.utc
    if zone is timezone.utc:
        return f'{utc} (the company profile names no time zone, regional.timezone, to show it in)'
    local = at.astimezone(zone)
    return f'{local:%Y-%m-%d %H:%M:%S} {local.tzname()} ({utc})'


def _names(findings: List[dict]) -> Dict[Tuple[str, int], Tuple[str, str]]:
    """{(model, id): (page model, words)} for every record the findings name: what it is called, and the
    page that opens it. An org's page is its kind's (customer, vendor)."""
    from django.apps import apps as dj_apps
    from apps.core.services.door import Refused, resolve_model
    wanted: Dict[str, set] = {}
    for f in findings:
        for model, pk in [(f['model'], f['record_id'])] + [(a['model'], a['record_id']) for a in f.get('also', [])]:
            if str(pk or '').isdigit():
                wanted.setdefault(model, set()).add(int(pk))
    names: Dict[Tuple[str, int], Tuple[str, str]] = {}
    for model, ids in wanted.items():
        if model == 'org':
            rows = dj_apps.get_model('orgs', 'OrgBase').objects.filter(pk__in=ids).values_list('pk', 'org_type', 'ida', 'company')
            for pk, kind, ida, company in rows:
                names[(model, pk)] = (kind or '', ' '.join(str(x) for x in (kind, ida, company) if x))
            continue
        try:
            model_cls = resolve_model(model)[0]
        except Refused:                                 # a line or a layer: no model at the door, named by its number
            continue
        fields = {f.name for f in model_cls._meta.get_fields()}
        for pk, ida in model_cls._base_manager.filter(pk__in=ids).values_list('pk', 'ida' if 'ida' in fields else 'pk'):
            names[(model, pk)] = (model, f'{model} {ida if "ida" in fields and ida else f"#{pk}"}')
    return names


def _link(names, model, pk, base: str) -> str:
    """One record as a link a person opens, or as plain words when it has no page or is gone."""
    from apps.core.services.render_report import _safe
    if pk is None:
        return ''
    page, words = names.get((model, int(pk)) if str(pk).isdigit() else (model, pk), ('', f'{model} #{pk}'))
    if page in PAGES and base:
        return f'<a href="{_safe(base)}/{page}/{int(pk)}">{_safe(words)}</a>'
    return _safe(words)


def _rows(findings: List[dict], names, base: str) -> str:
    from apps.core.services.render_report import _safe
    out = ''
    for f in findings:
        about = _link(names, f['model'], f['record_id'], base) or _safe(f['model'].replace('_', ' '))
        field = f' <span class="words">{_safe(f["field"])}</span>' if f.get('field') else ''
        involved = ', '.join(filter(None, (_link(names, a['model'], a['record_id'], base) for a in f.get('also', []))))
        has = 'have' in f
        out += (f'<tr><td>{about}{field}</td>'
                f'<td class="text-right">{_figure(f["have"]) if has else ""}</td>'
                f'<td class="text-right">{_figure(f["expect"]) if has else ""}</td>'
                f'<td class="text-right">{_figure(f["gap"]) if has else ""}</td>'
                f'<td>{involved}</td></tr>'
                f'<tr><td colspan="5" class="words">{_safe(f["message"])}</td></tr>')
    return out


_HEAD = ('<thead><tr><th>What</th><th class="text-right">It shows</th><th class="text-right">Its records say</th>'
         '<th class="text-right">Difference</th><th>Also involved</th></tr></thead>')


def page(result: Dict[str, Any], company: Dict[str, Any]) -> str:
    """The page, from ``check_balances``' answer."""
    from django.conf import settings
    from apps.core.services.render_report import _BASE_CSS, _render_header, _safe
    laid = laid_out(result)
    base = (getattr(settings, 'PORTAL_URL', '') or '').rstrip('/')
    names = _names(result['findings'])
    checks = laid['checks']

    if laid['verdict'] == 'balanced':
        verdict = (f'<div class="verdict balanced">The books balance. All {len(checks)} checks ran and none found a '
                   f'difference.</div>')
    elif laid['verdict'] == 'not verified':
        verdict = ('<div class="verdict out">Not verified. ' + ' '.join(_safe(m) for m in laid['stopped'].values())
                   + (f' {laid["unread"]} record(s) hold something that is no number where a figure belongs, and were not '
                      f'compared.' if laid['unread'] else '')
                   + (f' The checks that ran found {laid["differences"]} difference(s).' if laid['differences'] else '')
                   + '</div>')
    else:
        kinds = sum(1 for c in checks if c['state'] == 'differs')
        verdict = (f'<div class="verdict out">Not balanced: {laid["differences"]} difference(s) in {kinds} of '
                   f'{len(checks)} checks. Each is listed below with what to do.</div>')
    advice = (f' {laid["advice"]} item(s) to look at are listed as advice: they are for a person to settle and are '
              f'no imbalance of the books.' if laid['advice'] else '')
    ran = f'<div class="ran">Run {_safe(_times(laid["dt_checked"]))}. This report only reads: it repairs nothing.{advice}</div>'

    summary, area = '', object()
    for c in checks:
        if c['area_name'] != area:
            area = c['area_name']
            summary += f'<tr><td colspan="2"><strong>{_safe(area)}</strong></td></tr>'
        n = len(c['findings'])
        said = (c['state'] if c['state'] in ('clean', 'could not run') else f'{n} {c["state"]}' if c['advice'] or c['state'] == 'not read'
                else f'{n} differ' + ('s' if n == 1 else ''))
        summary += (f'<tr><td>{_safe(c["name"])}</td>'
                    f'<td class="state-{c["state"].replace(" ", "-")}">{_safe(said)}</td></tr>')

    detail = ''
    for c in checks:
        if not c['findings'] or c['check'] in ENDED:
            continue
        detail += (f'<h3>{_safe(c["name"])}{" (advice)" if c["advice"] else ""}</h3>'
                   f'<div class="coach">{_safe(c["coaching"])}</div>'
                   f'<table class="data-table">{_HEAD}<tbody>{_rows(c["findings"], names, base)}</tbody></table>')
    if not detail:
        detail = '<p>None.</p>'

    ended = ''
    for c in checks:
        if c['check'] in ENDED and c['findings']:
            ended += (f'<h3>{_safe(c["name"])}{" (advice)" if c["advice"] else ""}</h3>'
                      f'<div class="coach">{_safe(c["coaching"])}</div>'
                      f'<table class="data-table">{_HEAD}<tbody>{_rows(c["findings"], names, base)}</tbody></table>')
    if not ended:
        ended = ('<p>None: no void, canceled or deleted document still counts.</p>'
                 if 'ended_documents' in result['checked'] and 'ended_documents' not in laid['stopped']
                 else '<p>Not known: the check of documents that ended did not run.</p>')

    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>{_BASE_CSS}{_CSS}</style></head><body>
    {_render_header(company, "Balance Check")}
    {verdict}
    {ran}
    <h2>Every check</h2>
    <table class="data-table"><thead><tr><th>What is compared</th><th>Result</th></tr></thead><tbody>{summary}</tbody></table>
    <h2>Differences</h2>
    {detail}
    <h2>Ended documents that still count</h2>
    {ended}
    </body></html>"""


def own_page(actor, company: Dict[str, Any]) -> Tuple[str, int]:
    """(the page, how many findings it lists) for render_report."""
    result = read(actor)
    return page(result, company), len(result['findings'])
