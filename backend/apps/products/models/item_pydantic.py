"""
Pydantic schemas for Item JSON envelopes.

Inherits standard bases. Item has the richest prefs (import, display, shipping, variants).
"""
from __future__ import annotations

from typing import Optional, Union
from uuid import UUID

from pydantic import BaseModel, Field, StrictFloat, StrictInt, StrictStr, field_validator, model_validator

from common.schemas.envelopes import ConfigBase, MetadataBase, RecordPrefsBase, RefsBase, SourceRef


# ── .quantity (Item-specific, not an envelope — lives on Item.quantity JSONB) ──

class ItemRateProfile(BaseModel):
    """How an item's demand is shaped, as multipliers on units_per_day.

    Some items are not flat (Bill, 2026-09-17): a pattern by day of week, by month,
    around named dates — whatever the item actually does. A multiplier of 1.0 is an
    ordinary day, 0 is a day with no demand (closed Sundays), 2.4 is the Friday rush.

    Kept as multipliers rather than absolute rates so the baseline stays one number:
    change the baseline and the whole shape moves with it.

    dow      {"mon".."sun": factor}
    month    {"1".."12": factor}
    dates    [{"name": "July 4", "dt": epoch_ms | "mm-dd", "factor": 2.1, "span_days": 3}]
    samples  per-bucket counts — a factor fitted to three Tuesdays is noise, and the
             writer must say how thin it is rather than let it pass for a pattern.
    """
    dow: Optional[dict] = None
    month: Optional[dict] = None
    dates: Optional[list] = None
    samples: Optional[dict] = None
    basis: Optional[str] = None   # history | manual | vendor | calendar

    class Config:
        extra = "forbid"


class ItemRate(BaseModel):
    """A consumption rate on Item.quantity — units per day, with what it rests on.

    Two rates, and the difference between them is the signal (Bill, 2026-09-17):
      rate_expected — what we plan for. Set: by a person, or by Alice from history.
      rate_actual   — what is happening. Computed from Pending dt_created (the arrival
                      times of demand), by one writer, never typed by hand.

    rate_actual is a stored measurement, not a stored opinion: it carries the window it
    was measured over and when it was computed, so a stale rate is visible as stale
    instead of passing for current. Blank beats a guess.
    """
    units_per_day: Optional[float] = None  # the baseline; a profile bends it
    window_days: Optional[int] = None    # measured over / planned over
    samples: Optional[int] = None        # demand records behind rate_actual
    dt_computed: Optional[int] = None    # epoch ms — rate_actual, by its one writer
    dt_set: Optional[int] = None         # epoch ms — rate_expected, by whoever set it
    basis: Optional[str] = None          # manual | history | seasonal | vendor
    history: Optional[list] = None       # [{dt, units_per_day}] — the item's own curve
    profile: Optional[ItemRateProfile] = None  # pattern: some items are not flat

    class Config:
        extra = "forbid"


class ItemQuantity(BaseModel):
    """Schema for Item.quantity JSONB — inventory bucket states + control points.

    Bucket fields are updated by inventory services (pending drain, reservations,
    transaction lifecycle). Control fields (min/max) are set by the
    recommend_inventory_bounds() service or manually.

    Rates say what min and max cannot: min is a level, a rate is a speed. What decides
    whether a line joins the next delivery is whether stock survives until the truck
    after it — a level cannot answer that alone.
    """
    on_hand: Optional[float] = None
    allocated: Optional[float] = None
    available: Optional[float] = None
    on_so: Optional[float] = None       # on sales order
    on_po: Optional[float] = None       # on purchase order
    on_qt: Optional[float] = None        # on quote (probability-weighted)
    on_rc: Optional[float] = None       # on receipt — received, not yet on hand
    on_in: Optional[float] = None       # on invoice (shipped, pending GL)
    on_wo: Optional[float] = None       # on work order
    min: Optional[float] = None  # reorder point — trigger replenishment below this
    max: Optional[float] = None  # max stock level — order up to this
    rate_expected: Optional[ItemRate] = None  # planned consumption — set
    rate_actual: Optional[ItemRate] = None    # observed consumption — computed

    class Config:
        extra = "forbid"


# ── .config ────────────────────────────────────────────────────────

class ItemLandedClass(BaseModel):
    """The item's class for each of a receipt's charges (Bill, 2026-11-26): a label the company
    chooses, blank when it does not use them — most will not. Items with the same label spread a
    charge together fairly; a receipt whose lines carry different labels for a charge is the cue
    to coach receiving like items on one receipt (corn and wheat on one, gold on another).
    A label, not a rate: nothing is calculated from it. The names are the receipt's charges
    (allocations.freight / duty / handling / vat). ~/Allie/readmes/113-unallocated-charges-at-journalize.md"""
    freight: str = Field('', title="Freight Class", json_schema_extra={'widget': 'text'})
    duty: str = Field('', title="Duty Class", json_schema_extra={'widget': 'text'})
    handling: str = Field('', title="Handling Class", json_schema_extra={'widget': 'text'})
    vat: str = Field('', title="VAT Class", json_schema_extra={'widget': 'text'})

    class Config:
        extra = "forbid"


