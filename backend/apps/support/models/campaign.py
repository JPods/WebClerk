"""Campaign — a marketing effort, or a lead source, that people and documents name (support).

Bill, 2026-11-28: "The list of active campaign records should comprise the source_name list."
A campaign's name is the value a contact, an org or a document stores in source_name; the active
campaigns are that field's list on every model that has it (apps/support/services/campaigns.py).
"Campaigns view everyone, edit sales, admin+."

Its figures: what it cost (cost), what was planned (plan), and what it brought in (tally), which
the server counts from the records whose source_name names it, within dt_start..dt_end. The
tally is never typed; it is rewritten on each save of the campaign and by tally_campaigns.

WebClerk 2's AdSource was the shape (12 records: name, period, actual counts and values filled;
plan and cost on paid advertising; publication and issue on a few; pace fields, adCode and the
first-order fields on none, so they are not carried).
"""
from django.db import models

from common.models import BaseModel


class Campaign(BaseModel):
    """status 'active' puts the campaign on the source_name lists; any other status takes it off
    (records that already name it keep their value)."""

    name = models.CharField(
        max_length=80, unique=True,
        help_text="The value records store in source_name. Fixed once a record names it.")
    dt_start = models.BigIntegerField(
        default=0, db_index=True, help_text="UTC epoch ms the tally counts from; 0 = from the first record")
    dt_end = models.BigIntegerField(
        default=0, db_index=True, help_text="UTC epoch ms the tally counts to; 0 = open")
    publication = models.CharField(max_length=255, blank=True, default='',
                                   help_text="Where it ran: a magazine, a site, a show")
    issue = models.CharField(max_length=255, blank=True, default='', help_text="Which issue or run")
    cost = models.DecimalField(max_digits=14, decimal_places=2, default=0,
                               help_text="What the campaign itself cost")
    plan = models.JSONField(default=dict, blank=True,
                            help_text="What it was planned to bring in (campaign_pydantic.CampaignPlan)")
    tally = models.JSONField(default=dict, blank=True,
                             help_text="What it brought in, counted by the server (CampaignTally)")

    class Meta:
        db_table = 'campaigns'
        ordering = ['name']

    def __str__(self):
        return self.name or f'Campaign {self.pk}'
