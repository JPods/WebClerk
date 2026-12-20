"""
Pydantic schemas for GL Journal JSON envelopes.

Inherits standard bases. Add model-specific fields only.
"""
from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field

from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef


# -- .config ----------------------------------------------------------------

class GlJournalConfig(ConfigBase):
    pass


# -- .metadata (inherits MetadataBase) --------------------------------------

class GlJournalMetadata(MetadataBase):
    sent: Optional[dict] = None      # {id, dt}: the send that took this entry to accounting (period_send)


# -- .prefs (inherits RecordPrefsBase) --------------------------------------

class GlJournalPrefs(RecordPrefsBase):
    pass


# -- .refs (inherits RefsBase) ----------------------------------------------

class GlJournalRefs(RefsBase):
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    source: Optional[SourceRef] = None
