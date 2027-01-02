"""Record aspects — single-model JSON fields that had no schema.

Each shape was read from the stored data and the code that writes it
(2026-09-18). dt values are epoch milliseconds (UTC).
"""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field

from common.schemas.epoch_ms import EpochMs


# ── Item ────────────────────────────────────────────────────────────────

class ItemGls(BaseModel):
    """GL account per posting role."""
    revenue: str = Field('',
        description="Ledger account credited when this item is invoiced. When blank, a save fills in the company default.")
    cogs: str = Field('',
        description="Cost of goods sold: the ledger account charged with the item's cost when it is invoiced, and with stock adjustments.")
    inventory: str = Field('',
        description="Ledger account that holds the stock's value: goes up on a receipt, down on an invoice. When blank, a save fills in the default.")
    purchase: str = Field('',
        description="Accounts payable account for buying this item. When blank, a save fills in the company default. Receipts do not post by it.")
    variance: str = Field('',
        description="Ledger account for cost differences. When blank, a save fills in the company default. No posting reads it.")


class ItemFlags(BaseModel):
    linked: bool = False
    pacing: bool = False
    serialized: bool = Field(False,
        description="Each unit has its own serial number. A document line's quantity is then the count of the serial numbers on it.")
    not_tracked: bool = Field(False,
        description="No stock is kept, as for labor or freight: quantities do not move. Always on for time-tracking items.")
    discountable: bool = Field(False,
        description="Marks the item as one that may be discounted. A label only: prices do not check it.")
    tally_by_type: bool = False
    print_suppressed: bool = Field(False,
        description="Marks the item to be left off printed documents. A label only: printing does not check it.")
    back_order_allowed: bool = Field(False,
        description="Marks the item as one that may be sold when out of stock. A label only: orders do not check it.")


class ItemTaxCode(BaseModel):
    code: str = Field('',
        description="Tax code for the item, at most 120 characters. For reference: sales tax is not worked out from it.")
    category: str = Field('',
        description="Tax group the item belongs to. For reference: sales tax is not worked out from it.")
    rate: Optional[float] = Field(None,
        description="Tax rate noted for the item. For reference: a document uses its own rate, not this one.")
    jurisdiction: str = Field('',
        description="State, region or country this tax code is for. For reference only.")
    jurisdiction_params: List[str] = Field(default_factory=list,
        description="Extra details a tax authority asks for, one entry each. For reference only.")
    exemptions: List[str] = Field(default_factory=list,
        description="Reasons or groups for which the item is not taxed, one entry each. For reference only.")


# ── Project ─────────────────────────────────────────────────────────────

class ProjectSuccess(BaseModel):
    definition: str = ''
    metrics: List[str] = Field(default_factory=list)


class ProjectScope(BaseModel):
    in_: List[str] = Field(default_factory=list, alias='in')
    out: List[str] = Field(default_factory=list)

    model_config = {'populate_by_name': True}


class ProjectObjective(BaseModel):
    summary: str = ''
    success: ProjectSuccess = Field(default_factory=ProjectSuccess)
    scope: ProjectScope = Field(default_factory=ProjectScope)


class ProjectTask(BaseModel):
    id: Optional[int] = None
    title: str = ''
    done: bool = False
    weight: int = 1


class ProjectTasks(BaseModel):
    items: List[ProjectTask] = Field(default_factory=list)
    total: int = 0
    completed: int = 0
    weight_total: int = 0
    weight_completed: int = 0
    notes: str = ''                          # free text, before tasks were itemised


class ProjectLogistics(BaseModel):
    budget: float = 0
    deadline: Optional[int] = None
    timezone: str = ''
    resources: List[str] = Field(default_factory=list)
    notes: str = ''


# ── Setting / Document paths ────────────────────────────────────────────

class SettingPaths(BaseModel):
    """Where a Setting's schema and model live."""
    schema_: str = Field('', alias='schema')
    model: str = ''
    setting_model: str = ''

    model_config = {'populate_by_name': True}


class DocumentPath(BaseModel):
    """Every location a document is known by."""
    type: str = ''
    key: str = ''
    url: str = ''
    source: str = ''
    local: str = ''
    description: str = ''
    heading: str = ''
    file: str = ''
    relative: str = ''
    full: str = ''
    git_path: str = ''
    storage: str = ''
    dot: str = ''
    svg: str = ''
    mapping: str = ''


# ── Serial / Warehouse ──────────────────────────────────────────────────

