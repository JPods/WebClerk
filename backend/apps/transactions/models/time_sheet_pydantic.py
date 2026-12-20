"""
Pydantic schemas for TimeSheet JSON envelopes. config.lines is the sheet itself.
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef


class SheetLine(BaseModel):
    """One piece of work and its week: seven positions, Monday to Sunday. A position not yet
    entered is null, which is not the same as 0 hours."""
    order_line: Optional[int] = None          # the contract task line the hours draw on
    project_id: Optional[int] = None          # a project with no order (PTO, training)
    action_id: Optional[int] = None           # the action, when the hours belong to one
    item_id: Optional[int] = None             # the time item: PTO, training, a billing rate
    is_billable: Optional[bool] = None        # the person's choice; null only until the server fills the item's guess
    hours: list[Optional[float]] = Field(default_factory=lambda: [None] * 7)      # worked
    planned: list[Optional[float]] = Field(default_factory=lambda: [None] * 7)    # forecast
    notes: list[str] = Field(default_factory=lambda: [''] * 7)

    class Config:
        extra = 'forbid'


class SheetApproval(BaseModel):
    by: Optional[dict] = None                 # {id, name}
    dt: Optional[int] = None                  # epoch ms
    entries: int = 0                          # entries the approval left standing

    class Config:
        extra = 'forbid'


class TimeSheetConfig(ConfigBase):
    lines: list[SheetLine] = Field(default_factory=list)
    approval: Optional[SheetApproval] = None


class TimeSheetMetadata(MetadataBase):
    pass


class TimeSheetPrefs(RecordPrefsBase):
    pass


class TimeSheetRefs(RefsBase):
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    source: Optional[SourceRef] = None
