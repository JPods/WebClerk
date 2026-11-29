"""
Pydantic schemas for Campaign JSON fields and envelopes.

plan: what a person expects the campaign to bring in. tally: what it brought in, written only by
the server (apps/support/services/campaigns.tally). Money is the documents' own unit (totals.*).
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from common.schemas.envelopes import (
    ActionsBase, CommentsBase, ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef,
)


class CampaignPlan(BaseModel):
    """What the campaign is expected to bring in over its period."""
    leads: int = 0
    customers: int = 0
    orders: int = 0
    value_orders: float = 0.0
    invoices: int = 0
    value_invoices: float = 0.0
    cost: float = 0.0


class CampaignTally(BaseModel):
    """What it brought in: the records whose source_name is the campaign's name, dated within
    dt_start..dt_end (each model's own period field). Canceled and voided documents are not
    counted. value_* = totals.amount (the sale before tax and freight); cost_invoices and margin
    are the invoices' totals.cost and totals.margin. dt_tallied: when the server counted."""
    leads: int = 0
    customers: int = 0
    orders: int = 0
    value_orders: float = 0.0
    invoices: int = 0
    value_invoices: float = 0.0
    cost_invoices: float = 0.0
    margin: float = 0.0
    dt_tallied: int = 0


class CampaignConfig(ConfigBase):
    pass


class CampaignMetadata(MetadataBase):
    pass


class CampaignPrefs(RecordPrefsBase):
    pass


class CampaignComments(CommentsBase):
    pass


class CampaignActions(ActionsBase):
    pass


class CampaignRefs(RefsBase):
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    source: Optional[SourceRef] = None


class CampaignSettingDefaults(BaseModel):
    status: str = "active"
