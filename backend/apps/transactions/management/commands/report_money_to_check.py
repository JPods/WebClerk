"""List the records whose stored money may be wrong from faults fixed on 2026-12-28. Reads only, changes nothing:
a person decides each one. Run it after migrate (rates are percents from transactions 0084 on).

    python manage.py report_money_to_check

- a tax rate above 20%: until then a rate of 1 or less was read as a fraction, so 1 typed for 1% charged 100% (L2p-006)
- commission an order posted itself; its invoice posts it too (L2p-002)
- an invoice whose commission in the GL is not what the invoice says: posted twice, or left behind by an unjournalize
  (L2p-001, L2p-003)
- a cash application's reversal that was itself reversed: the money is back on the document, and the guards on delete
  and refund do not count it (L2b-001)

Two faults leave nothing to list: a discount on a line's cost that was dropped at save (L2a-021), and a percent
discount that a deleted discount line took with it (L2p-009), were never stored.
"""
from decimal import Decimal

from django.apps import apps
from django.core.management.base import BaseCommand

from apps.transactions.services.cash.cash_pending import CASH_PURPOSE
from apps.transactions.services.pricing.commission_compute import standing_commission

HIGH = 20           # percent; no sales tax is this high


def _high(envelope, *keys):
    values = [(envelope or {}).get(key) for key in keys]
    return max((v for v in values if isinstance(v, (int, float)) and v > HIGH), default=None)


def high_rates():
    TaxJurisdiction = apps.get_model('accounts', 'TaxJurisdiction')
    for row in TaxJurisdiction.objects.order_by('pk'):
        rate = _high(vars(row), 'tax_rate_sales', 'tax_rate_cost', 'tax_rate_on_shipping')
        if rate:
            yield f'tax jurisdiction {row.tax_jurisdiction or row.pk}: {rate:g}%'
    for model in apps.get_app_config('transactions').get_models():
        names = {f.name for f in model._meta.concrete_fields}
        name = model._meta.model_name
        if 'finance' in names:
            for row in model.objects.order_by('pk').only('pk', 'ida', 'finance', 'totals').iterator():
                rate = _high(row.finance, 'sales_tax_rate', 'tax_on_shipping_rate')
                if rate:
                    yield f'{name} {row.ida or row.pk}: {rate:g}%, tax {(row.totals or {}).get("tax") or 0:.2f}'
        elif 'tax' in names and 'totals' in names:
            for row in model.objects.filter(tax__rate_source='line').order_by('pk').iterator():
                rate = _high(row.tax, 'sales_rate')
                if rate:
                    yield f'{name} {row.pk}: {rate:g}% typed on the line, tax {(row.totals or {}).get("tax") or 0:.2f}'


def order_commission():
    GlJournal = apps.get_model('accounts', 'GlJournal')
    Order = apps.get_model('transactions', 'Order')
    for pk in GlJournal.objects.filter(source_model='order_commission').order_by('source_id').values_list(
            'source_id', flat=True).distinct():
        posted = sum(Decimal(str(row.debit or 0)) for row in standing_commission('order', pk))
        if posted:
            order = Order.objects.filter(pk=pk).first()
            yield f'order {order.ida if order else pk}: {posted:.2f}'


def invoice_commission():
    GlJournal = apps.get_model('accounts', 'GlJournal')
    Invoice = apps.get_model('transactions', 'Invoice')
    posted_by = set(GlJournal.objects.filter(source_model='invoice_commission').values_list('source_id', flat=True))
    marked = set(Invoice.objects.filter(commission__accrued=True).values_list('pk', flat=True))
    for pk in sorted(posted_by | marked):
        posted = sum(Decimal(str(row.debit or 0)) for row in standing_commission('invoice', pk))
        invoice = Invoice.objects.filter(pk=pk).first()
        said = Decimal(0)
        if invoice and invoice.dt_journaled:
            said = max(Decimal(str((invoice.commission or {}).get('total') or 0)), Decimal(0))
        if abs(posted - said) > Decimal('0.01'):
            state = 'no such invoice' if not invoice else 'journalized' if invoice.dt_journaled else 'not journalized'
            yield f'invoice {invoice.ida if invoice else pk} ({state}): {posted:.2f} in the GL, {said:.2f} expected'


def reversed_reversals():
    Pending = apps.get_model('core', 'Pending')
    rows = {p.pk: p.changes or {} for p in Pending.objects.filter(purpose=CASH_PURPOSE, changes__has_key='reverses')}
    for pk, changes in sorted(rows.items()):
        first = rows.get(changes['reverses'])
        if first is not None:
            yield (f'pending {pk} reverses pending {changes["reverses"]}, which reversed {first["reverses"]}: '
                   f'{changes.get("amount")} from cash {changes.get("cash_id")}')


CHECKS = (('Tax rates above 20%', high_rates), ('Commission posted by an order', order_commission),
          ('Invoice commission that does not match the GL', invoice_commission),
          ('Reversals of a cash reversal', reversed_reversals))


class Command(BaseCommand):
    help = 'List records whose stored money may be wrong from faults fixed 2026-12-28; reads only'

    def handle(self, *args, **options):
        for title, check in CHECKS:
            found = list(check())
            self.stdout.write(f'{title}: {len(found)}')
            for line in found:
                self.stdout.write(f'  {line}')
