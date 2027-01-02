"""
Pydantic schemas for Purchase JSON envelopes.

Inherits standard bases. Add model-specific fields only.
"""
from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field

from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef
from common.schemas.transaction_envelopes import TransactionSignoff


# -- .capital_asset ---------------------------------------------------------

DEPRECIATION_METHOD_CHOICES = ('straight-line', 'declining-balance', 'units-of-production')

class CapitalAsset(BaseModel):
    """Schema for Purchase.capital_asset JSON field."""
    asset_name: str = Field('', description="Name of the asset bought. WebClerk stores it but does not use it.")
    useful_life_months: Optional[int] = Field(
        None, description="How many months the asset is expected to last. WebClerk stores it but does not use it.")
    salvage_value: Optional[float] = Field(
        None, description="What the asset should be worth at the end of its life. WebClerk stores it but does not use it.")
    depreciation_method: str = Field(
        'straight-line', description="How the asset's cost is spread over its life, such as straight-line. WebClerk stores it but does not use it.")
    placed_in_service: Optional[str] = Field(
        None, description="Date the asset was first used. WebClerk stores it but does not use it.")       # ISO date string YYYY-MM-DD
    location: str = Field('', description="Where the asset is kept. WebClerk stores it but does not use it.")
    serial_number: str = Field('', description="The asset's serial number. WebClerk stores it but does not use it.")
    category: str = Field(
        '', description="Kind of asset, such as vehicle or computer. WebClerk stores it but does not use it.")                             # user-defined asset category
    notes: str = Field('', description="Notes about the asset.")


# -- .config ----------------------------------------------------------------

class PurchaseConfig(ConfigBase):
    """Purchase config. Signoff written by validate_status.py."""
    signoff: Optional[TransactionSignoff] = Field(
        None, description="Approval this document needs before its status can change. Written by WebClerk when an approval rule applies.")


# -- .metadata (inherits MetadataBase) --------------------------------------

class PurchaseMetadata(MetadataBase):
    pass


# -- .prefs (inherits RecordPrefsBase) --------------------------------------

class PurchasePrefs(RecordPrefsBase):
    pass


# -- .refs (inherits RefsBase) ----------------------------------------------

class PurchaseRefs(RefsBase):
    tags: list[str] = Field(default_factory=list, description="Words your company puts on this purchase to group and find it.")
    keywords: list[str] = Field(default_factory=list,
        description="Words WebClerk searches to find this purchase. Written by WebClerk.")
    source: Optional[SourceRef] = Field(None, description="The record this purchase was made from.")


# -- Setting.config.defaults.fields (readme 106: each model's own defaults) ----

class PurchaseSettingDefaults(BaseModel):
    """What a new purchase is born with when nobody says (core/services/defaults.py)."""
    terms: str = ""
    price_level: str = ""
    dt_needed_days: int = 0
    priority: str = ""
    source_name: str = ""
    ship_via: str = ""

    class Config:
        extra = "forbid"
    status: str = ""
