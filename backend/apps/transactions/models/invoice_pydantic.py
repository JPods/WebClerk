"""
Pydantic schemas for Invoice JSON envelopes.

Inherits standard bases. Add model-specific fields only.
"""
from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field

from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef
from common.schemas.transaction_envelopes import TransactionSignoff


# -- .config ----------------------------------------------------------------

class InvoiceConfig(ConfigBase):
    """Invoice config. Signoff written by validate_status.py."""
    signoff: Optional[TransactionSignoff] = Field(
        None, description="Approval this document needs before its status can change. Written by WebClerk when an approval rule applies.")


# -- .metadata (inherits MetadataBase) --------------------------------------

class InvoiceMetadata(MetadataBase):
    pass


# -- .prefs (inherits RecordPrefsBase) --------------------------------------

class InvoicePrefs(RecordPrefsBase):
    pass


# -- .refs (inherits RefsBase) ----------------------------------------------

class CreditedInvoice(BaseModel):
    """The invoice a credit memo credits (refs.credits), written by invoice~credit_memo (credit_memo.py): a memo
    that has it took that invoice's reps and rates as they stood (credit_memo.credits_an_invoice). A memo made
    from an order or typed by hand has none."""
    model: str = Field('', description="Kind of record credited: invoice.")                           # 'invoice'
    id: Optional[int] = Field(None, description="Record number of the invoice credited.")
    ida: str = Field('', description="Number of the invoice credited, the one people read.")


class InvoiceRefs(RefsBase):
    credits: Optional[CreditedInvoice] = Field(None, description="On a credit memo, the invoice it credits.")
    tags: list[str] = Field(default_factory=list, description="Words your company puts on this invoice to group and find it.")
    keywords: list[str] = Field(default_factory=list,
        description="Words WebClerk searches to find this invoice. Written by WebClerk.")
    source: Optional[SourceRef] = Field(None, description="The record this invoice was made from.")


# -- Setting.config.defaults.fields (readme 106: each model's own defaults) ----

class InvoiceSettingDefaults(BaseModel):
    """What a new invoice is born with when nobody says (core/services/defaults.py)."""
    terms: str = ""
    price_level: str = ""
    dt_needed_days: int = 0
    priority: str = ""
    source_name: str = ""
    ship_via: str = ""

    class Config:
        extra = "forbid"
    status: str = ""
