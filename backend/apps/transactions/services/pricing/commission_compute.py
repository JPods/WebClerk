"""
Commission Service — calculate, assign, and accrue commissions.

Three calculation methods:
  - revenue: rate_pct × level_factor × extended_price
  - margin:  rate_pct × level_factor × (extended_price - extended_cost)
  - script:  execute a stored script from the rep/vendor record

The price_level factor is the wc2 insight: a 10% commission with a 70% factor
for wholesale = 7% effective rate. This handles the reality that margins differ
by price level, so commissions should too.

Commission flows: quote → order → invoice. Set on quote, carried forward.
Posted to the GL in one place, when the invoice is journalized (accrue_commission), and taken back in
one place, when it is unjournalized (reverse_commission). Its rows carry source_model
'invoice_commission'; while any of them stands, commission is not set again nor posted again.

Users WILL override defaults. Design for it — every field is overridable at
the line level, and the header aggregates from lines.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional
import time

from django.apps import apps as dj_apps
from django.db import transaction


#: The documents a sale's commission is set on; it posts with the invoice.
POPULATED = ('quote', 'order', 'invoice')


def _now_ms():
    return int(time.time() * 1000)


def _get_setting_gl(setting_name: str, *keys: str) -> str:
    """Look up a GL account code from a Setting record's data JSON.

    Walks nested keys: _get_setting_gl('commission_config', 'gl_accounts', 'expense')
    reads Setting(name='commission_config').config['gl_accounts']['expense'].

    For flat keys: _get_setting_gl('gl_account_defaults', 'commission_expense')
    reads Setting(name='gl_account_defaults').config['commission_expense'].
    """
    try:
        Setting = dj_apps.get_model('core', 'Setting')
        setting = Setting.objects.filter(name=setting_name, is_active=True).first()
        if not setting or not setting.config:
            return ''
        val = setting.config
        for key in keys:
            if isinstance(val, dict):
                val = val.get(key)
            else:
                return ''
        return val if isinstance(val, str) and val.strip() else ''
    except Exception:
        return ''


# Default level factors — wc2 pattern
# Retail gets full commission, wholesale gets reduced, distributor gets less
DEFAULT_LEVEL_FACTORS = {
    'retail': 1.0,
    'wholesale': 0.7,
    'distributor': 0.5,
    'employee': 0.0,
    'cost': 0.0,
}


# ---------------------------------------------------------------------------
# The one commission formula (readme 111; Bill, 2026-11-12: "the source of truth is the server")
# ---------------------------------------------------------------------------

def _dec(value) -> Decimal:
    try:
        return Decimal(str(value if value not in (None, '') else 0))
    except Exception:
        return Decimal(0)


def as_rate(value):
    """A commission rate as the number it is, however it reached us: a rate typed on the rep's page was kept as the
    text it was typed as ("0", "10") until 2026-12-31 (browser pass m29, defect 37), and text "0" is not the number
    0 to a comparison. Nothing typed is no rate, 0. None when it is not a number at all."""
    if isinstance(value, bool):
        return None
    if value is None or (isinstance(value, str) and not value.strip()):
        return 0
    try:
        rate = Decimal(str(value).strip())
    except Exception:
        return None
    if not rate.is_finite():
        return None
    return int(rate) if rate == rate.to_integral_value() else float(rate)


def commission_base(basis: str, amount, cost) -> Decimal:
    """What the rate is applied to: the line's margin, or its amount (revenue; a 'script'
    basis falls back to revenue until scripts run)."""
    return _dec(amount) - _dec(cost) if basis == 'margin' else _dec(amount)


def rep_amount(base, rate_pct, level_factor=1, split_pct=100) -> Decimal:
    """base × rate % × level factor × split %, in cents, half-up."""
    from common.decimals import money
    return money(_dec(base) * _dec(rate_pct) / 100 * _dec(level_factor) * _dec(split_pct) / 100)


def effective_rate(rate_pct, level_factor=1, split_pct=100) -> float:
    """rate % × level factor × split %, to four places, half-up."""
    from decimal import ROUND_HALF_UP
    rate = _dec(rate_pct) * _dec(level_factor) * _dec(split_pct) / 100
    return float(rate.quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP))


#: The browser says the same words (lineFields comm_rate).
NO_REP = ('A commission is owed to a rep and this one names none. Set the rep on the document and use '
          'Populate Commission, or set comm% to 0')


def names_no_rep(entry) -> bool:
    """A commission entry with a rate or an amount, and no rep it is owed to (L2p-005)."""
    return isinstance(entry, dict) and not entry.get('rep_id') and bool(
        _dec(entry.get('rate_pct') or 0) or _dec(entry.get('amount') or 0))


def settle_line_commission(commission, line_totals):
    """A line's commission with every amount computed here, from the rates the entry carries
    and the line's own totals. The save calls this with the totals (totals_compute.
    _recalculate_locked), so an amount the browser showed is a preview and is never what is
    stored. Returns None when there is nothing to compute: no reps, or already accrued."""
    if not isinstance(commission, dict) or commission.get('accrued'):
        return None
    reps = commission.get('reps')
    if not isinstance(reps, list) or not reps:
        return None
    totals = line_totals if isinstance(line_totals, dict) else {}
    out_reps, total = [], Decimal(0)
    for rep in reps:
        if not isinstance(rep, dict):
            continue
        basis = rep.get('basis') or commission.get('basis') or 'revenue'
        level = rep.get('level_factor', 1) if rep.get('level_factor') is not None else 1
        split = rep.get('split_pct', 100) if rep.get('split_pct') is not None else 100
        amount = rep_amount(commission_base(basis, totals.get('amount', 0), totals.get('cost', 0)),
                            rep.get('rate_pct', 0), level, split)
        total += amount
        out_reps.append({**rep, 'effective_rate': effective_rate(rep.get('rate_pct', 0), level, split),
                         'amount': float(amount)})
    return {**commission, 'reps': out_reps, 'total': float(total)}


def sum_header_commission(header_commission, line_commissions):
    """The document's commission as the sum of its lines': each rep's amount and the total.
    Returns None when no line names a rep (a document may carry a commission of its own,
    which is then left as it is) or when the document's commission is already accrued."""
    current = header_commission if isinstance(header_commission, dict) else {}
    if current.get('accrued'):
        return None
    by_rep, order, total, any_reps = {}, [], Decimal(0), False
    for comm in line_commissions:
        if not isinstance(comm, dict):
            continue
        for rep in comm.get('reps') or []:
            if not isinstance(rep, dict):
                continue
            any_reps = True
            rid = rep.get('rep_id', 0)
            if rid not in by_rep:
                by_rep[rid] = Decimal(0)
                order.append(rep)
            by_rep[rid] += _dec(rep.get('amount', 0))
            total += _dec(rep.get('amount', 0))
    if not any_reps:
        return None
    known = {r.get('rep_id', 0): r for r in (current.get('reps') or []) if isinstance(r, dict)}
    reps = []
    for rep in order:
        rid = rep.get('rep_id', 0)
        base = known.get(rid) or {k: rep.get(k) for k in ('rep_id', 'rep_ida', 'name', 'rate_pct', 'split_pct', 'basis')}
        reps.append({**base, 'amount': float(by_rep[rid])})
    return {**empty_commission(), **current, 'reps': reps, 'total': float(total),
            'basis': current.get('basis') or (order[0].get('basis') or 'revenue')}


