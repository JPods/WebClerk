"""Abstract base line model for transaction line items.
Used by QuoteLine, OrderLine, RequisitionLine, WorkOrderLine, InvoiceLine, PurchaseLine.
The goal is to keep a compact set of JSON fields that capture the rich
state of a line (pricing, cost, quantities, taxes, metadata, workflow, etc.)
    without exploding the relational schema. Each JSON field has a structured
    default producer for clarity and forward compatibility.

Google Doc (design):
https://docs.google.com/document/d/12C8LHt8x1Bl6spM_iHFC6DK01eIxQzD5_4-3cK9ybow/edit?tab=t.0
"""

from decimal import Decimal
from typing import Any, Callable, Dict
from django.db import models
from common.models import BaseModel, default_prefs, default_metadata, default_refs
from apps.core.services.door import Refused
from apps.transactions.models import journal_lock
from apps.transactions.models.document_level import stricter
from apps.transactions.models.hard_delete import HardDeleteOnly
from apps.transactions.models.base_transaction_model import default_tax

BASE_DECIMAL_DEFAULT = Decimal("0.00")
BASE_INT_DEFAULT = Decimal("0")
def default_readonly():
    return {
        "readonly":["item_id","uuid_item","line_number","is_archived",]
    }

def default_item() -> Dict[str, Any]:
    return {
        # id of the item record, its soft ida, etc...
        # readonly on frontend
        "item_id": None,
        "ida_item": "",
        "uuid_item": "",
        #readwrite
        "description": "",
        "description_text": "",
        "time_lead": None,
        "addresses": [],
        "unit_measure": "",
        # sequence of display in frontend. User changeable
        "sequence": 0,
        "line_number": 0,
        "is_active": True,
        "is_archived": False
    }

def _normalize_line_kind(name: str | None) -> str:
    """Map model_name or ad-hoc tokens to a canonical line kind."""
    n = (name or "").lower().strip()
    n = n.replace("-", "_")
    # collapse common variants
    aliases = {
        "quote": "quote", "quote_line": "quote", "quoteline": "quote",
        "order": "order", "order_line": "order", "orderline": "order",
        "invoice": "invoice", "invoice_line": "invoice", "invoiceline": "invoice",
        "workorder": "workorder", "workorderline": "workorder", "work_order": "workorder",
        "purchase": "purchase", "purchaseline": "purchase", "purchase_line": "purchase",
        "receipt": "receipt", "receiptline": "receipt", "receipt_line": "receipt",
    }
    return aliases.get(n, n)



def default_quantity(transaction_type: str | None = None) -> Dict[str, Any]:
    """Return the canonical quantity JSONB structure for a line.

    quantity.active is the verb of the document:
      - quote_line:   quantity being proposed
      - order_line:      quantity being ordered
      - invoice_line:    quantity being shipped
      - purchase_line:   quantity being purchased
      - receipt_line:    quantity being received
      - workorder_line:  quantity being produced

    The same three keys carry every document type:
      - active:     the quantity this line is acting on (the verb)
      - remaining:  active minus what has transferred downstream
      - staged:     the anchor: what the parent line had left when this line was made from it,
                    kept through every later change to active (= active for standalone)

    Controls:
      - is_fixed:   whether quantity is locked from editing
      - precision:  decimal places for quantity math
      - is_blanket: blanket/open-ended quantity (optional)
      - increment:  minimum order increment (optional), used the blanket order fulfillment
      - cancel:     quantity order~complete took off active (present only when it did)

    Quantity flow for standalone lines (no parent):
      All types: active=10 → staged=10, remaining=10

    Parent-child (quote_line -> order_line, order_line -> invoice_line only):
      child.parent_line_id = parent line pk, set at creation
      parent.remaining     = parent.active − Σ children.active   (recomputed, never decremented)

      Example: Order(active=10) → Invoice(active=6) → Order remaining = 4
               The 6 on the invoice IS the shipped quantity.

    Full definitions: readmes/transactions/line-quantity.md

    There is no 'shipped' or 'picked' key. Shipped quantity is
    invoice_line.quantity.active. Remaining to ship is order_line.quantity.remaining.
    The document type gives the quantity its meaning.

    Legacy keys (ordered, invoiced, received, placed, actioned, processing, etc.) are DEPRECATED.
    Transfer services should read/write staged/active/remaining only.
    """
    # All known types share the same canonical structure.
    # normalize_quantity_map() fills the staged snapshot on creation and
    # computes remaining. See readmes/transactions/line-quantity.md.
    _KNOWN_KINDS = {
        "quote", "order", "invoice", "purchase", "workorder", "receipt",
    }
    kind = _normalize_line_kind(transaction_type)
    if kind in _KNOWN_KINDS:
        return {
            "staged": 0,
            "active": 0,
            "remaining": 0,
            "is_fixed": False,
            "is_complete": False,
            "precision": 2,
            "is_blanket": False,
            "increment": 0,
        }
    # Unknown type — use None sentinels so callers can detect missing data
    return {
        "staged": None,
        "active": None,
        "remaining": None,
        "is_fixed": False,
        "precision": 2,
    }