class SerialGeo(BaseModel):
    """One position and when it was read. Degrees and metres: the same four keys as a document's
    metadata.address.geo. For a unit that moves it is where the unit was last inspected (Bill, 2026-12-11)."""
    lat: Optional[float] = None
    lng: Optional[float] = None
    altitude: Optional[float] = None         # above sea level
    accuracy: Optional[float] = None         # of the reading, as the device reports it
    dt: Optional[int] = None                 # when it was read: epoch ms, UTC


class SerialSite(BaseModel):
    """Where the unit is. The screens' type is frontend/src/apps/products/types/serialTypes.ts;
    tests/test_serial_site.py fails when the two differ."""
    # Bill, 2026-12-11: a fixed part's installed position, or a moving part's last inspected one;
    # and the permanent uuid of the station or structure it belongs to (MeshMobility structure_uuid).
    geo: Optional[SerialGeo] = None
    structure_uuid: str = ''
    warehouse_id: Optional[int] = None
    bin: str = ''
    # Where the unit is when a customer holds it: the customer, and the person the customer
    # placed it with (serial~assign). The name is kept for lists; refs.links.contact is the link.
    customer_id: Optional[int] = None
    contact_id: Optional[int] = None
    contact: str = ''


class QuestionGuess(BaseModel):
    """One person's best guess at a question's answer (question_answer config.background.guesses). Written before
    the answer and never changed; score is set once the answer is in."""
    id: Optional[int] = None          # contact id of who guessed
    by: str = ''                      # the name they are shown by
    text: str = ''
    confidence: str = ''              # confident, unsure, guessing
    dt: Optional[int] = None          # epoch ms
    score: str = ''                   # hit, part, miss


class SerialShelfLife(BaseModel):
    """From our sale: the time the customer has to place the unit with its own customer. The
    warranty starts at the placement, or when the shelf life ends (Bill, 2026-12-01)."""
    days: Optional[int] = None
    dt_start: Optional[EpochMs] = None
    dt_end: Optional[EpochMs] = None


class SerialWarranty(BaseModel):
    provider: str = ''
    terms: str = ''
    days: Optional[int] = None
    dt_start: Optional[EpochMs] = None
    dt_end: Optional[EpochMs] = None
    #: What started it: 'assign' (placed in time), 'shelf-life' (the shelf life ran out), 'sale'.
    started_by: str = ''
    shelf_life: Optional[SerialShelfLife] = None


class WarehouseLocation(BaseModel):
    lat: Optional[float] = None
    lng: Optional[float] = None


class WarehouseCount(BaseModel):
    """The last physical count at this location."""
    aisle: str = ''
    shelf: str = ''
    column: str = ''
    bin: str = ''
    value: int = 0
    deviation: int = 0
    counted_by: str = ''
    counted_by_id: Optional[int] = None      # contact id
    dt_counted: Optional[int] = None


# ── Metrics by period ───────────────────────────────────────────────────

class MetricPeriod(BaseModel):
    """One period's aggregates. Periods are entries, not keys (Bill, 2026-09-18)."""
    period: str = Field('',
        description="The period the figures are for, such as 2026Q3 or 2026-09. WebClerk does not fill it in.")                         # e.g. 2026Q3, 2026-09
    sales: float = Field(0,
        description="Sales in the period, in money. WebClerk does not fill it in.")
    purchases: float = Field(0,
        description="Purchases in the period, in money. WebClerk does not fill it in.")
    margin: float = Field(0,
        description="Margin in the period, in money. WebClerk does not fill it in.")
    orders: int = Field(0,
        description="Number of orders in the period. WebClerk does not fill it in.")
    invoices: int = Field(0,
        description="Number of invoices in the period. WebClerk does not fill it in.")


class MetricCounts(BaseModel):
    orders: int = Field(0,
        description="Number of orders. WebClerk does not fill it in.")
    invoices: int = Field(0,
        description="Number of invoices. WebClerk does not fill it in.")
    quotes: int = Field(0,
        description="Number of quotes. WebClerk does not fill it in.")
    purchases: int = Field(0,
        description="Number of purchase orders. WebClerk does not fill it in.")
    cash_entries: int = Field(0,
        description="Number of payments. WebClerk does not fill it in.")


class PeriodMetrics(BaseModel):
    counts: MetricCounts = Field(default_factory=MetricCounts,
        description="Number of documents of each kind. WebClerk does not fill it in.")
    periods: List[MetricPeriod] = Field(default_factory=list,
        description="Figures by period, such as this month, this year and last year. Set by the system.")
