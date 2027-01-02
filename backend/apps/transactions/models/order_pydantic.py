"""
Pydantic schemas for Order JSON envelopes.

Inherits standard bases. Add model-specific fields only.
"""
from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field

from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef
from common.schemas.transaction_envelopes import TransactionSignoff


# -- .config ----------------------------------------------------------------

class OrderConfig(ConfigBase):
    """Order config. Signoff written by validate_status.py."""
    signoff: Optional[TransactionSignoff] = Field(
        None, description="Approval this document needs before its status can change. Written by WebClerk when an approval rule applies.")


# -- .metadata (inherits MetadataBase) --------------------------------------

class OrderMetadata(MetadataBase):
    pass


# -- .prefs (inherits RecordPrefsBase) --------------------------------------

class OrderPrefs(RecordPrefsBase):
    pass


# -- .refs (inherits RefsBase) ----------------------------------------------

class OrderRefs(RefsBase):
    tags: list[str] = Field(default_factory=list, description="Words your company puts on this order to group and find it.")
    keywords: list[str] = Field(default_factory=list,
        description="Words WebClerk searches to find this order. Written by WebClerk.")
    source: Optional[SourceRef] = Field(None, description="The record this order was made from.")


# -- Setting.config.defaults.fields (readme 106: each model's own defaults) ----

class OrderSettingDefaults(BaseModel):
    """What a new order is born with when nobody says (core/services/defaults.py)."""
    terms: str = ""
    price_level: str = ""
    dt_needed_days: int = 0
    priority: str = ""
    source_name: str = ""
    ship_via: str = ""

    class Config:
        extra = "forbid"
    status: str = ""