#: Line kinds whose backlog is cut when the line is completed: the ones a child document line
#: consumes (line_parent.CHILD_OF). A workorder line is consumed by its own events and is not cut.
_CUT_KINDS = ("quote", "order", "purchase")


def normalize_quantity_map(
    q: Dict[str, Any] | None,
    transaction_type: str | None = None,
    *,
    children_sum: float | None = None,
    is_new: bool = False,
) -> Dict[str, Any]:
    """Normalize a quantity JSON blob to the canonical structure.

    This is the ONE writer of quantity.remaining.
    Definitions: readmes/transactions/line-quantity.md

      active    — the verb of the document; the only quantity any calculation reads
      staged    — snapshot at creation; filled from active only when is_new and absent
      remaining — active − children_sum; signed, never floored; 0 when is_complete
      cancel    — what was cut from active when the line was completed (quote, order,
                  purchase lines); put back into active when is_complete is cleared

    children_sum is the sum of child lines' active (see services/line_parent.py).
    None means this line has no child line model; remaining = active.

    Quantities are signed. Unknown keys (children_active, parent_active,
    parent_remaining, converted_from_*, legacy keys) are dropped.
    """
    base = default_quantity(transaction_type)
    src = q if isinstance(q, dict) else {}
    out = dict(base)

    for key in ("staged", "active"):
        if src.get(key) is not None:
            try:
                out[key] = float(src[key])
            except (TypeError, ValueError):
                out[key] = 0
        elif out.get(key) is None:
            out[key] = 0

    if "is_fixed" in src:
        out["is_fixed"] = bool(src["is_fixed"])
    if "precision" in src:
        try:
            out["precision"] = int(src["precision"])
        except (TypeError, ValueError):
            pass
    if "is_complete" in src:
        out["is_complete"] = bool(src["is_complete"])
    if "is_blanket" in src:
        out["is_blanket"] = bool(src["is_blanket"])
    # cancel: what order~complete took off active (Bill, 2026-11-30). Kept only where it exists,
    # so a line that was never cut short carries no such key. No calculation reads it.
    if src.get("cancel"):
        try:
            out["cancel"] = float(src["cancel"])
        except (TypeError, ValueError):
            pass
    if "increment" in src:
        try:
            out["increment"] = float(src["increment"]) if src["increment"] is not None else 0
        except (TypeError, ValueError):
            out["increment"] = 0

    # staged is a snapshot taken once, at creation. An existing line keeps
    # whatever staged it has; edits to active never move it.
    if is_new and src.get("staged") is None:
        out["staged"] = out["active"]

    precision = out.get("precision", 2)
    active = out.get("active", 0) or 0
    consumed = float(children_sum or 0)

    # Ending a line (Bill, 2026-11-30: the complete tick, a close and order~complete all follow
    # one rule). A quote, order or purchase line that is complete is cut to what moved
    # downstream: active becomes what its children took, and the rest is added to cancel.
    # Only a backlog is cut (an over-shipped line keeps its active). Clearing is_complete puts
    # the canceled quantity back, so a mistaken tick is undone by unticking.
    if _normalize_line_kind(transaction_type) in _CUT_KINDS and children_sum is not None:
        canceled = float(out.get("cancel") or 0)
        if out.get("is_complete"):
            unconsumed = float(_to_decimal(active - consumed, places=6))
            if unconsumed and (unconsumed > 0) == (active > 0):
                out["cancel"] = float(_to_decimal(canceled + unconsumed, places=6))
                out["active"] = active = consumed
        elif canceled:
            out["active"] = active = float(_to_decimal(active + canceled, places=6))
            out.pop("cancel", None)

    out["remaining"] = float(_to_decimal(active - consumed, places=precision))
    if out.get("is_complete"):
        out["remaining"] = 0

    return out


def left_to_convert(q: Dict[str, Any] | None, *, even_if_none: bool = False) -> Dict[str, Any] | None:
    """The quantity a document made from this line takes: its remaining, never its active (Bill,
    2026-12-07: "Let's standardize of .remaining in our line base"). An invoice, a purchase, a receipt
    and a work order all read it. None when nothing is left: remaining zero, or of the other sign from
    active (taken past its quantity). A credit line (negative) converts as it is (Bill, 2026-11-13).
    ``even_if_none``: 0 instead of None, for a line kept though nothing is left (an order's line of
    approved hours, Q529). The new line starts fresh: staged is what it was made with."""
    src = q if isinstance(q, dict) else {}
    remaining = float(src.get("remaining", 0) or 0)
    active = float(src.get("active", 0) or 0)
    if even_if_none:
        remaining = max(remaining, 0.0)
    elif remaining == 0 or (remaining > 0) != (active > 0):
        return None
    out = {"active": remaining, "staged": remaining, "remaining": remaining}
    for key in ("precision", "is_fixed"):
        if key in src:
            out[key] = src[key]
    return out


