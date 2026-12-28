"""Finance charges — interest on past-due customer balances, as records.

Each monthly assessment creates, per customer with a qualifying past-due
balance, one finance-charge invoice: a single finance-charge line, due on
receipt, journalized (AR / finance_charge_income) with its own AR ledger so it
ages and appears on the statement like any other invoice. The charge is a
record someone can see, question, and reverse; totals only summarize it.

Rules come from company profile config.receivables (no defaults — a missing
key stops the run with the key named):
  finance_charge_pct          monthly percent of the past-due balance (1.1 = 1.1%)
  finance_charge_grace_days   days past due before a balance is charged
  finance_charge_term         Term ida for the charge invoice (DOR)
  finance_charge_minimum      smallest charge worth issuing, in currency

Balances already created by a finance charge are not charged again (no
interest on interest). One assessment per customer per month.

``charges_by_row`` is the one calculation: the charge is made from it, and the Statement and the
aging report print it, so a customer reads what would be charged (L2b-023).
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from django.apps import apps as dj_apps
from django.db import transaction

from apps.accounts.services.aging import days_late

logger = logging.getLogger(__name__)

REQUIRED_KEYS = ('finance_charge_pct', 'finance_charge_grace_days', 'finance_charge_term', 'finance_charge_minimum')


def receivables_config() -> dict:
    """company profile config.receivables, or ValueError naming what is missing."""
    Setting = dj_apps.get_model('core', 'Setting')
    company = Setting.objects.filter(purpose='wc:company_profile', is_active=True).first()
    config = (company.config or {}).get('receivables') if company and isinstance(company.config, dict) else None
    if not isinstance(config, dict):
        raise ValueError('Company profile has no config.receivables section.')
    missing = [k for k in REQUIRED_KEYS if config.get(k) in (None, '')]
    if missing:
        raise ValueError(f'config.receivables is missing: {", ".join(missing)}.')
    return config


def charges_by_row(rows, as_of: date, config: dict) -> dict:
    """{ledger id: charge} for the month, from one customer's open ledger rows (dicts with id,
    model_name, parent_id, value_available and dt_due): the monthly percent of each invoice balance
    more than the grace days late. Empty when together they come to less than the smallest charge
    worth issuing. An invoice that is itself a finance charge is never charged."""
    rate = Decimal(str(config['finance_charge_pct'])) / 100
    grace = int(config['finance_charge_grace_days'])
    late = [r for r in rows if r['model_name'] == 'invoice' and (r['value_available'] or 0) > 0
            and (days_late(r['dt_due'], as_of) or 0) > grace]
    if not rate or not late:
        return {}
    Invoice = dj_apps.get_model('transactions', 'Invoice')
    own = set(Invoice.objects.filter(pk__in=[r['parent_id'] for r in late], refs__finance_charge__isnull=False)
              .values_list('pk', flat=True))
    charges = {r['id']: (Decimal(str(r['value_available'])) * rate).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
               for r in late if r['parent_id'] not in own}
    return charges if sum(charges.values()) >= Decimal(str(config['finance_charge_minimum'])) else {}


def charged_for(as_of: date, customer_ids) -> dict:
    """{customer: the invoice} of those already charged for the month of ``as_of``."""
    Invoice = dj_apps.get_model('transactions', 'Invoice')
    return dict(Invoice.objects.filter(customer_id__in=customer_ids, refs__finance_charge__period=as_of.strftime('%Y-%m'))
                .values_list('customer_id', 'ida'))


def finance_charges_due(as_of: date | None = None) -> dict:
    """Who would be charged for the month, and who was already. Writes nothing."""
    as_of = as_of or datetime.now(timezone.utc).date()
    config = receivables_config()
    Ledger = dj_apps.get_model('accounts', 'Ledger')
    by_org: dict[int, list] = {}
    for row in Ledger.objects.filter(source='AR', model_name='invoice', value_available__gt=0, org_id__isnull=False,
                                     dt_due__isnull=False).order_by('org_id', 'pk').values(
            'id', 'org_id', 'model_name', 'parent_id', 'value_available', 'dt_due'):
        by_org.setdefault(row['org_id'], []).append(row)
    names = dict(dj_apps.get_model('orgs', 'OrgBase').objects.filter(pk__in=by_org).values_list('pk', 'company'))
    result = {'as_of': as_of.isoformat(), 'period': as_of.strftime('%Y-%m'), 'rate_pct': float(config['finance_charge_pct']),
              'grace_days': int(config['finance_charge_grace_days']), 'charged': [], 'skipped': []}
    already = charged_for(as_of, by_org)
    for org_id, rows in by_org.items():
        charges = charges_by_row(rows, as_of, config)
        if not charges:
            continue
        name = names.get(org_id) or f'org {org_id}'
        if org_id in already:
            result['skipped'].append({'customer': name, 'reason': f"already assessed for {result['period']} ({already[org_id]})"})
            continue
        charged = [r for r in rows if r['id'] in charges]
        invoices = dj_apps.get_model('transactions', 'Invoice').objects.filter(pk__in=[r['parent_id'] for r in charged])
        result['charged'].append({
            'customer_id': org_id, 'customer': name, 'past_due': float(sum(r['value_available'] for r in charged)),
            'charge': float(sum(charges.values())), 'ledger_ids': sorted(charges),
            'invoices': sorted(invoices.values_list('ida', flat=True))})
    return result


def assess_finance_charges(actor, as_of: date | None = None) -> dict:
    """Make this month's finance-charge invoices through the door, in the name of ``actor`` (Q541):
    each is saved released and journalized, whole or not at all. Returns what was charged."""
    from apps.core.services.save import save_record
    from apps.core.services.verbs import run_command

    as_of = as_of or datetime.now(timezone.utc).date()
    term = str(receivables_config()['finance_charge_term'])
    result = finance_charges_due(as_of)
    due, result['charged'] = result['charged'], []
    for entry in due:
        with transaction.atomic():
            # One charge a month: a second run waits here for the first, then finds its invoice.
            dj_apps.get_model('orgs', 'OrgBase').objects.select_for_update().get(pk=entry['customer_id'])
            made = charged_for(as_of, [entry['customer_id']])
            if made:
                result['skipped'].append({'customer': entry['customer'], 'reason':
                                          f"already assessed for {result['period']} ({made[entry['customer_id']]})"})
                continue
            invoice = save_record(actor, {
                'model_name': 'invoice', 'customer': entry['customer_id'], 'status': 'released', 'terms': term,
                'lines': [{'line_type': 'finance-charge', 'quantity': {'active': 1}, 'cost': {'unit': 0},
                           'price': {'unit': entry['charge']},
                           'item': {'description': f"Finance charge {result['rate_pct']}% on {entry['past_due']:.2f} past due "
                                                   f"more than {result['grace_days']} days, as of {as_of.isoformat()} "
                                                   f"({', '.join(entry['invoices'])})"}}],
            }, server_set={'refs': {'finance_charge': {
                'period': result['period'], 'as_of': as_of.isoformat(), 'rate_pct': result['rate_pct'],
                'past_due': entry['past_due'], 'ledger_ids': entry['ledger_ids']}}}).obj
            total = Decimal(str((invoice.totals or {}).get('total') or 0))
            if total != Decimal(str(entry['charge'])):
                raise ValueError(f"Finance charge {invoice.ida} came to {total}, not {entry['charge']}; nothing was charged.")
            run_command(actor, 'journalize', 'invoice', invoice.pk, {})
        entry['invoice'] = invoice.ida
        result['charged'].append(entry)
        logger.info('Finance charge %s: %s %s on %s past due', invoice.ida, entry['customer'], entry['charge'], entry['past_due'])
    return result