def empty_commission() -> dict:
    """Empty commission object — the schema for header and line."""
    return {
        'reps': [],
        'total': 0.0,
        'basis': '',          # "revenue" | "margin" | "script" | "" (not set)
        'accrued': False,
        'dt_accrued': 0,
    }


def empty_rep_entry(rep_id: int = 0, rep_ida: str = '', name: str = '',
                    rate_pct: float = 0, split_pct: float = 100,
                    level_factor: float = 1.0, basis: str = 'revenue') -> dict:
    """One rep's commission entry."""
    return {
        'rep_id': rep_id,
        'rep_ida': rep_ida,
        'name': name,
        'rate_pct': rate_pct,
        'split_pct': split_pct,
        'level_factor': level_factor,
        'effective_rate': effective_rate(rate_pct, level_factor, split_pct),
        'basis': basis,
        'amount': 0.0,
        'override': False,
        'override_reason': '',
    }


def get_rep_commission_config(rep_id: int) -> dict:
    """Load commission config from rep's OrgBase record.

    Looks in org.financial.rep.commissions for rate_pct and
    org.config or org.prefs for level_factors and script.

    Returns: {rate_pct, basis, level_factors, script_id}
    """
    try:
        OrgBase = dj_apps.get_model('orgs', 'OrgBase')
        rep = OrgBase.objects.get(pk=rep_id)
        financial = rep.financial or {}
        rep_fin = financial.get('rep', {})
        commissions = rep_fin.get('commissions', {})

        prefs = rep.prefs or {}
        commission_prefs = prefs.get('commission', {})

        return {
            'rate_pct': as_rate(commissions.get('rate_pct', 0)) or 0,    # a number, however it was stored
            'basis': commission_prefs.get('basis', 'revenue'),
            'level_factors': commission_prefs.get('level_factors', DEFAULT_LEVEL_FACTORS),
            'script_id': commission_prefs.get('script_id', 0),
        }
    except Exception:
        return {'rate_pct': 0, 'basis': 'revenue', 'level_factors': DEFAULT_LEVEL_FACTORS, 'script_id': 0}