def default_cost() -> Dict[str, Any]:
    """Firm cost schema for all line models (exec + sell).
    Keys mirror what Purchase totals expect to aggregate.
    """
    return {
        # per-line unit and extended
        "unit": 0.0,
        "unit_base": 0.0,
        "discount_percent": 0.0,
        "discount_amount": 0.0,
        # surcharges and logistics
        "shipping": 0.0,
        "handling": 0.0,
        "freight": 0.0,
        "commissions": 0.0,
        # taxes
        "tax_rate": 0.0,
        "tax": 0.0,
        # controls
        "is_fixed": False,
        "precision": 2,
        # optional metadata (stable keys, keep but don’t rely on for math)
        "tax_code": "",
        "tax_code_id": 0,
        "tax_lookup_id": 0,
    }

def default_price() -> Dict[str, Any]:
    """Firm price schema per line (authoritative keys and defaults)."""
    return {
        "unit": 0.0,
        "unit_base": 0.0,
        "discount_percent": 0.0,
        "discount_amount": 0.0,     # a flat dollar discount on the line (used only when no percent)
        "is_fixed": False,
        "precision": 2,
    }

from common.decimals import safe_decimal as _to_decimal  # noqa: E302

def normalize_price_map(p: Dict[str, Any] | None) -> Dict[str, Any]:
    """Normalize price JSON to a JSON-serializable shape (floats/ints only)."""
    base = default_price()
    data = dict(base)
    if isinstance(p, dict):
        # precision
        prec = base.get("precision", 2)
        if "precision" in p:
            try:
                raw = p.get("precision")
                if raw is not None:
                    prec = int(raw)
            except Exception:
                pass
        data["precision"] = prec
        # money-like values
        for key, places in (("unit", prec), ("discount_amount", prec)):
            if key in p:
                try:
                    data[key] = float(_to_decimal(p.get(key), places=int(places)))
                except Exception:
                    data[key] = 0.0
        # percent with fixed 2dp
        if "discount_percent" in p:
            try:
                data["discount_percent"] = float(_to_decimal(p.get("discount_percent"), places=2))
            except Exception:
                data["discount_percent"] = 0.0
        if "is_fixed" in p:
            data["is_fixed"] = bool(p.get("is_fixed"))
    return data

def assert_discount_percent(line) -> None:
    """A line's discount percent is from 0 to 100, on its price and on its cost. Above 100 the discounted
    unit is negative, and below 0 the totals engine reads none (totals_compute._discounted_unit), so either
    was saved as something other than what was typed. Every save of a line comes here (BaseLineCore.save);
    the browser refuses the same range in the same words (lineFields.LINE_COLUMNS.discount_pct)."""
    from apps.core.services.door import Refused
    for envelope, what, unit in (('price', 'price', 'unit_price'), ('cost', 'cost', 'unit_cost')):
        held = getattr(line, envelope, None)
        try:
            percent = float((held or {}).get('discount_percent') or 0) if isinstance(held, dict) else 0.0
        except (TypeError, ValueError):
            continue                                    # not a number: normalize_*_map reads it as none
        if not 0 <= percent <= 100:
            raise Refused(400, 'discount_percent_out_of_range',
                          f"A line's discount percent is from 0 to 100: {percent:g} was not saved. "
                          f"To raise the {what}, change {unit}.")


def assert_commission_names_a_rep(line) -> None:
    """A commission typed on a line names the rep it is owed to (L2p-005). One already stored without a rep
    does not stop another change to the line: the post refuses it (commission_compute.accrue_commission)."""
    from apps.core.services.door import Refused
    from apps.transactions.services.pricing.commission_compute import NO_REP, names_no_rep
    held = getattr(line, 'commission', None)
    bad = [r for r in (held.get('reps') or []) if names_no_rep(r)] if isinstance(held, dict) else []
    if not bad:
        return
    stored = None if line._state.adding else type(line).objects.filter(pk=line.pk).values_list('commission', flat=True).first()
    rates = [r.get('rate_pct') for r in (stored or {}).get('reps') or [] if names_no_rep(r)]
    if [r.get('rate_pct') for r in bad] != rates:
        raise Refused(400, 'commission_names_no_rep', f'{NO_REP}.')


