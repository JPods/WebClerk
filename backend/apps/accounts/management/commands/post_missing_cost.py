"""Put the cost of goods an invoice posted without into that invoice's own entry, once (Bill, 2027-01-01, Q934: "yes",
own entry, dated as the entry is).

Seven wc_demo invoices, saved before sales wrote stock movements, posted revenue and no cost. Each named invoice takes
two more rows in its entry SJ-<ida>, on the entry's date: debit cost of goods sold, credit opening balance equity; the
reverse for a credit. Not inventory: the stock the books opened with never counted these goods, so inventory already
equals its layers. restate_gl_by_layer left the 26 invoices like them the same way.

    manage.py post_missing_cost --invoices 1020-inv,1023-inv                            # reads only
    manage.py post_missing_cost --invoices 1020-inv,1023-inv --apply --backup <file>

The amount is missing_cost's, the one Journalize warns of. Whether the ledger holds a cost is posted_cost's answer, so
an invoice that has one is refused and a second run adds nothing. All the invoices named are repaired, or none is.
"""
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core.services import named_backup

#: Names these rows alone, so they can be reversed without the rest of the entry (reverse_gl_entries, event_id).
EVENT = 'missing-cost-repair'
NOTE = ('Repair (Q934): cost of goods this invoice posted without. To opening equity, not inventory: it sold before '
        'stock movements were kept, and the opening stock did not count these goods.')


class Command(BaseCommand):
    help = "Add the cost of goods named invoices posted without to their own GL entries."

    def add_arguments(self, parser):
        parser.add_argument('--invoices', default='', metavar='IDA,IDA',
                            help='The invoices to repair, by ida, with commas between. Required.')
        named_backup.add_arguments(parser)

    def handle(self, *args, **options):
        apply = named_backup.asked_to_apply(self, options)
        idas = list(dict.fromkeys(ida.strip() for ida in options['invoices'].split(',') if ida.strip()))
        if not idas:
            raise CommandError('Nothing was changed. Name the invoices to repair: --invoices 1020-inv,1023-inv')
        with transaction.atomic():
            found = self._read(idas, lock=apply)
            if apply:
                for one in found:
                    self._post(**one)
        self._say(found, apply)

    def _read(self, idas, lock) -> list:
        """What each invoice needs. One that cannot be repaired stops them all, and every reason is given."""
        from apps.accounts.services.period_close import hold_periods
        from apps.transactions.models import Invoice
        invoices = Invoice.objects.order_by('pk')
        if lock:
            hold_periods()                              # no period closes between this reading and the posting
            invoices = invoices.select_for_update(of=('self',))
        found, refused = [], []
        for ida in idas:
            named = list(invoices.filter(ida=ida))
            one = self._needs(named[0]) if len(named) == 1 else f'{len(named)} invoices have this number'
            if isinstance(one, str):
                refused.append(f'{ida}: {one}.')
            else:
                found.append(one)
        if refused:
            raise CommandError('Nothing was changed. ' + ' '.join(refused))
        return found

    @staticmethod
    def _needs(invoice):
        """{invoice, amount, lines, cost_account, equity, date}, or why it is refused."""
        from apps.accounts.services.journalize import _get_item_gls, _role
        from apps.accounts.services.missing_cost import missing_cost
        from apps.accounts.services.period_close import closed_through
        from apps.accounts.services.posted_cost import posted_cost
        from apps.transactions.models.base_line_model import line_item_id
        held = posted_cost(invoice)
        if held is None:
            return 'it is not journalized, so it has no entry to add to'
        if held['cost'] is not None:
            return f"the ledger already holds its cost, {held['cost']:,.2f}"
        lines = list(invoice.lines.select_related('item_fk').order_by('line_number', 'pk'))
        missing = missing_cost(invoice, lines)
        if not missing or not missing['cost']:
            return 'no line has a cost that is missing'
        accounts = {_get_item_gls(item).get('cogs') or _role('cost_of_goods_sold', used_by='post_missing_cost')
                    for item in map(line_item_id, lines) if item}
        if len(accounts) != 1:
            return f'its items post cost to more than one account ({", ".join(sorted(accounts))})'
        dates = {row.dt_document for row in _standing(invoice)}
        if len(dates) != 1:
            return f'its entry carries {len(dates)} dates'
        date = dates.pop()
        if date <= closed_through():
            return f'its entry is dated {_day(date)}, in a closed period'
        return {'invoice': invoice, 'amount': missing['cost'], 'lines': missing['lines'], 'cost_account': accounts.pop(),
                'equity': _role('opening_balance_equity', used_by='post_missing_cost'), 'date': date}

    @staticmethod
    def _post(invoice, amount, lines, cost_account, equity, date):
        from apps.accounts.services.gl_posting import Unbalanced, post
        from apps.accounts.services.journalize import journal_ida
        from apps.accounts.services.posted_cost import posted_cost
        from apps.core.services.comment_stamp import append_comment
        debit, credit = _sides(amount, cost_account, equity)
        try:
            post([dict(ida=journal_ida('SJ', invoice.ida), account=account, source='automation', type='sales',
                       source_id=invoice.pk, source_model='invoice', event_id=EVENT, note=NOTE, dt_document=date,
                       **{side: float(abs(amount))}) for account, side in ((debit, 'debit'), (credit, 'credit'))])
            post([], mends=_standing(invoice))          # the whole entry, with what it held before
        except Unbalanced as e:
            raise CommandError(f'Nothing was changed. {invoice.ida}: {e}')
        held = posted_cost(invoice)['cost']
        if held is None or Decimal(str(held)) != amount:
            raise CommandError(f'Nothing was changed. {invoice.ida}: its posted cost would read {held}, not {amount}.')
        # Without the amount: a reader who may not see cost may read this.
        append_comment(invoice, 'process', f'Cost of goods added to GL entry {journal_ida("SJ", invoice.ida)}, which was '
                       f'posted without it ({", ".join(lines)}). Repair, Q934.', source='post_missing_cost')
        type(invoice).objects.filter(pk=invoice.pk).update(comments=invoice.comments)

    def _say(self, found, apply):
        for one in found:
            debit, credit = _sides(one['amount'], one['cost_account'], one['equity'])
            self.stdout.write(f"{one['invoice'].ida}  {_day(one['date'])}  debit {debit}  credit {credit}  "
                              f"{abs(one['amount']):,.2f}  for {', '.join(one['lines'])}")
        net = sum((one['amount'] for one in found), Decimal('0'))
        self.stdout.write(f"{len(found)} invoice(s), {net:,.2f} net {'added' if apply else 'to add'} to cost of goods sold.")
        if not apply:
            named_backup.say_how(self)


def _sides(amount, cost_account, equity) -> tuple:
    """(debit, credit): a sale's cost is a debit to cost of goods, a credit's the reverse."""
    return (cost_account, equity) if amount > 0 else (equity, cost_account)


def _standing(invoice) -> list:
    """The rows of the invoice's own entry that nothing reversed."""
    from apps.accounts.models import GlJournal
    rows = GlJournal.objects.filter(source_id=invoice.pk)
    undone = rows.filter(source_model='invoice_reversal').exclude(reversal_of=None).values('reversal_of')
    return list(rows.filter(source_model='invoice').exclude(pk__in=undone))


def _day(ms) -> str:
    from apps.accounts.services.period_close import day_name
    from apps.transactions.services.time_sheet import company_day
    return day_name(company_day(ms))
