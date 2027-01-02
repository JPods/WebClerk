"""
Pydantic schemas for Cash, CashMethod, and Term JSON envelopes.

Mirrors cash.py — all three models in one file.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional
from pydantic import BaseModel, Field

from common.schemas.envelopes import (
    AuditEntry, ConfigBase, GlStage, ImportProvenance, MetadataBase,
    ReconciliationData, RecordPrefsBase, RefsBase, SourceRef,
)


# ═══════════════════════════════════════════════════════════════════════
# Cash
# ═══════════════════════════════════════════════════════════════════════

# ── Cash .config (record-level) ──────────────────────────────────

class CashConfig(ConfigBase):
    """Structural config on a Cash record."""

    class Config:
        extra = "forbid"


# ── Cash .metadata ───────────────────────────────────────────────

class CashFx(BaseModel):
    """Exchange gain or loss realised when this cash settled a foreign-currency invoice."""
    captured_rate: float = Field(
        0, description="Exchange rate held from when the document was made. WebClerk now keeps it for each invoice instead.")
    current_rate: float = Field(
        0, description="Exchange rate on the day the cash was posted. WebClerk now keeps it for each invoice instead.")
    currency: str = Field(
        '', description="Three-letter code of the other currency. WebClerk now keeps it for each invoice instead.")
    direction: str = Field(
        '', description="Whether the change in exchange rate was a gain or a loss for the company.")                       # gain | loss
    amount: float = Field(
        0, description="Money gained or lost because the exchange rate changed. Above 0 is a gain, below 0 is a loss.")
    invoice_id: Optional[int] = Field(
        None, description="Record number of the invoice. WebClerk now keeps a list of invoices instead.")


class CashMetadata(MetadataBase):
    """System-written data on a Cash record."""
    fx: Optional[CashFx] = Field(
        None, description="What was gained or lost on exchange rates when this cash was posted. Written by WebClerk.")
    gl_accounts: Optional[GlStage] = Field(
        None, description="The ledger accounts this cash posts to, and the amounts. Written by WebClerk.")
    reconciliation: Optional[ReconciliationData] = Field(
        None, description="Notes on matching this cash to the bank statement.")
    gateway_metadata: dict = Field(default_factory=dict,
        description="Meant for extra details from the card processor. WebClerk does not fill it in.")
    processing_fees: list[dict] = Field(default_factory=list,
        description="The card surcharge on this cash: its kind, rate (a percent), amount and the amount it was worked from.")
    audit_trail: list[AuditEntry] = Field(default_factory=list,
        description="What was done to this cash, by whom and when. Written by WebClerk.")
    import_data: Optional[ImportProvenance] = Field(
        None, description="Where this record came from, when it was brought in from another system.")


# ── Cash .prefs ──────────────────────────────────────────────────

class CashPrefs(RecordPrefsBase):
    """User-initiated data on a Cash record.

    Rare on cash — most prefs are installation-level (Setting.prefs.defaults).
    Record-level prefs are for user-defined fields and personal tags only.
    """
    pass


# ── Cash .refs ───────────────────────────────────────────────────

class CashRefsLinks(BaseModel):
    """Denormalized relationship cache. FKs are authoritative — these are for fast queries."""
    customer_id: Optional[int] = Field(
        None, description="Meant for the customer. Not filled in: see the cash record's own customer.")
    vendor_id: Optional[int] = Field(
        None, description="Meant for the vendor. Not filled in: see the cash record's own vendor.")
    contact_id: Optional[int] = Field(
        None, description="Meant for the contact. Not filled in: see the cash record's own contact.")
    invoice_ids: list[int] = Field(default_factory=list,
        description="Meant for the invoices this cash paid. Not filled in here: what it paid is in the applications.")
    receipt_ids: list[int] = Field(default_factory=list,
        description="Meant for the receipts this cash paid. Not filled in here: what it paid is in the applications.")
    order_ids: list[int] = Field(default_factory=list,
        description="Meant for the orders this cash is for. WebClerk does not fill it in.")
    contact: list = Field(default_factory=list, description="Contacts linked to this cash.")
    item: list = Field(default_factory=list, description="Items linked to this cash.")

    class Config:
        extra = "forbid"


class CashRefs(RefsBase):
    """Relationship pointers on a Cash record."""
    links: CashRefsLinks = Field(default_factory=CashRefsLinks,
        description="Other records linked to this cash, grouped by kind.")  # type: ignore[assignment]
    source: Optional[SourceRef] = Field(None, description="The record this cash was made from.")


# ── Dual Pricing (Setting-level config) ───────────────────────────

class DualPricingConfig(BaseModel):
    """Setting(purpose='wc:dual_pricing').config structure.

    Dual pricing / cash discount program. The merchant stores one price
    (the cash price). Card customers see a higher total. Legal in all
    50 US states when framed as a cash discount, not a surcharge.
    """
    enabled: bool = False
    card_rate: float = Field(
        3.5, ge=0, le=4.0,
        description="Card surcharge rate as percentage (e.g. 3.5 = 3.5%)",
    )
    disclosure_text: str = Field(
        "Save {rate}% by paying with ACH, check, or cash.",
        description="Shown at checkout. {rate} is replaced with card_rate.",
    )
    gl_account: str = Field(
        '',
        description="GL account for surcharge revenue; blank posts to the company other_income account",
    )
    exempt_methods: list[str] = Field(
        default_factory=lambda: ['cash', 'check', 'ach', 'wire', 'debit'],
        description="Cash methods that receive the cash (base) price",
    )
    apply_before_tax: bool = Field(
        True,
        description="If True, surcharge is computed on subtotal before tax. "
                    "If False, computed on grand total.",
    )

    class Config:
        extra = "forbid"


class DualPricingProjection(BaseModel):
    """Computed dual pricing for a specific transaction.

    Returned by the dual_pricing service. Not stored — computed on demand.
    """
    enabled: bool = False
    cash_total: float = 0.0
    card_total: float = 0.0
    card_rate: float = 0.0
    adjustment_amount: float = 0.0
    disclosure_text: str = ''

    class Config:
        extra = "forbid"


class CashSettingDefaults(BaseModel):
    """What a new cash is born with when nobody says (config.defaults.fields; core/services/defaults.py)."""
    type: str = ''          # Cash.implied_type says it, or the save asks
    method: str = ''
    category: str = ''
    status: str = ''

    class Config:
        extra = "forbid"


class CashSettingPrefs(BaseModel):
    """Full prefs structure for the cash field_access Setting (its defaults are config.defaults)."""

    class Config:
        extra = "forbid"