def normalize_cost_map(c: Dict[str, Any] | None) -> Dict[str, Any]:
    """Normalize line.cost to a strict, JSON-serializable shape."""
    base = default_cost()
    out = dict(base)

    if not isinstance(c, dict):
        return out

    # precision first
    prec = base["precision"]
    if "precision" in c:
        try:
            raw = c.get("precision")
            if raw is not None:
                prec = int(raw)
        except Exception:
            pass
    out["precision"] = prec

    # money-like values coerced to floats with given precision. The cost's own discount is kept as the
    # price's is (Bill, Q555): the totals engine takes it off the line, so losing it here billed it in full.
    for key, places in (
        ("unit", prec),
        ("discount_amount", prec),
        ("discount_percent", 2),
        ("shipping", prec),
        ("handling", prec),
        ("freight", prec),
        ("commissions", prec),
        ("tax", prec),
    ):
        if key in c:
            try:
                out[key] = float(_to_decimal(c.get(key), places=int(places)))
            except Exception:
                out[key] = float(0)

    # tax_rate as float (4dp tolerance)
    if "tax_rate" in c:
        try:
            out["tax_rate"] = float(_to_decimal(c.get("tax_rate"), places=4))
        except Exception:
            out["tax_rate"] = 0.0

    # controls and optional metadata
    if "is_fixed" in c:
        out["is_fixed"] = bool(c.get("is_fixed"))
    if "tax_code" in c:
        out["tax_code"] = str(c.get("tax_code") or "")
    if "tax_code_id" in c:
        try:
            out["tax_code_id"] = int(c.get("tax_code_id") or 0)
        except Exception:
            out["tax_code_id"] = 0

    # A receipt line's share of each of its receipt's charges: the user's own figures (Bill,
    # 2026-11-25). Validated, never coerced: a bad share is refused, because it decides where
    # money lands. landed_override (pins that took the remainder) is gone and is refused by name.
    if "landed_override" in c:
        from django.core.exceptions import ValidationError
        raise ValidationError("cost.landed_override is gone: a line's share of a charge is "
                              "cost.landed.<freight|duty|handling|vat>, and the receipt's spread "
                              "command fills it.")
    shares = c.get("landed")
    if shares:
        from common.schemas.transaction_envelopes import LineLanded
        shares = {k: v for k, v in LineLanded(**shares).model_dump().items() if v}
        if shares:
            out["landed"] = shares

    return out


def default_physical() -> Dict[str, Any]:
    return {
        "weight": {"value": 0.0, "unit": ""},
        "dimensions": {"length": 0.0, "width": 0.0, "height": 0.0, "unit": ""},
        "volume": {"value": 0.0, "unit": ""},
        "package_count": 0,
        "is_hazmat": False,
        # Where the goods are: a line names its warehouse (else the header's
        # shipping.warehouse_id), and a count line may name the layer it counted.
        "warehouse_id": None,
        "layer_id": None,
    }


def default_events() -> list:
    return []


# What happened to a stock line, one entry per Pending applied to it.
#
# The Pending is what moves stock and money: the line door writes it, the applier applies it
# under the item's lock. ``events[]`` is the line's own record of each Pending that applied to
# it, appended by the applier in that same transaction (Pending._record_line_event), never by a
# request, keyed by the event id so a re-apply adds nothing. A sale's event carries what it
# consumed ({layers: [{layer_id, qty, unit_cost}], cost, short}); a count's carries the book,
# the count and the variance. This per-line history is what the future trading-partner `flow`
# feature builds on (Bill, 2026-09-26).
EVENTS_HELP = "Each time this line moved stock: when, how many and at what cost. WebClerk adds to it; no one edits it"


def forecast_probability(transaction: Any) -> float:
    """Close probability for a quote, as a 0.0-1.0 multiplier.

    Quote.probability is a FloatField defaulting to 0.0, so an untouched
    quote cannot be told apart from a deliberate 0%. Treating that default as
    a real probability multiplied every quote line's forecast by zero. Zero
    means "not set" here and yields 1.0.

    Accepts either scale: a stored value above 1.0 is read as a percentage.
    """
    prob_raw = getattr(transaction, 'probability', None)
    if prob_raw is None:
        metadata = getattr(transaction, 'metadata', None)
        if isinstance(metadata, dict):
            prob_raw = metadata.get('probability')
    if not prob_raw:
        return 1.0
    try:
        value = float(prob_raw)
    except (TypeError, ValueError):
        return 1.0
    if value > 1.0:
        value = value / 100.0
    return value if value > 0 else 1.0


def line_item_id(line) -> int | None:
    """The item a line moves: the FK when set, else the id in the item envelope."""
    if getattr(line, 'item_fk_id', None):
        return line.item_fk_id
    item = line.item if isinstance(getattr(line, 'item', None), dict) else {}
    for key in ('item_id', 'id_num', 'id'):
        raw = item.get(key)
        if raw:
            try:
                return int(raw)
            except (TypeError, ValueError):
                continue
    return None