def get_customer_rep_ids(customer_id: int) -> list[int]:
    """The reps a customer's sales pay: the several that share them (``refs.links.reps``, which a bundle or the API
    writes), or else the one rep the customer form assigns (``rep_id``)."""
    OrgBase = dj_apps.get_model('orgs', 'OrgBase')
    customer = OrgBase.objects.filter(pk=customer_id).values('refs', 'rep_id').first()
    if customer is None:
        return []
    shared = ((customer['refs'] or {}).get('links') or {}).get('reps')
    ids = [r.get('id') or r.get('rep_id') for r in shared if isinstance(r, dict)] if isinstance(shared, list) else []
    return [i for i in ids if i] or ([customer['rep_id']] if customer['rep_id'] else [])


def document_rep_ids(header) -> list[int]:
    """The reps a quote, order or invoice pays (defect 22 of the browser walk, 2026-12-30: no screen put a rep on
    a line). Reps that share the customer's sales (``refs.links.reps``) stand as before. Otherwise the rep the
    document names, ``rep_id``, "the rep credited with this document": it starts as the customer's own
    (defaults.ORG_DEFAULT_FIELDS) and a person may change it on the form. Otherwise the customer's ``rep_id``."""
    OrgBase = dj_apps.get_model('orgs', 'OrgBase')
    refs = OrgBase.objects.filter(pk=header.customer_id).values_list('refs', flat=True).first() or {}
    if isinstance((refs.get('links') or {}).get('reps'), list) and refs['links']['reps']:
        return get_customer_rep_ids(header.customer_id)
    if getattr(header, 'rep_id', None):
        return [header.rep_id]
    return get_customer_rep_ids(header.customer_id)


def calculate_line_commission(
    line_price_extended: float,
    line_cost_extended: float,
    price_level: str,
    rep_configs: list[dict],
    basis_override: str = '',
) -> dict:
    """Calculate commission for one line.

    Args:
        line_price_extended: selling price × qty
        line_cost_extended: cost × qty
        price_level: 'retail', 'wholesale', 'distributor', etc.
        rep_configs: [{rep_id, rep_ida, name, rate_pct, split_pct, basis, level_factors}]
        basis_override: force basis for all reps on this line

    Returns: commission object for the line
    """
    reps = []
    total = Decimal(0)

    for config in rep_configs:
        rate_pct = config.get('rate_pct', 0)
        if rate_pct == 0:
            continue

        split_pct = config.get('split_pct', 100)
        basis = basis_override or config.get('basis', 'revenue')
        level_factors = config.get('level_factors', DEFAULT_LEVEL_FACTORS)
        level_factor = level_factors.get(price_level or 'retail', 1.0)

        amount = rep_amount(commission_base(basis, line_price_extended, line_cost_extended),
                            rate_pct, level_factor, split_pct)

        reps.append({
            'rep_id': config.get('rep_id', 0),
            'rep_ida': config.get('rep_ida', ''),
            'name': config.get('name', ''),
            'rate_pct': rate_pct,
            'split_pct': split_pct,
            'level_factor': level_factor,
            'effective_rate': effective_rate(rate_pct, level_factor, split_pct),
            'basis': basis,
            'amount': float(amount),
            'override': False,
            'override_reason': '',
        })
        total += amount

    return {
        'reps': reps,
        'total': float(total),
        'basis': basis_override or (rep_configs[0].get('basis', 'revenue') if rep_configs else ''),
        'accrued': False,
        'dt_accrued': 0,
    }


def standing_commission(model_name: str, pk: int) -> list:
    """The commission rows this document posted to the GL that no reversal has taken back."""
    GlJournal = dj_apps.get_model('accounts', 'GlJournal')
    rows = GlJournal.objects.filter(source_model=f'{model_name}_commission', source_id=pk)
    taken_back = GlJournal.objects.filter(reversal_of__in=rows.values('pk')).values('reversal_of')
    return list(rows.exclude(pk__in=taken_back).order_by('pk'))


