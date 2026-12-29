"""
Aged Receivables Report Service
================================

Produces the data for two documents:
1. Aged Receivables Report (internal) — all customers with aging detail
2. Customer Statement (customer-facing) — single customer with response area

Both share the same data structure. The print layout JSON controls presentation.

What is owed comes from the invoices' Ledger records. What was paid and not applied comes from the
payments themselves: only a Cash record's own `available` is authoritative.
Company settings control the finance charge rate and send thresholds; the Statement report holds its notices.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from django.apps import apps as dj_apps
from django.db import models
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast

from apps.accounts.services.aging import GROUPS, age_group, days_late, company_today
from apps.accounts.services.finance_charges import charged_for, charges_by_row, receivables_config
from apps.transactions.services.validate_status import open_documents


def _to_date(dt) -> Optional[date]:
    if dt is None:
        return None
    if isinstance(dt, datetime):
        return dt.date()
    return dt


#: The documents a receivable echoes.
DOCUMENTS = ('invoice', 'cash')
#: A balance's parts: what is owed by how late it is, less the payments not applied to anything.
PARTS = (*GROUPS, 'credits')
#: The line for payments and invoices that name no customer.
NO_CUSTOMER = '(no customer)'
#: What a payment's line is called. The customer reads these on a Statement: the sign alone does not say
#: who paid whom (Bill, 2026-12-20).
PAYMENT_RECEIVED, PAID_TO_CUSTOMER, CREDIT_MEMO = 'Payment received', 'Paid to customer', 'Credit Memo'
#: A ledger row whose invoice or payment was deleted is owed on no document: the line says so.
NO_DOCUMENT = '(no document)'


def readable_customer_ids(actor) -> Optional[list]:
    """The customers whose receivables ``actor`` may read: None for every customer, else their ids.

    Receivables are ledger rows by customer, so the reader must be shown both by their role
    (visible_queryset): a role with no block on the ledger reads no one's, and a role that is
    shown only some customers (a rep's own) reads only theirs (L2c-022). A role from which no
    customer and no ledger row is held back reads the whole ledger, as before, the rows that
    name no customer among them.
    """
    from apps.core.services.record_serialize import get_queryset, visible_queryset
    customers = visible_queryset('customer', actor=actor)[1]
    ledgers = visible_queryset('ledger', actor=actor)[1]
    holds_back_customers = get_queryset('customer', actor=actor)[1].exclude(pk__in=customers.values('pk')).exists()
    holds_back_ledgers = get_queryset('ledger', actor=actor)[1].exclude(pk__in=ledgers.values('pk')).exists()
    if not holds_back_customers and not holds_back_ledgers:
        return None
    ids = set(customers.values_list('pk', flat=True))
    if holds_back_ledgers:
        ids &= set(ledgers.filter(org_id__in=ids).values_list('org_id', flat=True))
    return sorted(ids)


def unapplied_payments(customer_ids: Optional[list] = None) -> list:
    """Each payment with money still available, shaped as a ledger row: one received is negative, for it
    lowers what is owed; one we paid the customer is positive, for it raises it.

    Whose it is, and whether it is a receivable at all, is cash_account_of's answer, as for its ledger
    row. One that names no one has org_id None: money we hold and cannot say whose, to be corrected
    (Bill, 2026-12-20).
    """
    from apps.accounts.services.terms_ledger import cash_account_of
    Cash = dj_apps.get_model('transactions', 'Cash')
    rows = []
    for cash in Cash.objects.exclude(available=0).select_related('invoice').order_by('pk'):
        account = cash_account_of(cash, cash.invoice)
        if account is None or account[0] != 'AR':
            continue
        org_id = account[1]
        if customer_ids is not None and org_id not in customer_ids:
            continue
        rows.append({'org_id': org_id, 'model_name': 'cash', 'parent_id': cash.pk, 'dt_due': None,
                     'value_original': -cash.signed_amount, 'value_available': -cash.signed_available})
    return rows


def oldest_uncovered_days(owed: list, credit: Decimal) -> int:
    """How late the oldest invoice is that the customer's credit does not cover in full, from (days late,
    open amount) pairs; 0 when it covers every one. It covers the oldest due date first.

    `credit` is their unapplied payments and what credit memos and overpaid invoices leave them, each
    negative; money we paid them counts against it, and above zero it covers nothing.

    For the tone of the notice only (Bill, 2026-12-20, Q412): nothing is applied, no age group moves.
    """
    cover = max(-credit, Decimal('0'))
    for days, amount in sorted(owed, reverse=True):
        if amount > cover:
            return days
        cover -= amount
    return 0


def _documents(ledgers) -> dict:
    """{(model_name, id): (ida, dt_created)} for the documents these ledger rows echo: a row carries
    neither its document's number nor its date."""
    wanted: dict[str, set] = {}
    for ledger in ledgers:
        if ledger['model_name'] in DOCUMENTS and ledger['parent_id']:
            wanted.setdefault(ledger['model_name'], set()).add(ledger['parent_id'])
    return {(name, pk): (ida, dt_created) for name, ids in wanted.items()
            for pk, ida, dt_created in dj_apps.get_model('transactions', name).objects
            .filter(pk__in=ids).values_list('pk', 'ida', 'dt_created')}