class BaseLineCore(HardDeleteOnly, BaseModel):
    """Abstract core for all transaction line models.
    Shared envelopes only; no price field here.
    Concrete models must define `parent = models.ForeignKey(...)`.
    """
    # IMPORTANT: do NOT declare parent_id here; Django will add it from the FK on concrete classes.

    # Stable, user-visible line sequence number.  Auto-assigned from
    # parent.line_increment on first save when left at 0.
    # Replaces the old item.line_number JSON key.
    line_number = models.IntegerField(default=0, db_index=True,
        help_text="Number of the line on its document. WebClerk counts up by 10 to leave room between lines")

    # Line type — controls how this line's amount routes in totals.
    #   product    (default) → adds to subtotal, taxed at header rate
    #   commission → rep line — invoiced to manufacturer for commission, not to customer
    #   tax        → adds to tax total (environmental fee, recycling, bottle deposit)
    #   shipping   → adds to shipping total (freight line, handling charge)
    #   discount   → subtracts from subtotal
    # No VAT mechanism at this time — US sales tax model only.
    LINE_TYPE_CHOICES = [
        ('product', 'Product'),
        ('commission', 'Commission'),
        ('tax', 'Tax'),
        ('shipping', 'Shipping'),
        ('discount', 'Discount'),
        ('finance-charge', 'Finance Charge'),  # interest on past-due balance → totals.finance_charge
        # A count workorder's lines (plan §16b/§16c): 'count' carries what was counted,
        # 'adjust' a change with its reason in comments.process.
        ('count', 'Count'),
        ('adjust', 'Adjust'),
        # A production workorder's lines (plan 2026-09-26-workorder-window): one item per line,
        # signed. 'build' (+) is the item being made; 'consume' (−) a part it uses; 'scrap' (−)
        # the part expected lost, corrected to actual before Complete. Nothing moves until Complete.
        ('build', 'Build'),
        ('consume', 'Consume'),
        ('scrap', 'Scrap'),
        # An inventory adjustment's line, on a count workorder: what the item should be. It moves at Complete.
        ('restate', 'Restate'),
    ]
    line_type = models.CharField(max_length=20, choices=LINE_TYPE_CHOICES, default='product', db_index=True,
        help_text="What the line is: product, commission, tax, shipping, discount or finance-charge; count, adjust, build, consume and scrap on work orders")

    price_level = models.CharField(max_length=50, blank=True, null=True, db_column="price_level",
        help_text="Price level the line was priced at: retail, wholesale, distributor or sample")
    # status inherited from BaseModel

    # FK-first: proper ForeignKey to Item for referential integrity.
    # The `item` JSONField below holds denormalized item details (description, etc.)
    # for fast reads; the FK is the source of truth for the relationship.
    item_fk = models.ForeignKey(
        'products.Item', on_delete=models.PROTECT,
        blank=True, null=True,
        db_column='item_id_fk', related_name='%(class)s_lines',
        help_text="The item on this line. Empty when the line is not for an item in the catalog",
    )

    # The line whose backlog this line consumes. Only order_line (parent: quote_line)
    # and invoice_line (parent: order_line) set it; the child's type names the parent table.
    # BigInt, not FK: deleting a parent line must not delete its children.
    # Named parent_line_id because parent_id on a line means the header.
    parent_line_id = models.BigIntegerField(blank=True, null=True, db_index=True,
        help_text="Record number of the line this one was made from, on the earlier document")

    # Common JSON fields (do NOT redeclare action/flow/source here; provided by BaseModel mixins)
    item = models.JSONField(default=dict, blank=True, null=True,
        help_text="The item as it reads on this line: its number, description and unit")
    quantity = models.JSONField(default=dict, blank=True, null=True,
        help_text="How many: the quantity on this document, what is left to fill, and what was canceled")
    cost = models.JSONField(default=dict, blank=True, null=True,
        help_text="What one unit costs the company, with any discount and extra charges")
    commission = models.JSONField(default=dict, blank=True, null=True,
        help_text="Commission on this line: who earns it and how much. WebClerk works it out on save")
    tax = models.JSONField(default=dict, blank=True, null=True,
        help_text="Tax typed on this line. Empty uses the document's rate")
    physical = models.JSONField(default=dict, blank=True, null=True,
        help_text="Weight, size and warehouse of the goods on this line")
    # Results of the line math, written only by the totals engine
    # (totals_compute.compute_totals). The header's totals.X = Σ line totals.X.
    totals = models.JSONField(default=dict, blank=True, null=True,
        help_text="What the line adds up to: amount, discount, tax, shipping, cost and total. WebClerk works it out")

    class Meta:
        abstract = True
        indexes = [
            # Let Django auto-name; applies per concrete model that defines 'parent'
            models.Index(fields=["parent"]),
        ]

    JSON_DEFAULT_FACTORIES: Dict[str, Callable[[], Dict[str, Any]]] = {
        "item": default_item,
        "cost": default_cost,
        "tax": default_tax,
        "physical": default_physical,
        # metadata/refs/prefs live on BaseModel; still safe to seed here
        "metadata": default_metadata,
        "refs": default_refs,
        "prefs": default_prefs,
    }

    def ensure_json_defaults(self) -> None:
        """Seed missing JSON envelopes and normalize existing ones.

        Called automatically by save(). Ensures every JSON field has a
        well-formed default structure so downstream code (totals rollup,
        transfer services) can safely read keys without existence checks.

        Flow:
          1. Seed missing envelopes from JSON_DEFAULT_FACTORIES
          2. Snapshot submitted quantity for AI audit
          3. Normalize quantity via normalize_quantity_map() — always runs
             (maps legacy keys like 'ordered' → 'staged', fills missing keys,
             fixes nulls, recalculates remaining)
          4. AI audit: compare submitted vs normalized quantity
          5. Normalize cost via normalize_cost_map() — always runs

        BaseSellLineModel overrides this to also normalize price and
        compute extended values.

        See: readmes/topics/transactions/transactions-totals.md §1
        """
        # Step 1: initialize configured JSON clusters from factory defaults
        for field_name, factory in self.JSON_DEFAULT_FACTORIES.items():
            val = getattr(self, field_name, None)
            if not val:
                setattr(self, field_name, factory())

        # Step 2: snapshot submitted quantity before normalization (AI audit)
        submitted_qty = None
        raw_qty = getattr(self, "quantity", None)
        if isinstance(raw_qty, dict) and raw_qty:
            submitted_qty = dict(raw_qty)  # shallow copy

        # Step 3: normalize quantity (maps legacy keys, fills missing, fixes nulls)
        self.quantity = normalize_quantity_map(
            getattr(self, "quantity", None),
            transaction_type=self._meta.model_name,
            children_sum=getattr(self, "_children_sum", None),
            is_new=self._state.adding,
        )

        # A line made from a parent keeps its anchor (Bill, 2026-11-24: "They need an anchor for
        # the original parent value"): staged is what the parent had left when this line was
        # made, and no later save moves it, whatever quantity the payload carries. The person
        # changes active again and again; asked stays.
        loaded = getattr(self, '_loaded', None)
        if (not self._state.adding and self.parent_line_id and loaded
                and loaded.get('parent_line_id') == self.parent_line_id):
            self.quantity['staged'] = loaded['staged']

        # Step 4: AI audit — compare submitted vs normalized quantity
        if submitted_qty:
            try:
                from apps.accounts.services.ai_audit import check_quantity
                check_quantity(self, submitted_qty)
            except Exception:
                pass  # never break save for audit

        # Step 5: normalize cost strictly (fixes nulls, ensures all keys)
        self.cost = normalize_cost_map(getattr(self, "cost", None))

        # Results (amount, discount, tax, cost, margin, total) are not computed here:
        # the totals engine writes them to line.totals (totals_compute.compute_totals).

    # ── the loaded snapshot ─────────────────────────────────────────────────
    # Bill (WC2): "make a collection of the initial line values, then compare any changes
    # before applying to the records." _loaded holds plain values as the line was read
    # (never a reference into a JSON envelope, which callers edit in place), or None when
    # the query deferred one of them. Re-taken after every save and refresh.
    SNAPSHOT_FIELDS = ('item', 'item_fk_id', 'quantity', 'parent_line_id', 'version')

    _saving_fields = None       # the running save's update_fields; None writes every field

    def _take_snapshot(self) -> None:
        # Not while this line is being saved. Post_save receivers run inside save(), and one of
        # them applies a Pending that refreshes the line — re-snapshotting there would replace
        # "before" with "after", and the receivers that follow would see no change at all.
        # (Found 2026-09-22: the parent's remaining stopped following its children.)
        if getattr(self, '_snapshot_held', False):
            return
        loaded = self.__dict__
        if not all(f in loaded for f in self.SNAPSHOT_FIELDS):
            self._loaded = None      # touching a deferred field here would load it
            return
        self._loaded = {**self._held_values(), 'version': loaded['version']}

    def _held_values(self) -> Dict[str, Any]:
        """The item, quantity and parent line this line holds stock by, in plain values, as the
        running save leaves them in the row. Stock moves only when a save writes the line's quantity
        or item (Bill, Q409 and Q410, 2026-12-19): a save that names its fields still recomputes
        quantity in memory, and what it does not write stays as it was loaded. Posting the
        recomputed figure moved on_po for a quantity the row never took, at every such save."""
        quantity = self.quantity if isinstance(self.quantity, dict) else {}
        remaining = quantity.get('remaining')
        held = {
            'item_id': line_item_id(self),
            'active': float(quantity.get('active') or 0),
            'remaining': None if remaining is None else float(remaining),
            # A count line's book (plan §16a.2): its variance is active − staged.
            'staged': float(quantity.get('staged') or 0),
            'parent_line_id': self.parent_line_id,
        }
        if self._saving_fields is None:
            return held
        was = getattr(self, '_loaded', None) or {
            'item_id': None, 'active': 0.0, 'remaining': None, 'staged': 0.0, 'parent_line_id': None}
        for keys, fields in ((('active', 'remaining', 'staged'), {'quantity'}),
                             (('item_id',), {'item', 'item_fk', 'item_fk_id'}),
                             (('parent_line_id',), {'parent_line_id'})):
            if self._saving_fields.isdisjoint(fields):
                held.update({k: was[k] for k in keys})
        return held

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        instance._take_snapshot()
        return instance

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self._take_snapshot()

    # The person on our side assigned to this line — the picker, the technician, the buyer (Bill,
    # 2026-09-23). Named as Actions name theirs (assigned_to) — not contact_id, which on a
    # transaction is the customer's person. A contact id, a value not a foreign key, on every
    # line type. Unlike the
    # party ids it is an assignment: chosen and editable within the role's edit list.
    assigned_to_id = models.BigIntegerField(null=True, blank=True, db_index=True,
                                            help_text="Record number of the person on our side who looks after this line")

    #: Party ids copied from the header onto the line; set by the sell and purchase bases.
    HEADER_PARTY_FIELDS: tuple = ()

    def _stamp_parties(self) -> tuple:
        """Copy HEADER_PARTY_FIELDS from the header onto this line (Bill, 2026-09-23: users can
        search and report customers by item and items by customer). Returns the fields set."""
        if not self.HEADER_PARTY_FIELDS:
            return ()
        try:
            parent = self.parent
        except Exception:  # noqa: BLE001 — a line with no header yet has nothing to copy
            parent = None
        if parent is None:
            return ()
        for field in self.HEADER_PARTY_FIELDS:
            setattr(self, field, getattr(parent, field, None))
        return self.HEADER_PARTY_FIELDS

    def _take_document_level(self) -> None:
        """A new line is as visible as its document (Bill, 2026-09-23: a new record starts where
        its creator can see it), or stricter when its maker named a level. The column default, 0,
        names nothing. Every way a line is made comes here; document_level has the rest."""
        if self.parent_id_value is None:      # with no document the insert refuses it
            return
        level = self.parent.security_level
        self.security_level = stricter(self.security_level, level) if self.security_level else level

    def save(self, *args, **kwargs):
        """Save with JSON normalization and auto line_number assignment.

        1. parent_line_id is taken from refs.source when a child line is created.
        2. ensure_json_defaults() seeds/normalizes all JSON envelopes; a parent-type
           line passes its children's active sum so remaining is computed here.
        3. If line_number is still 0 and a parent header exists,
           auto-assign from parent.line_increment and bump increment.
        """
        from apps.transactions.services import line_parent

        self._assert_not_fixed()
        self._assert_parent_not_journalized()

        if self._state.adding and self.parent_line_id is None:
            self.parent_line_id = line_parent.parent_line_id_from_refs(self)
        if self._state.adding:
            self._take_document_level()
            line_parent.prorate_flat_discount(self)

        self._children_sum = line_parent.children_active_sum(self)
        assert_discount_percent(self)
        assert_commission_names_a_rep(self)
        self.ensure_json_defaults()
        status_changed = line_parent.apply_transferred_status(self)

        update_fields = kwargs.get('update_fields')
        if status_changed and update_fields is not None and 'status' not in update_fields:
            kwargs['update_fields'] = list(update_fields) + ['status']

        # Party ids are the header's, copied onto the line — derived, never entered.
        stamped = self._stamp_parties()
        if stamped and kwargs.get('update_fields') is not None:
            kwargs['update_fields'] = list(set(kwargs['update_fields']) | set(stamped))

        # Auto-assign line_number from parent header's line_increment
        if self.line_number == 0:
            try:
                parent = self.parent
                if parent is not None and hasattr(parent, 'line_increment'):
                    self.line_number = parent.line_increment
                    parent.line_increment = (parent.line_increment or 10) + 10
                    parent.save(update_fields=['line_increment'])
            except Exception:
                pass  # graceful fallback — line_number stays 0

        # The people a line names (readme 109 P6): entries made whole before the save, the
        # contacts' and serials' side written after it.
        from apps.transactions.services import line_contacts
        contacts_before = None
        if line_contacts.document_key(self) is not None:
            if self.pk and not self._state.adding:
                contacts_before = type(self).objects.filter(pk=self.pk).values_list('refs', flat=True).first()
            line_contacts.settle(self, contacts_before)

        # Every post_save receiver reads the same "before". A receiver may save this line again (a
        # discount line clearing its price): the inner save hands the outer one's state back.
        outer = getattr(self, '_snapshot_held', False), self._saving_fields
        fields = kwargs.get('update_fields')
        self._snapshot_held = True
        self._saving_fields = None if fields is None else frozenset(fields)
        try:
            result = super().save(*args, **kwargs)
            line_contacts.link(self, contacts_before)
            self._snapshot_held = outer[0]
            self._take_snapshot()    # after every receiver has read the old one
        finally:
            self._snapshot_held, self._saving_fields = outer
        return result

    def _assert_parent_not_journalized(self) -> None:
        """A journalized document's contributing values are locked on its lines too
        (journal_lock.LINE). Comments and operational fields stay open (Bill, 2026-09-17)."""
        if self._state.adding or self.pk is None:
            return
        # No try/except: a line whose document cannot be read is not saved, as it is not deleted
        # (hard_delete); a fault passed over here would let a journalized document change (L2a-004).
        header = self.parent
        # Read the header's stored mark, not an instance that may carry a pending change (C2-01).
        if header is None or header.pk is None or not type(header).objects.filter(
                pk=header.pk, dt_journaled__gt=0).exists():
            return
        fields = journal_lock.locked_on(type(self), journal_lock.LINE)
        stored = type(self).objects.filter(pk=self.pk).values(*fields).first()
        changed = journal_lock.changed(stored, self, fields) if stored else []
        if changed:
            raise JournalizedLineError(self.pk, changed)

    # ── is_fixed ────────────────────────────────────────────────────────────
    FIXED_RATE_KEYS = ('unit', 'unit_base', 'discount_percent', 'discount_amount')

    def _assert_not_fixed(self) -> None:
        """quantity.is_fixed: the price and cost of this line cannot be changed
        (Bill, 2026-09-17). Quantity may still move; the rates may not.

        Enforced on the model so every path obeys it — /save, wcapi, manage actions,
        conversions and the admin alike.
        """
        if self._state.adding or self.pk is None:
            return
        quantity = self.quantity if isinstance(self.quantity, dict) else {}
        if not quantity.get('is_fixed'):
            return
        stored = type(self).objects.filter(pk=self.pk).values('price', 'cost').first() \
            if hasattr(self, 'price') else type(self).objects.filter(pk=self.pk).values('cost').first()
        if not stored:
            return
        from apps.core.services.door import Refused
        for envelope in ('price', 'cost'):
            if envelope not in stored:
                continue
            was = stored.get(envelope) or {}
            now = getattr(self, envelope, None) or {}
            changed = [k for k in self.FIXED_RATE_KEYS
                       if k in was or k in now
                       if _num(was.get(k)) != _num(now.get(k))]
            if changed:
                raise Refused(409, 'line_fixed',
                              f"Line {self.line_number or self.pk} is fixed: {envelope}.{', '.join(changed)} cannot be "
                              f"changed. Clear quantity.is_fixed first, or change the quantity instead.",
                              {'line_id': self.pk, 'fields': [f'{envelope}.{k}' for k in changed]})