def _refuse_if_posted(header, model_name: str) -> None:
    """Commission that is in the GL is not set again: the document would say one figure and the GL
    another, and the next journalize would post it a second time."""
    from apps.core.services.door import Refused
    if not (getattr(header, 'dt_journaled', 0) or (header.commission or {}).get('accrued')
            or standing_commission(model_name, header.pk)):
        return
    if model_name != 'invoice':
        coach = ('Set the commission on its invoice. What this document posted stays in the GL until accounting corrects '
                 'it there: tell them this document and the amount.')
    elif getattr(header, 'dt_journaled', 0):
        coach = 'Unjournalize the invoice first, with the reason; that takes its commission back out of the GL.'
    else:                    # unjournalized before 2026-12-28, when that left its commission in the GL
        coach = ('It is not journalized, but its commission still stands in the GL: journalize it, then unjournalize '
                 'it with the reason, and all of its commission is taken back.')
    raise Refused(409, 'commission_posted',
                  f'{model_name} {header.ida or header.pk} has posted its commission or is journalized, so its '
                  f'commission was not changed. {coach}', {'model_name': model_name, 'id': header.pk})


@transaction.atomic
def populate_transaction_commission(actor, transaction_id: int, model_name: str) -> dict:
    """Set the commission of a quote, order or invoice, and of its lines, from its customer's reps.

    Reads customer → reps → rep configs → calculates per line → aggregates to header, and saves it
    through the door as ``actor``, so a locked document refuses it and the log names the person
    (L2p-004). A line a person set by hand (override) stands. Refused once the commission is posted.

    Returns: {header_total, lines_updated, reps: [{rep_id, name, total}]}
    """
    from apps.core.services.door import Refused
    from apps.core.services.save import save_record
    if model_name not in POPULATED:
        raise Refused(400, 'no_commission', f'A {model_name} has no sales commission.', {'model_name': model_name})
    Header = dj_apps.get_model('transactions', model_name.capitalize())
    header = Header.objects.select_for_update().filter(pk=transaction_id).first()
    if header is None:
        raise Refused(404, 'not_found', f'{model_name.capitalize()} {transaction_id} not found.')
    _refuse_if_posted(header, model_name)
    if not header.customer_id:
        raise Refused(400, 'customer_required',
                      f'{model_name.capitalize()} {header.ida or header.pk} names no customer, so it has no reps.')

    OrgBase = dj_apps.get_model('orgs', 'OrgBase')
    rep_ids = list(dict.fromkeys(int(r) for r in document_rep_ids(header) if r))
    rep_configs = [
        # Several reps share evenly until someone says otherwise.
        {**get_rep_commission_config(rep.pk), 'rep_id': rep.pk, 'rep_ida': rep.ida, 'name': rep.company,
         'split_pct': round(100.0 / len(rep_ids), 2)}
        for rep in sorted(OrgBase.objects.filter(pk__in=rep_ids), key=lambda rep: rep_ids.index(rep.pk))]
    if not rep_configs:
        return {'header_total': 0, 'lines_updated': 0, 'reps': []}

    header_total, lines = 0.0, []
    rep_totals = {rc['rep_id']: 0.0 for rc in rep_configs}
    for line in header.lines.order_by('pk'):
        existing = line.commission or {}
        if any(r.get('override') for r in existing.get('reps') or []):
            header_total += existing.get('total', 0)
            continue
        totals = line.totals or {}
        price_ext = float(totals.get('amount', 0) or 0)
        if price_ext == 0:
            continue
        commission = calculate_line_commission(price_ext, float(totals.get('cost', 0) or 0),
                                               header.price_level or 'retail', rep_configs)
        lines.append({'id': line.pk, 'commission': commission})
        header_total += commission['total']
        for entry in commission['reps']:
            if entry['rep_id'] in rep_totals:
                rep_totals[entry['rep_id']] += entry['amount']

    # The server worked these out, so they pass the role's field list (as a converted document's do).
    save_record(actor, {'id': header.pk}, model_key=model_name, server_set={'lines': lines, 'commission': {
        'reps': [{**{k: rc[k] for k in ('rep_id', 'rep_ida', 'name', 'rate_pct', 'split_pct')},
                  'basis': rc.get('basis', 'revenue'), 'amount': round(rep_totals[rc['rep_id']], 2)}
                 for rc in rep_configs],
        'total': round(header_total, 2), 'basis': rep_configs[0].get('basis', 'revenue'),
        'accrued': False, 'dt_accrued': 0}})
    return {
        'header_total': round(header_total, 2),
        'lines_updated': len(lines),
        'reps': [{'rep_id': rc['rep_id'], 'name': rc['name'], 'total': round(rep_totals[rc['rep_id']], 2)}
                 for rc in rep_configs],
    }


