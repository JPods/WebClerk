"""TimeEntry: hours one person worked for one destination, from one source (Bill, 2026-12-21)."""
from decimal import Decimal

from django.db import models
from django.db.models import Q

from common.models import BaseModel

#: purpose: hours worked. Hours forecast stay on the time sheet and never become entries.
ACTUAL = 'actual'
PURPOSES = (ACTUAL,)
#: status: open; applied when My Week (or an order's Add Time) puts the hours on an order, then locked
#: (Bill, 2026-12-23); billed when an invoice line bills them, locked.
OPEN, APPLIED, BILLED = 'open', 'applied', 'billed'
#: source: typed on My Week, or kept by the clock on an action.
TYPED, CLOCK = 'typed', 'clock'


class TimeEntry(BaseModel):
    """One person's hours, for one destination, from one source.

    Typed hours (``source`` typed) are a day and a number: ``dt_begin`` is 00:01 of the day in the
    company's time, never shown (Bill, Q477), and ``line_key`` names the line of the week sheet
    they were typed on. One entry per person, day and line.

    Clock hours (``source`` clock) are a period: ``dt_begin`` to ``dt_end``, empty while the clock
    runs, on the action in ``action_id``. The server works out ``hours`` from the period and
    ``percent_active``. A period may cross midnight; it counts on the day it starts (Q475).

    The destination is at most one of ``order_line``, ``invoice_id`` and ``customer_id``. With none,
    the hours wait to be put on an invoice.

    ``dt_approved`` (every record has it; 0 is not approved) is stamped by time_sheet~approve and cleared by any later change but notes, so
    a late entry waits alone (Q479). ``invoice_line`` names the invoice line that billed the entry,
    and from then on it is locked (``status`` billed).

    ``rate`` is copied onto the entry when it is made, so a later change of rate does not reprice
    hours already worked. ``amount`` is hours x rate, written by the server.
    """

    contact = models.ForeignKey(
        'core.Contact', on_delete=models.PROTECT, related_name='time_entries',
        help_text="Who worked the hours")
    source = models.CharField(max_length=10, default=TYPED, db_index=True,
                              help_text="typed on My Week, or clock: kept by the clock on an action")
    dt_begin = models.BigIntegerField(
        db_index=True,
        help_text="Typed: 00:01 of the day in the company's time. Clock: when work began. UTC epoch ms")
    dt_end = models.BigIntegerField(null=True, blank=True,
                                    help_text="Clock: when work stopped; empty while it runs. UTC epoch ms")
    percent_active = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Clock: the share of the period worked, 0 to 100")
    line_key = models.CharField(max_length=40, blank=True, default='',
                                help_text="Typed: the line of the week sheet the hours belong to")
    time_sheet = models.ForeignKey(
        'transactions.TimeSheet', on_delete=models.PROTECT, null=True, blank=True,
        related_name='entries', help_text="The week sheet the hours were typed on")
    hours = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal('0'),
                                help_text="Hours: as typed, or worked out from the clock")
    rate = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'),
                               help_text="Billing rate per hour, copied when the entry is made")
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0'),
                                 help_text="hours x rate when billable, written by the server")
    is_billable = models.BooleanField(default=True, help_text="Whether the hours are billed to a customer")
    is_dismissed = models.BooleanField(default=False,
                                       help_text="A piece of clock time that counts nowhere")
    order_line = models.ForeignKey(
        'transactions.OrderLine', on_delete=models.PROTECT, null=True, blank=True,
        related_name='time_entries', help_text="Destination: the order line the hours draw on")
    customer_id = models.BigIntegerField(null=True, blank=True, db_index=True,
                                         help_text="Destination: a customer (value), with no order or invoice named")
    invoice_id = models.BigIntegerField(null=True, blank=True, db_index=True,
                                        help_text="Destination: an invoice (value) the hours are meant for")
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
    dt_applied = models.BigIntegerField(default=0, db_default=0, db_index=True,
        help_text="Epoch ms when the hours were applied to their order (My Week Apply or the order's Add Time); "
                  "0 = not applied. Applied hours are changed on the order, not on My Week.")

    class Meta:
        indexes = [models.Index(fields=['contact', 'dt_begin'], name='idx_time_person_day')]
        constraints = [
            models.UniqueConstraint(fields=['contact', 'dt_begin', 'line_key'], condition=Q(source='typed'),
                                    nulls_distinct=False, name='uniq_time_typed_cell'),
            models.UniqueConstraint(fields=['contact', 'dt_begin', 'action_id'], condition=Q(source='clock'),
                                    nulls_distinct=False, name='uniq_time_clock_start'),
        ]

    def __str__(self):
        return f"{self.dt_begin} {self.hours}h"
