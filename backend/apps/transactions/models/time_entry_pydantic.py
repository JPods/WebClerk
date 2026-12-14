"""
Pydantic schemas for TimeEntry JSON envelopes.

Inherits standard bases. Hours, rate and what the hours draw on are columns, not envelope leaves.
"""
from __future__ import annotations

from typing import Optional

from pydantic import Field

from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef


class TimeEntryConfig(ConfigBase):
    pass


class TimeEntryMetadata(MetadataBase):
    pass


class TimeEntryPrefs(RecordPrefsBase):
    pass


class TimeEntryRefs(RefsBase):
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    source: Optional[SourceRef] = None