class JournalizedLineError(Refused, ValueError):
    """An attempt to change a value that feeds a journalized document's totals: a refusal, by
    whatever path it came."""

    def __init__(self, line_id, paths):
        self.paths = list(paths)
        super().__init__(409, 'journalized',
                         f"line {line_id} belongs to a journalized document: {', '.join(self.paths)} "
                         f"cannot change. Correct it with an amending document (a return line or credit, an "
                         f"adjustment invoice, an inventory adjustment (a count workorder)); unjournalizing is a counted command with a "
                         f"reason. Comments, cash and operational fields are not locked.", {'fields': self.paths})


def _num(value) -> float:
    try:
        return round(float(value or 0), 6)
    except (TypeError, ValueError):
        return 0.0


class BaseSellLineModel(BaseLineCore):
    """Sell-side line base for Quote, Order, Invoice.

    Adds the ``price`` JSON envelope: inputs only (unit, discount_percent, a flat
    discount_amount, precision). The results — the discounted unit, amount,
    discount, tax, cost, margin, total — are written to line.totals by the totals
    engine (totals_compute.compute_totals). One source of truth.
    """
    price = models.JSONField(default=dict, blank=True, null=True,
        help_text="Selling price of one unit, with any discount on the line")
    # The header's customer and the rep who made the sale, on every line, so customers-by-item
    # and items-by-customer are one-table questions (Bill, 2026-09-23). Values, not foreign keys,
    # like the header's rep_id; stamped from the header on every save and cascaded when the
    # header changes — never entered. The rep is the seller's, kept with the sale.
    customer_id = models.BigIntegerField(null=True, blank=True, db_index=True,
                                         help_text="Record number of the customer. WebClerk copies it from the document")
    rep_id = models.BigIntegerField(null=True, blank=True, db_index=True,
                                    help_text="Record number of the rep who gets credit for the sale. WebClerk copies it from the document")

    HEADER_PARTY_FIELDS = ('customer_id', 'rep_id')

    class Meta(BaseLineCore.Meta):
        abstract = True

    JSON_DEFAULT_FACTORIES = dict(BaseLineCore.JSON_DEFAULT_FACTORIES, price=default_price)

    def ensure_json_defaults(self) -> None:
        """Extends BaseLineCore: also normalizes price."""
        super().ensure_json_defaults()
        self.price = normalize_price_map(getattr(self, "price", None))


class BaseExecLineModel(BaseLineCore):
    """Exec-side line base for Purchase, WorkOrder, Receipt.

    No price envelope — exec lines track cost only. A line's amounts are computed with its
    document by compute_totals (services/pricing/totals_compute.py), nowhere else.

    See: readmes/topics/transactions/transactions-totals.md §1
    """
    class Meta(BaseLineCore.Meta):
        abstract = True

