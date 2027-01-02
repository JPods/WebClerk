"""
Pydantic schemas for Purchase Line JSON envelopes.

Inherits standard bases. Add model-specific fields only.
"""
from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field

from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef


# -- .config ----------------------------------------------------------------

class PurchaseLineConfig(ConfigBase):
    pass


# -- .metadata (inherits MetadataBase) --------------------------------------

class PurchaseLineMetadata(MetadataBase):
    pass


# -- .prefs (inherits RecordPrefsBase) --------------------------------------

class PurchaseLinePrefs(RecordPrefsBase):
    pass


# -- .refs (inherits RefsBase) ----------------------------------------------

class PurchaseLineRefs(RefsBase):
    tags: list[str] = Field(default_factory=list, description="Words your company puts on this line to group and find it.")
    keywords: list[str] = Field(default_factory=list,
        description="Words WebClerk searches to find this line. Written by WebClerk.")
    source: Optional[SourceRef] = Field(None, description="The record this line was made from.")
