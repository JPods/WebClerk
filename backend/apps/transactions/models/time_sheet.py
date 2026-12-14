"""TimeSheet: one person's hours for one week, kept as arrays until approved (Bill, 2026-12-14)."""
from django.db import models

from common.models import BaseModel

#: status: open while the person fills it in; approved once its hours are written as entries.
OPEN, APPROVED = 'open', 'approved'
DAYS = 7


class TimeSheet(BaseModel):
    """One record per person per week.

    ``config.lines`` is the sheet: one line per piece of work (an order's task line, or a
    project with no order), each holding seven positions, Monday to Sunday, of hours worked
    (``hours``) and hours forecast (``planned``). Nothing in a line carries a date: the day is
    its position, counted from ``dt_begin``.

    ``dt_begin`` is the week's beginning: 00:01 on its Monday in the company's time (company
    profile ``regional.timezone``), stored as UTC epoch ms like every dt_.

    The arrays are worked freely until the sheet is approved (``time_sheet~approve``). Approval
    writes one TimeEntry per day and line that has hours; those entries are what an order and an
    invoice draw on. A sheet changed after approval is open again, and approving it again brings
    its entries into line, except hours an invoice has already billed.
    """

    contact = models.ForeignKey(
        'core.Contact', on_delete=models.PROTECT, related_name='time_sheets',
        help_text="Whose week this is")
    dt_begin = models.BigIntegerField(
        db_index=True,
        help_text="The week's beginning: 00:01 Monday in the company's time, UTC epoch ms")

    class Meta:
        constraints = [models.UniqueConstraint(fields=['contact', 'dt_begin'], name='uniq_time_sheet_person_week')]

    def __str__(self):
        return f"time sheet {self.contact_id} {self.dt_begin}"