def get_company_receivables_config() -> dict:
    """company profile config.receivables — finance charge rate, grace periods,
    dunning headings. Raises when the section is missing: a report must not
    quietly print a 0% finance charge and blank headings."""
    return receivables_config()


def aged_receivables_report(
    as_of_date: Optional[date] = None,
    customer_ids: Optional[list] = None,
    min_balance: Decimal = Decimal('0'),
) -> dict:
    """Generate aged receivables data for all customers (or a subset).

    Returns the complete data structure needed by both the internal report
    and customer-facing statements.

    Args:
        as_of_date: Date to age against (defaults to today)
        customer_ids: Limit to specific customers (None = all with balance)
        min_balance: Leave out smaller balances, when a caller asks. By default none: a customer whose
            open items cancel still has them to settle

    Returns:
        {
            'as_of_date': '2026-08-06',
            'company': {...},
            'receivables_config': {...},
            'customers': [
                {
                    'id': 42,                   # None: payments and invoices that name no customer, last
                    'ida': '42',
                    'attention_rep': 'Rep Name',
                    'name': 'Contact Name',
                    'company': 'Company Name',
                    'attention': 'Accounts Payable',
                    'address': {...},
                    'phone': '...',
                    'fax': '...',
                    'not_due': 0,               # future + current
                    'aged': 6148.60,            # every open invoice, before payments not applied
                    'balance_due': 6148.60,     # aged + aging.credits
                    'open_orders': 0.00,
                    'summary': 6148.60,
                    'aging': {
                        'future': 0, 'current': 0,
                        'period_1': 0, 'period_2': 0, 'period_3': 6148.60,
                        'credits': 0,                   # payments not applied: received less paid out, negative
                    },
                    'lines': [
                        {
                            'type': 'Invoice',           # or CREDIT_MEMO, PAYMENT_RECEIVED, PAID_TO_CUSTOMER
                            'number': '0220-3338',      # the document's own ida
                            'date': 1295568000000,      # when it was made
                            'due': '2011-02-20',
                            'original': 6148.60,
                            'balance': 6148.60,
                            'future': 0, 'current': 0,
                            'period_1': 0, 'period_2': 0, 'period_3': 6148.60,
                            'days': 5676,
                            'finance': 67.63,            # its part of the month's finance charge, if one is made
                        },
                        ...
                    ],
                },
                ...
            ],
            'grand_totals': {
                'balance_due': ..., 'future': ..., 'current': ...,
                'period_1': ..., 'period_2': ..., 'period_3': ...,
            },
        }
    """
    Ledger = dj_apps.get_model('accounts', 'Ledger')
    OrgBase = dj_apps.get_model('orgs', 'OrgBase')
    Order = dj_apps.get_model('transactions', 'Order')
    Setting = dj_apps.get_model('core', 'Setting')

    if as_of_date is None:
        as_of_date = company_today()

    receivables_config = get_company_receivables_config()

    # Get company info for header
    company_info = {}
    try:
        cp = Setting.objects.filter(
            purpose='wc:company_profile', parent_model='setting',
        ).first()
        if cp:
            company_info = (cp.config or {}).get('company', {})
    except Exception:
        pass

    # ── Every open receivable, by customer: what we owe a vendor is a payable (aged_payables). One that
    #    names no customer is grouped under None, so the total is the whole receivables ledger. ──
    ledger_qs = Ledger.objects.filter(
        source='AR',
        value_available__isnull=False,
    ).exclude(value_available=0).exclude(model_name='cash')       # payments: unapplied_payments

    if customer_ids is not None:               # an empty list is a limit too: no customer
        ledger_qs = ledger_qs.filter(org_id__in=customer_ids)

    # Group ledgers by org
    org_ledgers: dict[int, list] = {}
    for ledger in [*ledger_qs.values('id', 'org_id', 'model_name', 'parent_id',
                                     'value_original', 'value_available', 'dt_due'),
                   *unapplied_payments(customer_ids)]:
        org_id = ledger['org_id']
        if org_id not in org_ledgers:
            org_ledgers[org_id] = []
        org_ledgers[org_id].append(ledger)

    # ── Build customer sections ──
    customers = []
    grand = {'balance_due': Decimal('0'), **{part: Decimal('0') for part in PARTS}}

    # Get org details
    org_ids = list(org_ledgers.keys())
    if not org_ids:
        return {
            'as_of_date': as_of_date.isoformat(),
            'company': company_info,
            'receivables_config': receivables_config,
            'customers': [],
            'grand_totals': {k: float(v) for k, v in grand.items()},
        }

    orgs = {
        o.id: o for o in OrgBase.objects.filter(id__in=org_ids)
    }

    documents = _documents(ledger for rows in org_ledgers.values() for ledger in rows)

    # Get open order totals per customer
    open_orders_qs = Order.objects.filter(
        open_documents('order'),
        customer_id__in=org_ids,
    ).values('customer_id').annotate(
        _total=Cast(KeyTextTransform('total', 'totals'), output_field=models.DecimalField(max_digits=18, decimal_places=6)),
    ).annotate(total=models.Sum('_total'))
    open_orders_map = {
        row['customer_id']: Decimal(str(row['total'] or 0))
        for row in open_orders_qs
    }

    charged = charged_for(as_of_date, [pk for pk in org_ids if pk])

    for org_id in sorted(org_ids, key=lambda pk: pk or 0):
        org = orgs[org_id] if org_id is not None else None

        ledgers = org_ledgers[org_id]

        # What this month's finance charge would be; nothing once it is made (it is an invoice then)
        finance = {} if org_id is None or org_id in charged else charges_by_row(ledgers, as_of_date, receivables_config)

        # Build detail lines and customer totals
        lines = []
        owed = []
        credit = Decimal('0')
        cust_aging = {part: Decimal('0') for part in PARTS}
        cust_balance = Decimal('0')

        for led in ledgers:
            val_available = Decimal(str(led['value_available'] or 0))
            val_original = Decimal(str(led['value_original'] or 0))
            due_date = _to_date(led['dt_due'])

            # Determine type
            model_name = led.get('model_name', '')
            if model_name == 'cash':
                line_type = PAYMENT_RECEIVED if val_available < 0 else PAID_TO_CUSTOMER
            elif model_name == 'invoice':
                line_type = CREDIT_MEMO if val_original < 0 else 'Invoice'      # an invoice with a negative total
            else:
                line_type = model_name[:3].capitalize() if model_name else '?'

            # Age the line
            late = days_late(due_date, as_of_date)
            days = max(late or 0, 0)
            bucket = 'credits' if model_name == 'cash' else age_group(late)

            # Build per-bucket amounts for this line
            line_buckets = {part: Decimal('0') for part in PARTS}
            line_buckets[bucket] = val_available

            cust_aging[bucket] += val_available
            cust_balance += val_available
            if model_name == 'cash' or val_available < 0:
                credit += val_available
            else:
                owed.append((days, val_available))

            number, dt_created = documents.get((model_name, led['parent_id']), (NO_DOCUMENT, 0))
            lines.append({
                'type': line_type,
                'number': number,
                'date': dt_created,
                'due': due_date.isoformat() if due_date else '',
                'original': float(val_original),
                'balance': float(val_available),
                **{part: float(amount) for part, amount in line_buckets.items()},
                'days': days,
                'finance': float(finance.get(led.get('id'), 0)),
            })

        # Skip customers below minimum balance, but never one with a payment to apply,
        # though received and paid out cancel
        if abs(cust_balance) < min_balance and all(led['model_name'] != 'cash' for led in ledgers):
            continue

        # Sort lines by date
        lines.sort(key=lambda x: x['date'])

        # Open orders for this customer
        cust_open_orders = open_orders_map.get(org_id, Decimal('0'))

        # Contact info
        contact_name = ''
        attention = ''
        phone = ''
        fax = ''
        address = {}
        try:
            Contact = dj_apps.get_model('core', 'Contact')
            contact = Contact.objects.filter(customer_id=org_id).first() if org else None
            if contact:
                contact_name = getattr(contact, 'display_name', '') or ''
                attention = getattr(contact, 'attention', '') or 'Accounts Payable'
                phone_obj = getattr(contact, 'phone', None)
                if phone_obj:
                    phone = str(phone_obj)
                # Try refs for additional contact info
                refs = getattr(contact, 'refs', None) or {}
                if isinstance(refs, dict):
                    fax = refs.get('fax', '')
        except Exception:
            pass

        customer_data = {
            'id': org_id,
            'ida': org.ida if org else '',
            'name': contact_name,
            'company': (getattr(org, 'display_name', '') or org.company) if org else NO_CUSTOMER,
            'attention_rep': (org.attention_rep or None) if org else None,
            'attention': attention,
            'address': address,
            'phone': phone,
            'fax': fax,
            'not_due': float(cust_aging['future'] + cust_aging['current']),
            'aged': float(cust_balance - cust_aging['credits']),
            'balance_due': float(cust_balance),
            'open_orders': float(cust_open_orders),
            'summary': float(cust_balance + cust_open_orders),
            'aging': {k: float(v) for k, v in cust_aging.items()},
            'days_past_due': oldest_uncovered_days(owed, credit),
            'lines': lines,
        }
        customers.append(customer_data)

        # Accumulate grand totals
        grand['balance_due'] += cust_balance
        for k in PARTS:
            grand[k] += cust_aging[k]

    # Sort customers by company name, what names no customer last
    customers.sort(key=lambda c: (c['id'] is None, c['company'].lower()))

    return {
        'as_of_date': as_of_date.isoformat(),
        'company': company_info,
        'receivables_config': receivables_config,
        'customers': customers,
        'grand_totals': {k: float(v) for k, v in grand.items()},
    }


def customer_statement(customer_id: int, as_of_date: Optional[date] = None) -> dict:
    """Generate statement data for a single customer.

    The same structure as aged_receivables_report for one customer, with response_area options
    and `statement`: that customer's figures and lines, which the printed Statement names
    (zeros and no lines when nothing is open).
    """
    report = aged_receivables_report(
        as_of_date=as_of_date,
        customer_ids=[customer_id],
    )

    mine = report['customers'][0] if report['customers'] else {'lines': [], 'days_past_due': 0}
    report['statement'] = {'as_of_date': report['as_of_date'], **report['grand_totals'],
                           'days_past_due': mine['days_past_due'], 'lines': mine['lines']}

    # Add response area options (from company settings or defaults)
    report['response_area'] = [
        'The check is in the mail.',
        "I don't have copies of invoices. (please send needed invoices)",
        'Cash is due to be mailed on ____________.',
        'Other:',
    ]

    return report
