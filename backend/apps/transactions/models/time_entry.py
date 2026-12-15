"""TimeEntry: hours one person worked, or plans to work, on one day (Bill, 2026-12-14)."""
from decimal import Decimal

from django.db import models

from common.models import BaseModel

#: purpose: hours worked. Hours forecast stay on the time sheet and never become entries.
ACTUAL = 'actual'
PURPOSES = (ACTUAL,)
#: status: open until an invoice line bills it, then locked.
OPEN, BILLED = 'open', 'billed'


class TimeEntry(BaseModel):
    """Hours one person worked on one day on one piece of work.

    An entry is what an order and an invoice draw on. It is written when a time sheet is
    approved (``time_sheet`` names the sheet; see time_sheet.py), or made directly, as a clock
    on an action does. It is its own record so that it is audited and billed once:
    ``invoice_line`` names the invoice line that billed it, and from then on it is locked
    (``status`` billed).

    ``dt_begin`` is the day: 00:01 of it in the company's time for an entry written from a
    sheet, or the moment work began where that is known. UTC epoch ms.

    ``rate`` is copied onto the entry when it is made, so a later change of rate does not
    reprice hours already worked. ``amount`` is hours x rate, written by the server.
    """

    contact = models.ForeignKey(
        'core.Contact', on_delete=models.PROTECT, related_name='time_entries',
        help_text="Who worked, or will work, the hours")
    dt_begin = models.BigIntegerField(
        db_index=True,
        help_text="The day of the work: 00:01 of it in the company's time, or when work began. "
                  "UTC epoch ms")
    time_sheet = models.ForeignKey(
        'transactions.TimeSheet', on_delete=models.PROTECT, null=True, blank=True,
        related_name='entries', help_text="The approved time sheet that wrote this entry")
    hours = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal('0'),
                                help_text="Hours on that day")
    rate = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'),
                               help_text="Billing rate per hour, copied when the entry is made")
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0'),
                                 help_text="hours x rate when billable, written by the server")
    is_billable = models.BooleanField(default=True, help_text="Whether the hours are billed to a customer")
    order_line = models.ForeignKey(
        'transactions.OrderLine', on_delete=models.PROTECT, null=True, blank=True,
        related_name='time_entries', help_text="The contract task line the hours draw on")
    project_id = models.BigIntegerField(null=True, blank=True, db_index=True,
                                        help_text="Project id (value): the order's project, or the "
                                                  "project itself for time with no order")
    action_id = models.BigIntegerField(null=True, blank=True, db_index=True,
                                       help_text="Action id (value), when the hours belong to one")
    item = models.ForeignKey(
        'products.Item', on_delete=models.PROTECT, null=True, blank=True, related_name='time_entries',
        help_text="The time item: what kind of time this is (PTO, training, a billing rate)")
    invoice_line = models.ForeignKey(
        'transactions.InvoiceLine', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='time_entries', help_text="The invoice line that billed these hours")
    notes = models.TextField(blank=True, default='', help_text="What was done")

    class Meta:
        indexes = [models.Index(fields=['contact', 'dt_begin'], name='idx_time_person_day')]

    def __str__(self):
        return f"{self.dt_begin} {self.hours}h"