def populate_commission(ctx) -> dict:
    """POST /wcapi/<quote|order|invoice>/<id>/populate_commission/: accounting and admins, and any employee
    where the company allows it (Bill, Q566: "Yes with a setting.company boolean to allow any staff")."""
    from apps.core.services import access
    from apps.core.services.company_profile import any_staff_sets_commission
    from apps.core.services.door import Refused
    actor = ctx.actor
    if actor.is_guarded and actor.role not in access.ACCOUNTING_ROLES and not any_staff_sets_commission():
        raise Refused(403, 'accounting_sets_commission',
                      'Setting the commission is for accounting and admins. The company profile\'s '
                      'commission.any_staff_may_populate opens it to every employee.')
    out = populate_transaction_commission(actor, ctx.obj.pk, ctx.model_key)
    ctx.obj.refresh_from_db()
    carried = any((line.commission or {}).get('reps') for line in ctx.obj.lines.all())
    return {**out, 'reps': ctx.obj.commission.get('reps') or [], 'populated': carried,
            'messages': _what_was_set(ctx.obj, ctx.model_key, out, carried)}


def _what_was_set(header, model_name: str, out: dict, carried: bool) -> list:
    """What Populate Commission did, in words: who is owed what, or why nothing was set and where that is put right."""
    name = f'{model_name} {header.ida or header.pk}'
    if not out['reps']:
        return [f'No commission was set: {name} names no rep, and its customer has none. Choose the rep in rep_id '
                f'on this {model_name} (or on the customer, for every document of theirs), save, and choose '
                f'Workflow, Populate Commission again.']
    if not carried:
        who = ', '.join(rep['name'] or f"rep {rep['rep_id']}" for rep in out['reps'])
        return [f'No commission was set on {name}: the commission rate of {who} is 0, or no line has an amount. '
                f"The rate is on the rep's own record, financial.rep.commissions.rate_pct; a line's rate can also "
                f'be typed in comm% (the C button above the lines).']
    owed = ', '.join(f"{rep.get('name') or rep.get('rep_id')} {_dec(rep.get('amount')):.2f}"
                     for rep in (header.commission or {}).get('reps') or [])
    return [f'Commission on {name}: {owed}']


def is_credit_memo(invoice) -> bool:
    """A credit memo is an invoice whose total is below zero. It has no pointer to the invoice it credits."""
    return _dec((getattr(invoice, 'totals', None) or {}).get('total')) < 0


def carries_reps(invoice) -> bool:
    """The invoice or one of its lines names a rep or a rate."""
    held = [invoice.commission, *invoice.lines.values_list('commission', flat=True)]
    return any(isinstance(c, dict) and c.get('reps') for c in held)


def fill_credit_memo(ctx) -> list:
    """An invoice that this save made a credit memo, entered bare, takes its customer's reps by Populate Commission
    (Bill, Q876). Bare: not made from the invoice it credits (invoice~credit_memo), which took that invoice's reps, nor made from an order, whose
    commission came with it. Once: at the save that takes its total below zero or names its customer, so reps a
    person then removes stay removed, and journalizing says none was taken back. What to say."""
    from apps.transactions.services import reversal
    memo = ctx.obj
    if not is_credit_memo(memo) or not memo.customer_id or memo.dt_journaled or (memo.commission or {}).get('accrued'):
        return []
    was = ctx.was or {}
    if reversal.word(was.get('status')) in reversal.NEGATING:
        return []                       # set back from void: it has the reps it had, or none if a person took them off
    if _dec((was.get('totals') or {}).get('total')) < 0 and 'customer' not in ctx.changed:
        return []                       # it was a credit memo for this customer before this save
    from apps.transactions.services.credit_memo import credits_an_invoice
    if credits_an_invoice(memo) or memo.parent_id or carries_reps(memo):
        return []
    out = populate_transaction_commission(ctx.actor, memo.pk, 'invoice')
    memo.refresh_from_db()
    if not out['lines_updated']:
        return []
    owed = ', '.join(f"{rep['name']} {rep['total']:.2f}" for rep in out['reps'])
    return [f"Credit memo {memo.ida or memo.pk} takes back commission from this customer's reps: {owed}. Change or "
            f"remove it on the lines before journalizing if the invoice it credits paid another rep or rate."]


