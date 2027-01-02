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
    dow: Optional[dict] = Field(None,
        description="How each day of the week differs: 1.0 is an ordinary day, 0 is no demand, 2.4 is a rush. WebClerk does not fill it in.")
    month: Optional[dict] = Field(None,
        description="How each month differs: 1.0 is an ordinary month, 2 is twice the usual demand. WebClerk does not fill it in.")
    dates: Optional[list] = Field(None,
        description="Named dates with unusual demand, each with its date, factor and number of days. WebClerk does not fill it in.")
    samples: Optional[dict] = Field(None,
        description="How many past days or months each factor rests on; a low number is a weak pattern. WebClerk does not fill it in.")
    basis: Optional[str] = Field(None,
        description="Where the pattern came from: history, manual, vendor or calendar. WebClerk does not fill it in.")   # history | manual | vendor | calendar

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
    units_per_day: Optional[float] = Field(None,
        description="Units used or sold on an ordinary day. WebClerk does not fill it in.")  # the baseline; a profile bends it
    window_days: Optional[int] = Field(None,
        description="Number of days the rate was measured or planned over. WebClerk does not fill it in.")    # measured over / planned over
    samples: Optional[int] = Field(None,
        description="Number of past demands the rate was measured from. WebClerk does not fill it in.")        # demand records behind rate_actual
    dt_computed: Optional[int] = Field(None,
        description="When the rate was measured, in UTC milliseconds. WebClerk does not fill it in.")    # epoch ms — rate_actual, by its one writer
    dt_set: Optional[int] = Field(None,
        description="When the planned rate was set, in UTC milliseconds. WebClerk does not fill it in.")         # epoch ms — rate_expected, by whoever set it
    basis: Optional[str] = Field(None,
        description="What the rate rests on: manual, history, seasonal or vendor. WebClerk does not fill it in.")          # manual | history | seasonal | vendor
    history: Optional[list] = Field(None,
        description="Earlier rates of this item, each with its date. WebClerk does not fill it in.")       # [{dt, units_per_day}] — the item's own curve
    profile: Optional[ItemRateProfile] = Field(None,
        description="How demand changes by weekday, month or named date. WebClerk does not fill it in.")  # pattern: some items are not flat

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
    on_hand: Optional[float] = Field(None,
        description="Units on the shelf now. Moved by receipts, invoices, counts and adjustments; it cannot be typed here.")
    allocated: Optional[float] = Field(None,
        description="Units a person has set aside by hand, so they are not available. No document changes it, and it cannot be typed here.")
    available: Optional[float] = Field(None,
        description="Units free to sell: on hand less allocated. Open orders are not taken off. Set by the system.")
    on_so: Optional[float] = Field(None,
        description="Units still to be invoiced on open sales orders. Set by the system.")       # on sales order
    on_po: Optional[float] = Field(None,
        description="Units still to be received on open purchase orders. Set by the system.")       # on purchase order
    on_qt: Optional[float] = Field(None,
        description="Units on open quotes, each counted by its chance of closing: 10 units at 50% count as 5. Set by the system.")        # on quote (probability-weighted)
    on_rc: Optional[float] = Field(None,
        description="Units received so far, all receipts together. They are already in on hand. Set by the system.")       # on receipt — received, not yet on hand
    on_in: Optional[float] = Field(None,
        description="Units invoiced so far, all invoices together. They are already out of on hand. Set by the system.")       # on invoice (shipped, pending GL)
    on_wo: Optional[float] = Field(None,
        description="Units still to be built on open work orders. Parts a build uses are not counted. Set by the system.")       # on work order
    min: Optional[float] = Field(None,
        description="Reorder point: buy more when stock falls below this. Typed by staff or set from the suggested stock levels.")  # reorder point — trigger replenishment below this
    max: Optional[float] = Field(None,
        description="Order up to this many units when restocking. Typed by staff or set from the suggested stock levels.")  # max stock level — order up to this
    rate_expected: Optional[ItemRate] = Field(None,
        description="Units a day we plan to use or sell. WebClerk does not fill it in.")  # planned consumption — set
    rate_actual: Optional[ItemRate] = Field(None,
        description="Units a day really used or sold, as measured. WebClerk does not fill it in.")    # observed consumption — computed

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
    freight: str = Field('', title="Freight Class", json_schema_extra={'widget': 'text'},
        description="Your own label for how this item shares freight. Lines with different labels on one receipt give a warning; nothing is calculated.")
    duty: str = Field('', title="Duty Class", json_schema_extra={'widget': 'text'},
        description="Your own label for how this item shares duty. Lines with different labels on one receipt give a warning; nothing is calculated.")
    handling: str = Field('', title="Handling Class", json_schema_extra={'widget': 'text'},
        description="Your own label for how this item shares handling. Lines with different labels on one receipt give a warning; nothing is calculated.")
    vat: str = Field('', title="VAT Class", json_schema_extra={'widget': 'text'},
        description="Your own label for how this item shares VAT. Lines with different labels on one receipt give a warning; nothing is calculated.")

    class Config:
        extra = "forbid"


