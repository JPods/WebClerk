"""TimeEntry: hours one person worked, or plans to work, on one day (Bill, 2026-12-14)."""
from decimal import Decimal

from django.db import models

from common.models import BaseModel

#: purpose: hours already worked, or hours forecast for a day to come.
ACTUAL, PLANNED = 'actual', 'planned'
PURPOSES = (ACTUAL, PLANNED)
#: status: open until an invoice line bills it, then locked.
OPEN, BILLED = 'open', 'billed'


class TimeEntry(BaseModel):
    """Hours for one person, one day, one piece of work.

    The week sheet a person fills in is made of these: a row is the work (an order's task
    line, or a project with no order: PTO, training), a column is a day, the cell is one
    TimeEntry. ``purpose`` says whether the hours were worked (actual) or are forecast
    (planned); a planned entry is the guess shown on its day until the person confirms it
    with an actual one.

    It is its own record, not a list inside an action's config, so that it can be audited
    and billed once: ``invoice_line`` names the invoice line that billed it, and from then on
    the entry is locked (``status`` billed).

    ``rate`` is copied onto the entry when it is made, so a later change of a person's rate
    does not reprice hours already worked. ``amount`` is hours x rate, written by the server.
    """

    contact = models.ForeignKey(
        'core.Contact', on_delete=models.PROTECT, related_name='time_entries',
        help_text="Who worked, or will work, the hours")
    work_date = models.DateField(
        db_index=True,
        help_text="The calendar day of the work, as the person who worked it names it. A day, "
                  "not a moment: it does not shift with the reader's time zone")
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
    invoice_line = models.ForeignKey(
        'transactions.InvoiceLine', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='time_entries', help_text="The invoice line that billed these hours")
    notes = models.TextField(blank=True, default='', help_text="What was done")

    class Meta:
        indexes = [models.Index(fields=['contact', 'work_date'], name='idx_time_person_day')]

    def __str__(self):
        return f"{self.work_date} {self.hours}h"