def register() -> None:
    from apps.core.services import access
    from apps.core.services.verbs import register_command
    for model_key in POPULATED:
        register_command(model_key, 'populate_commission', populate_commission, says=('lines_updated', 'populated', 'messages'),
                         roles=access.EMPLOYEE_ROLES, shows={'header_total': 'commission.total', 'reps': 'commission.reps'})


def accrue_commission(invoice_id: int) -> dict:
    """Post an invoice's commission to the GL. Called by journalize_invoice, and by nothing else: a
    sale's commission is posted once, with its invoice, so an order never posts any (L2p-002).

    Creates GL entries: Commission Expense (debit) / Commission Payable (credit)
    per rep; for a negative amount (a credit memo) the other way round. Marks commission as accrued.

    Returns: {created: int, entries: [{rep, account, debit, credit}]}
    """
    Invoice = dj_apps.get_model('transactions', 'Invoice')
    header = Invoice.objects.get(pk=invoice_id)
    if not header.dt_journaled:
        return {'created': 0, 'error': f'Invoice {header.ida} is not journalized; its commission posts with it'}
    if standing_commission('invoice', invoice_id):
        return {'created': 0, 'error': f'The commission of invoice {header.ida} is already in the GL'}

    comm = header.commission or {}
    if comm.get('accrued'):
        return {'created': 0, 'error': 'Already accrued'}

    reps = comm.get('reps', [])
    if not reps:
        return {'created': 0, 'error': 'No commission to accrue'}
    if any(names_no_rep(rep) for rep in reps):
        return {'created': 0, 'error': NO_REP}

    # Resolve GL accounts: commission object → rep record → commission_config setting → gl_account_defaults setting → hardcoded
    comm_gl = comm.get('gl', {})

    created = 0
    entries = []

    with transaction.atomic():
        for rep in reps:
            amount = float(_dec(rep.get('amount', 0)))
            if not amount:
                continue

            # Per-rep GL resolution chain
            rep_gl = {}
            rep_id = rep.get('rep_id')
            if rep_id:
                try:
                    OrgBase = dj_apps.get_model('orgs', 'OrgBase')
                    rep_org = OrgBase.objects.get(pk=rep_id)
                    rep_gl = (rep_org.gl_accounts or {})
                except Exception:
                    pass

            from apps.accounts.services.chart import role_account
            from apps.accounts.services.gl_posting import post
            from apps.accounts.services.journalize import journal_ida
            # Resolution: invoice.commission.gl → rep.gl_accounts → commission_config → gl_account_defaults → hardcoded
            comm_expense = (
                comm_gl.get('expense')
                or rep_gl.get('commission_expense') or rep_gl.get('expense')
                or _get_setting_gl('commission_config', 'gl_accounts', 'expense')
                or _get_setting_gl('gl_account_defaults', 'commission_expense')
                or role_account('commission_expense', used_by=f'commission on {header.ida}')
            )
            comm_payable = (
                comm_gl.get('payable')
                or rep_gl.get('commission_payable') or rep_gl.get('payable')
                or _get_setting_gl('commission_config', 'gl_accounts', 'payable')
                or _get_setting_gl('gl_account_defaults', 'commission_payable')
                or role_account('commission_payable', used_by=f'commission on {header.ida}')
            )

            rep_name = rep.get('name', f"Rep #{rep.get('rep_id', '?')}")
            # The ida names the document; which rep is carried in metadata, not appended —
            # appending it (and -EXP/-PAY) overflowed ida's 40 characters (B-2).
            ida = journal_ida('CM', header.ida)
            rep_meta = {'rep_id': rep_id, 'rep_ida': rep.get('rep_ida', ''), 'rep_name': rep_name}

            # A credit memo's commission is negative: it takes back what the invoice it credits posted, so the
            # same two accounts take the other side (Bill, Q871). Paid to the rep already or not, it posts: the
            # payable then shows what the rep owes back.
            sides = (((comm_expense, 'debit'), (comm_payable, 'credit')) if amount > 0 else
                     ((comm_payable, 'debit'), (comm_expense, 'credit')))
            created += len(post([
                dict(ida=ida, account=account, source='automation', type='general', source_id=invoice_id,
                     source_model='invoice_commission', metadata=rep_meta, **{side: abs(amount)})
                for account, side in sides]))
            entries += [{'rep': rep_name, 'account': account, 'debit': 0, 'credit': 0, side: abs(amount)}
                        for account, side in sides]

        # Mark accrued
        comm['accrued'] = True
        comm['dt_accrued'] = _now_ms()
        header.commission = comm
        Invoice.objects.filter(pk=invoice_id).update(commission=comm, dt_modified=_now_ms())

    return {'created': created, 'entries': entries, 'total_accrued': comm.get('total', 0)}