class ItemShelfLife(BaseModel):
    days: int = Field(0, ge=0, title="Shelf Life Days")

    class Config:
        extra = "forbid"


class ItemWarranty(BaseModel):
    """The warranty each unit of this item carries (Bill, 2026-12-05: WT-100 "a warranty costing
    $100 with a 1 year life and 6 month shelflife"). The same shape as serial.warranty:
    days is the warranty's length; shelf_life.days is how long after our sale the customer has to
    place the unit before the warranty starts on its own. serial~issue copies these to the unit
    when the one issuing names none. Blank on an item means the company's defaults."""
    days: int = Field(0, ge=0, title="Warranty Days")
    shelf_life: ItemShelfLife = Field(default_factory=ItemShelfLife, title="Shelf Life")

    class Config:
        extra = "forbid"


class ItemSpec(BaseModel):
    """One free specification of an item: voltage 240 V, with the document or page that says so (Q687; Bill,
    2026-12-26: "best as a rich object so it can point to its document ida, url or other").
    value is data and nothing follows it. A document is named by ida, never by its number here, so the
    spec means the same on another installation. A url is kept as text: the server never opens it."""
    name: str = Field(min_length=1)
    value: Union[StrictInt, StrictFloat, StrictStr]
    unit: str = ''
    document_ida: str = ''
    url: str = ''
    note: str = ''

    class Config:
        extra = "forbid"

    @model_validator(mode='before')
    @classmethod
    def _names_what_it_takes(cls, spec):
        unknown = sorted(set(spec) - set(cls.model_fields)) if isinstance(spec, dict) else []
        if unknown:
            raise ValueError(f"a spec takes {', '.join(cls.model_fields)}; not {', '.join(unknown)}. "
                             "Put anything else in note, or make it a spec of its own")
        return spec

    @field_validator('url')
    @classmethod
    def _is_a_web_address(cls, url):
        if url and not url.lower().startswith(('https://', 'http://')):
            raise ValueError('a url starts with https:// or http://')
        return url


class ItemConfig(ConfigBase):
    specs: list[ItemSpec] = Field(default_factory=list, title="Specs")
    service: Optional[dict] = None     # kind='service' billing rules — shape: item.default_service_config()
    warranty: Optional[ItemWarranty] = None
    landed_class: ItemLandedClass = Field(default_factory=ItemLandedClass, title="Landed Class")


# ── .metadata (inherits MetadataBase) ─────────────────────────────

class ItemMetadata(MetadataBase):
    """Item-specific metadata. Standard fields inherited."""
    variants: Optional[dict] = None    # system-managed variant matrix


# ── .prefs ─────────────────────────────────────────────────────────

class ItemPrefs(RecordPrefsBase):
    """Item prefs — import rules, display, shipping, variants, restrictions."""
    import_prefs: Optional[dict] = Field(None, alias="import")
    import_details: dict = Field(default_factory=dict)
    display: Optional[dict] = None
    shipping: Optional[dict] = None
    variants: Optional[dict] = None
    restrictions: Optional[dict] = None


# ── .refs ──────────────────────────────────────────────────────────

class ItemVariantRefs(BaseModel):
    """refs.variants — written by Item.save / set_variant_attrs (item.py)."""
    key: str = ''
    attrs: dict = Field(default_factory=dict)
    parent_uuid: Optional[str] = None
    parent_id: Optional[int] = None

    class Config:
        extra = 'forbid'


class ItemRefs(RefsBase):
    tags: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    variants: ItemVariantRefs = Field(default_factory=lambda: ItemVariantRefs())
    depends_on: dict = Field(default_factory=dict)
    # Items shown alongside this one. Item uuids only — a uuid travels with the item
    # between instances; a row id does not. Every entry must be an existing Item.
    related_uuids: list[UUID] = Field(default_factory=list)
    source: Optional[SourceRef] = None

    @field_validator('related_uuids')
    @classmethod
    def _related_items_exist(cls, v: list[UUID]) -> list[UUID]:
        if len(set(v)) != len(v):
            raise ValueError('related_uuids has duplicates')
        if v:
            from apps.products.models import Item
            found = set(Item.objects.filter(uuid__in=v).values_list('uuid', flat=True))
            missing = [str(u) for u in v if u not in found]
            if missing:
                raise ValueError(f'related_uuids: no item with uuid {", ".join(missing)}')
        return v


# ── Setting defaults ──────────────────────────────────────────────

class ItemSettingDefaults(BaseModel):
    status: str = "active"
    is_active: bool = True
    type: str = ""
    category: str = ""

    class Config:
        extra = "forbid"
