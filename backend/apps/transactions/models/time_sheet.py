"""TimeSheet: one person's week of lines on My Week (Bill, 2026-12-21, revision 6)."""
from django.db import models

from common.models import BaseModel

#: status: open. Approval is per entry (Q479); 'delete' is anyone's flag for an admin.
OPEN = 'open'
DAYS = 7


class TimeSheet(BaseModel):
    """One record per person per week.

    ``config.lines`` are the lines of My Week: each names the work (a time item, a project, an
    action), where its hours go (an order line, an invoice or a customer, or none yet), whether
    they are billed, and seven positions of hours planned, Monday to Sunday. Hours worked are not
    kept here: a typed cell is a TimeEntry carrying the line's ``key`` as its ``line_key``, and
    clock time is a TimeEntry of its own. Approval stamps the entries, not the sheet.

    ``dt_begin`` is the week's beginning: 00:01 on its Monday in the company's time (company
    profile ``regional.timezone``), stored as UTC epoch ms like every dt_.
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