class ItemShelfLife(BaseModel):
    days: int = Field(0, ge=0, title="Shelf Life Days",
        description="Days after our sale the customer has to place the unit; after that the warranty starts by itself. 0 starts it at the sale. Used only when warranty days is set.")

    class Config:
        extra = "forbid"


class ItemWarranty(BaseModel):
    """The warranty each unit of this item carries (Bill, 2026-12-05: WT-100 "a warranty costing
    $100 with a 1 year life and 6 month shelflife"). The same shape as serial.warranty:
    days is the warranty's length; shelf_life.days is how long after our sale the customer has to
    place the unit before the warranty starts on its own. serial~issue copies these to the unit
    when the one issuing names none. Blank on an item means the company's defaults."""
    days: int = Field(0, ge=0, title="Warranty Days",
        description="Length of the warranty in days. Copied to each serial unit when it is issued with no warranty named; 0 uses the default of 12 months.")
    shelf_life: ItemShelfLife = Field(default_factory=ItemShelfLife, title="Shelf Life",
        description="How long a sold unit may wait before its warranty starts by itself.")

    class Config:
        extra = "forbid"


class ItemSpec(BaseModel):
    """One free specification of an item: voltage 240 V, with the document or page that says so (Q687; Bill,
    2026-12-26: "best as a rich object so it can point to its document ida, url or other").
    value is data and nothing follows it. A document is named by ida, never by its number here, so the
    spec means the same on another installation. A url is kept as text: the server never opens it."""
    name: str = Field(min_length=1,
        description="What is specified, such as voltage. Needed on every specification.")
    value: Union[StrictInt, StrictFloat, StrictStr] = Field(description="The specified value, a number or text, such as 240.")
    unit: str = Field('',
        description="Unit of the value, such as V or mm.")
    document_ida: str = Field('',
        description="The ida of the document that states this specification.")
    url: str = Field('',
        description="Web page that states this specification; starts with https:// or http://.")
    note: str = Field('',
        description="Anything else to say about this specification.")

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
    specs: list[ItemSpec] = Field(default_factory=list, title="Specs",
        description="The item's specifications, such as voltage 240 V, each with the document or web page that states it.")
    service: Optional[dict] = Field(None,
        description="Billing rules for a service item, such as its rates and whether time on it is usually billed.")     # kind='service' billing rules — shape: item.default_service_config()
    warranty: Optional[ItemWarranty] = Field(None,
        description="The warranty each unit carries. Blank means 12 months, with 90 days for the customer to place the unit.")
    landed_class: ItemLandedClass = Field(default_factory=ItemLandedClass, title="Landed Class",
        description="Your own labels for which items share a receipt's freight, duty, handling and VAT fairly.")


# ── .metadata (inherits MetadataBase) ─────────────────────────────

class ItemMetadata(MetadataBase):
    """Item-specific metadata. Standard fields inherited."""
    variants: Optional[dict] = Field(None,
        description="The choices this item comes in, such as sizes and colors, and the id its variants share.")    # system-managed variant matrix


# ── .prefs ─────────────────────────────────────────────────────────

class ItemPrefs(RecordPrefsBase):
    """Item prefs — import rules, display, shipping, variants, restrictions."""
    import_prefs: Optional[dict] = Field(None, alias="import")
    import_details: dict = Field(default_factory=dict)
    display: Optional[dict] = None
    shipping: Optional[dict] = Field(None,
        description="How the item is packed: units in a carton, and the weight of one unit. Packing uses it.")
    variants: Optional[dict] = Field(None,
        description="Choices for making variants, such as whether their web names are made automatically.")
    restrictions: Optional[dict] = None


# ── .refs ──────────────────────────────────────────────────────────

class ItemVariantRefs(BaseModel):
    """refs.variants — written by Item.save / set_variant_attrs (item.py)."""
    key: str = Field('',
        description="Short text that tells this variant from the others, built by the system from its attributes.")
    attrs: dict = Field(default_factory=dict,
        description="What makes this variant different, such as size and color.")
    parent_uuid: Optional[str] = Field(None,
        description="Permanent id (uuid) of the item this is a variant of.")
    parent_id: Optional[int] = Field(None,
        description="Record id of the item this is a variant of.")

    class Config:
        extra = 'forbid'


class ItemRefs(RefsBase):
    tags: list[str] = Field(default_factory=list,
        description="Labels staff give the item to group it.")
    keywords: list[str] = Field(default_factory=list,
        description="Words a search finds this item by. Kept up to date by the system.")
    categories: list[str] = Field(default_factory=list,
        description="Groups the item belongs to. Inventory reports can be filtered by them; catalog pricing uses catalog.categories instead.")
    variants: ItemVariantRefs = Field(default_factory=lambda: ItemVariantRefs(),
        description="How this item relates to the item it is a variant of.")
    depends_on: dict = Field(default_factory=dict,
        description="Records this one waits for, as ids by kind of record. WebClerk does not fill it in.")
    # Items shown alongside this one. Item uuids only — a uuid travels with the item
    # between instances; a row id does not. Every entry must be an existing Item.
    related_uuids: list[UUID] = Field(default_factory=list,
        description="Other items to show with this one, by uuid. Each must be an existing item and listed once.")
    source: Optional[SourceRef] = Field(None,
        description="The record this item was made from. WebClerk does not fill it in.")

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
