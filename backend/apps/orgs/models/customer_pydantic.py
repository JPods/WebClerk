"""
Pydantic schemas for Customer JSON envelopes.

Inherits standard bases. Customer = the commercial relationship.
"""
from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field

from common.schemas.envelopes import ConfigBase, OrgDefaults, MetadataBase, RecordPrefsBase, RefsBase, SourceRef


# ── .config ────────────────────────────────────────────────────────

class CustomerConfig(ConfigBase):
    # The org's own defaults for its documents (readme 106): what it has no column for, and
    # its formatting (party_fill, utils/formatting).
    defaults: OrgDefaults = Field(default_factory=OrgDefaults,
        description="What this customer's new documents start with, such as ship via and priority, and how its dates and numbers look.")


# ── .metadata (inherits MetadataBase) ─────────────────────────────

class CustomerMetadata(MetadataBase):
    """Customer-specific metadata. Standard fields inherited."""
    pass  # no additional fields yet — standard base covers it


# ── .prefs ─────────────────────────────────────────────────────────

class CustomerPrefs(RecordPrefsBase):
    pass


# ── .refs ──────────────────────────────────────────────────────────

class CustomerRefs(RefsBase):
    tags: list[str] = Field(default_factory=list,
        description="Labels staff give the customer to group it.")
    keywords: list[str] = Field(default_factory=list,
        description="Words a search finds this customer by. Kept up to date by the system.")
    categories: list[str] = Field(default_factory=list,
        description="Groups the customer belongs to. WebClerk does not fill it in.")
    parents: list = Field(default_factory=list,
        description="Records that must be finished before this one. Used on actions, not on customers. WebClerk does not fill it in.")
    depends_on: dict = Field(default_factory=dict,
        description="Records this one waits for, as ids by kind of record. WebClerk does not fill it in.")
    related_ids: list[int] = Field(default_factory=list)
    source: Optional[SourceRef] = Field(None,
        description="The record this customer was made from. WebClerk does not fill it in.")


# ── Setting defaults ──────────────────────────────────────────────

class CustomerSettingDefaults(BaseModel):
    """What a new customer is born with when nobody says (core/services/defaults.py)."""
    terms: str = ""
    price_level: str = ""
    source_name: str = ""
    is_active: bool = True

    class Config:
        extra = "forbid"
    status: str = ""