def reverse_commission(invoice, reason: str) -> int:
    """Take an invoice's standing commission rows back out of the GL (mirror entries) and clear its
    posted mark on the record given, which the caller saves: the lines' commission is then worked
    out again as the invoice is corrected, and journalizing posts the corrected figure. Every
    standing row goes, so a commission an older version posted twice is taken back whole."""
    from apps.accounts.services.ledger_balance import reverse_gl_entries
    count = reverse_gl_entries(invoice, reason=reason, source_model='invoice_commission')
    if isinstance(invoice.commission, dict) and invoice.commission.get('accrued'):
        invoice.commission = {**invoice.commission, 'accrued': False, 'dt_accrued': 0}
    return count


# ---------------------------------------------------------------------------
# Commission Report — data gathering for print reports
# ---------------------------------------------------------------------------

def get_commission_report(
    period_start: str,
    period_end: str,
    rep_id: Optional[int] = None,
    model_name: str = 'invoice',
) -> dict:
    """Gather commission data for a date range.

    Two modes:
      - rep_id=None → company summary by rep (all reps)
      - rep_id=N → individual rep statement with invoice detail

    Args:
        period_start: ISO date string YYYY-MM-DD
        period_end: ISO date string YYYY-MM-DD
        rep_id: filter to one rep (optional)
        model_name: 'invoice' (default — commissions accrue on invoices)

    Returns dict with 'reps' (summary) and 'detail' (per-invoice lines).
    """
    from datetime import datetime

    Model = dj_apps.get_model('transactions', 'Invoice')
    OrgBase = dj_apps.get_model('orgs', 'OrgBase')

    # Parse dates — dt_created is stored as epoch ms
    try:
        dt_start = datetime.fromisoformat(period_start)
        dt_end = datetime.fromisoformat(period_end + 'T23:59:59') if 'T' not in period_end else datetime.fromisoformat(period_end)
    except (ValueError, TypeError):
        return {'error': 'Invalid date format. Use YYYY-MM-DD.'}

    start_ms = int(dt_start.timestamp() * 1000)
    end_ms = int(dt_end.timestamp() * 1000)

    # Query invoices with commission data in the period
    # An invoice that ended out of the GL earned no commission: it is in no rep's figures or count (Bill, Q875).
    from apps.transactions.services.ended import worth_nothing
    invoices = Model.objects.filter(
        dt_created__gte=start_ms,
        dt_created__lte=end_ms,
        ).exclude(commission__isnull=True).exclude(worth_nothing(Model))

    # Aggregate by rep
    rep_summary = {}   # rep_id → {name, ida, rate_pct, basis, sales, commission, invoices, accrued, paid, pending, detail[]}
    total_sales = Decimal('0')
    total_commission = Decimal('0')
    total_invoices = 0

    for inv in invoices:
        comm = inv.commission or {}
        reps = comm.get('reps', [])
        if not reps:
            continue

        inv_total = Decimal(str((inv.totals or {}).get('total', 0) or 0))
        inv_ida = inv.ida or f'INV-{inv.pk}'
        inv_date = ''
        if inv.dt_created:
            try:
                inv_date = datetime.fromtimestamp(inv.dt_created / 1000).strftime('%Y-%m-%d')
            except (OSError, ValueError):
                inv_date = str(inv.dt_created)

        # Customer name
        cust_name = ''
        if inv.customer_id:
            try:
                cust = OrgBase.objects.get(pk=inv.customer_id)
                cust_name = cust.display_name or ''
            except OrgBase.DoesNotExist:
                cust_name = f'Org #{inv.customer_id}'

        for rep_entry in reps:
            rid = rep_entry.get('rep_id', 0)
            if rep_id is not None and rid != rep_id:
                continue

            amount = Decimal(str(rep_entry.get('amount', 0) or 0))

            if rid not in rep_summary:
                rep_summary[rid] = {
                    'rep_id': rid,
                    'rep_ida': rep_entry.get('rep_ida', ''),
                    'name': rep_entry.get('name', f'Rep #{rid}'),
                    'rate_pct': rep_entry.get('rate_pct', 0),
                    'basis': rep_entry.get('basis', ''),
                    'sales_credited': Decimal('0'),
                    'commission_earned': Decimal('0'),
                    'invoice_count': 0,
                    'accrued': Decimal('0'),
                    'paid': Decimal('0'),
                    'pending': Decimal('0'),
                    'detail': [],
                }

            rs = rep_summary[rid]
            split_pct = Decimal(str(rep_entry.get('split_pct', 100) or 100))
            credited = (inv_total * split_pct / Decimal('100')).quantize(Decimal('0.01'))
            rs['sales_credited'] += credited
            rs['commission_earned'] += amount
            rs['invoice_count'] += 1

            if comm.get('accrued'):
                rs['accrued'] += amount
            else:
                rs['pending'] += amount

            rs['detail'].append({
                'invoice_id': inv.pk,
                'invoice_ida': inv_ida,
                'date': inv_date,
                'customer': cust_name,
                'sale_amount': float(inv_total),
                'credited': float(credited),
                'rate_pct': rep_entry.get('rate_pct', 0),
                'effective_rate': rep_entry.get('effective_rate', 0),
                'commission': float(amount),
                'accrued': comm.get('accrued', False),
            })

        total_sales += inv_total
        total_invoices += 1

    # Build output
    rep_list = []
    for rs in sorted(rep_summary.values(), key=lambda x: x['name']):
        rep_list.append({
            'rep_id': rs['rep_id'],
            'rep_ida': rs['rep_ida'],
            'name': rs['name'],
            'basis': rs['basis'],
            'rate_pct': rs['rate_pct'],
            'sales_credited': float(rs['sales_credited']),
            'commission_earned': float(rs['commission_earned']),
            'invoice_count': rs['invoice_count'],
            'accrued': float(rs['accrued']),
            'paid': float(rs['paid']),
            'pending': float(rs['pending']),
            'detail': rs['detail'],
        })
        total_commission += rs['commission_earned']

    return {
        'period_start': period_start,
        'period_end': period_end,
        'reps': rep_list,
        'total_sales': float(total_sales),
        'total_commission': float(total_commission),
        'total_invoices': total_invoices,
    }


