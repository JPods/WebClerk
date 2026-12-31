"""
Pydantic schemas for Invoice Line JSON envelopes.

Inherits standard bases. Add model-specific fields only.
"""
from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field

from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef
from common.schemas.transaction_envelopes import LineContact


# -- .config ----------------------------------------------------------------

class InvoiceLineConfig(ConfigBase):
    pass


# -- .metadata (inherits MetadataBase) --------------------------------------

class InvoiceLineMetadata(MetadataBase):
    pass


# -- .prefs (inherits RecordPrefsBase) --------------------------------------

class InvoiceLinePrefs(RecordPrefsBase):
    pass


# -- .refs (inherits RefsBase) ----------------------------------------------

class CreditedLine(BaseModel):
    """The invoice line a credit memo's line credits (refs.credits), written by invoice~credit_memo
    (credit_memo.py) and read by line_door.credited_lines: what brings the goods back at the sale's cost
    (Bill, Q884) and what counts how much of the line has been credited. A line that credits none has no
    ``credits``; a copy of the line does not keep it (record_clone)."""
    invoice_id: Optional[int] = None          # the invoice credited
    invoice_line_id: Optional[int] = None     # its line


class InvoiceLineRefs(RefsBase):
    credits: Optional[CreditedLine] = None
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    contacts: list[LineContact] = Field(default_factory=list)   # readme 109 P6
    source: Optional[SourceRef] = None
