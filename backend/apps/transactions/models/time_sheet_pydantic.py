"""
Pydantic schemas for TimeSheet JSON envelopes. config.lines are the lines of My Week.
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef


class SheetLine(BaseModel):
    """One line of My Week: the work, where its hours go, and the hours planned for each day,
    Monday to Sunday. Hours worked are TimeEntry records whose line_key is this line's key."""
    key: Optional[str] = None                 # the server fills a new line's key
    item_id: Optional[int] = None             # the time item: PTO, training, a billing rate
    project_id: Optional[int] = None          # a project, with or without an order
    action_id: Optional[int] = None           # the action, when the hours belong to one
    order_line: Optional[int] = None          # destination: the order line the hours draw on
    invoice_id: Optional[int] = None          # destination: an invoice
    customer_id: Optional[int] = None         # destination: a customer, with no order or invoice
    is_billable: Optional[bool] = None        # the person's choice; null only until the server fills the item's guess
    planned: list[Optional[float]] = Field(default_factory=lambda: [None] * 7)    # forecast
    is_kept: bool = False                     # ★: the line starts each new week

    class Config:
        extra = 'forbid'


class TimeSheetConfig(ConfigBase):
    lines: list[SheetLine] = Field(default_factory=list)


class TimeSheetMetadata(MetadataBase):
    pass


class TimeSheetPrefs(RecordPrefsBase):
    pass


class TimeSheetRefs(RefsBase):
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    source: Optional[SourceRef] = None