# ---------------------------------------------------------------------------
# Partial-Payment Commission Scaling (wc2 pattern)
# ---------------------------------------------------------------------------

def scale_commission_on_cash(invoice_id: int) -> dict:
    """Scale commission proportionally when partial payment is received.

    WC2 insight: if a customer pays 90% of an invoice, the rep earns 90%
    of the accrued commission. This prevents overpaying reps on invoices
    that are never fully collected.

    Call this after a cash entry is applied to an invoice.

    Returns: {invoice_id, cash_fraction, reps: [{rep_id, original, scaled}]}
    """
    Invoice = dj_apps.get_model('transactions', 'Invoice')
    Ledger = dj_apps.get_model('accounts', 'Ledger')

    try:
        invoice = Invoice.objects.get(pk=invoice_id)
    except Invoice.DoesNotExist:
        return {'error': f'Invoice {invoice_id} not found'}

    comm = invoice.commission or {}
    if not comm.get('reps'):
        return {'invoice_id': invoice_id, 'cash_fraction': 0, 'reps': []}

    # Calculate payment fraction from ledger
    ledgers = Ledger.objects.filter(invoice_id=invoice_id)
    total_original = sum(
        abs(Decimal(str(l.value_original)))
        for l in ledgers if l.model_name == 'invoice'
    )
    total_paid = sum(
        abs(Decimal(str(l.value_original)))
        for l in ledgers if l.model_name == 'cash'
    )

    if total_original <= 0:
        return {'invoice_id': invoice_id, 'cash_fraction': 0, 'reps': []}

    cash_fraction = float(min(total_paid / total_original, Decimal('1')))

    # Scale each rep's commission
    scaled_reps = []
    for rep in comm.get('reps', []):
        original = rep.get('amount', 0)
        scaled = float(rep_amount(original, 100, cash_fraction))
        rep['amount_scaled'] = scaled
        rep['cash_fraction'] = cash_fraction
        scaled_reps.append({
            'rep_id': rep.get('rep_id'),
            'name': rep.get('name', ''),
            'original': original,
            'scaled': scaled,
        })

    comm['cash_fraction'] = cash_fraction
    invoice.commission = comm
    Invoice.objects.filter(pk=invoice_id).update(
        commission=comm, dt_modified=_now_ms()
    )

    return {
        'invoice_id': invoice_id,
        'cash_fraction': cash_fraction,
        'reps': scaled_reps,
    }
