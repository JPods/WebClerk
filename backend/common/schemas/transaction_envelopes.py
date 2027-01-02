"""
Pydantic schemas for transaction business envelopes — the P in PJPV.

These schemas are the authoritative contract for the business JSON fields
that drive all computation: totals, finance, line price, line cost, line
quantity, and line physical. They provide:

  1. Typing     — Decimal/float/int/bool/str with explicit types
  2. Formatting  — json_schema_extra carries widget, precision, readonly
  3. Labels     — Field(title=) is the authoritative label
  4. Values     — defaults match the Python factory functions exactly
  5. Validation — ge/le/etc. catch bad data at save time

Architecture (established 2026-08-23):
  - These schemas are companions to the default_*() factory functions in
    base_transaction_model.py and base_line_model.py.
  - The totals engine (services/totals.py) validates its output against
    TransactionTotals before persisting.
  - field_behaviors.py LEAF_BEHAVIORS should be generated FROM these
    schemas, not maintained independently.

See: readmes/topics/architecture/pjpv-architecture.md
"""
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


# ═══════════════════════════════════════════════════════════════════════
# Transaction Header Envelopes
# ═══════════════════════════════════════════════════════════════════════

class LineContact(BaseModel):
    """A person associated with what a line sold, who is neither the document's counterparty
    nor one of its address blocks (readme 109 P6; Bill, 2026-11-12: a furniture store buys a
    warranty for one of its customers — that customer is the line's warranty-holder).

    ``role`` is on the list each installation edits (the contact definition's
    ``selectlists.transaction_role``). ``contact_id`` is the pointer; the rest is what the
    contact read when the line was saved, named as the contact names it.
    """
    model_config = ConfigDict(extra='forbid')
    role: str = Field("", title="Role", description="What this person is to the line, such as the buyer or the person who requested it.",
                      json_schema_extra={'widget': 'select'})
    contact_id: Optional[int] = Field(
        None, title="Contact", description="Record number of the contact.",
        json_schema_extra={'widget': 'lookup', 'model': 'contact'})
    display_name: str = Field("", title="Name", description="The person's name as shown on the line.",
        json_schema_extra={'widget': 'text'})
    company: str = Field("", title="Company", description="The company the person is with.",
        json_schema_extra={'widget': 'text'})
    email: str = Field("", title="Email", description="The person's email address.",
        json_schema_extra={'widget': 'text'})
    phone: str = Field("", title="Phone", description="The person's phone number.",
        json_schema_extra={'widget': 'text'})


class TransactionParty(BaseModel):
    """Who a document's counterparty is — identity only (readme 109 P4, Bill 2026-11-12).

    Their contact details (attention, address, phone, email) have one home: the document's
    party block (``addresses/emails/phones.<role>``; the role is in
    common/schemas/aspects.DOCUMENT_PARTIES — bill_to on a sale, vendor on a purchase).
    """
    id: Optional[int] = Field(
        None, title="Org ID", description="Record number of the customer or vendor the document is with.",
        json_schema_extra={'widget': 'lookup', 'model': 'orgbase'})
    ida: str = Field("", title="Org Code", description="The customer's or vendor's account code, the one people read and type.",
                     json_schema_extra={'widget': 'text'})
    name: str = Field("", title="Company", description="The customer's or vendor's company name, copied onto the document when it is saved.",
                      json_schema_extra={'widget': 'text'})
    is_individual: bool = Field(False, title="Individual",
                                description="Yes when the customer or vendor is a person, not a company.",
                                json_schema_extra={'widget': 'boolean'})

    class Config:
        extra = "forbid"


class TransactionCompany(BaseModel):
    """Counterparty snapshot with contact details — Cash only (a payment carries no party
    blocks). A document header's ``company`` is TransactionParty.

    Built from Contact (the person) + OrgBase (the company).
    One contact = all roles (bill_to, ship_to, buy_from) until explicitly split.
    All communication fields resolve through the Contact's FK pointers
    (BigIntegerField → Address, Phone, Email, Domain records).

    Population chain:
      Transaction.contact_id → Contact (person on this document)
        fallback: Transaction.customer/vendor → OrgBase.contact_id → Contact
      Contact provides: attention, full_address, phone, email, domain
      OrgBase provides: id, ida, name (company name)
    """
    id: Optional[int] = Field(
        None, title="Org ID",
        description="Record number of the customer or vendor.",
        json_schema_extra={'widget': 'lookup', 'model': 'orgbase'},
    )
    ida: str = Field(
        "", title="Org Code",
        description="The customer's or vendor's account code, the one people read and type.",
        json_schema_extra={'widget': 'text'},
    )
    name: str = Field(
        "", title="Company",
        description="The customer's or vendor's company name, copied from their record.",
        json_schema_extra={'widget': 'text'},
    )
    contact_id: Optional[int] = Field(
        None, title="Contact ID",
        description="Record number of the contact the details below came from.",
        json_schema_extra={'widget': 'lookup', 'model': 'contact'},
    )
    attention: str = Field(
        "", title="Attention",
        description="Name of the contact person, copied from the contact.",
        json_schema_extra={'widget': 'text'},
    )
    full_address: str = Field(
        "", title="Address",
        description="The contact's address, written out in full.",
        json_schema_extra={'widget': 'textarea'},
    )
    phone: str = Field(
        "", title="Phone",
        description="The contact's phone number.",
        json_schema_extra={'widget': 'phone'},
    )
    email: str = Field(
        "", title="Email",
        description="The contact's email address.",
        json_schema_extra={'widget': 'email'},
    )
    domain: str = Field(
        "", title="Domain",
        description="The contact's web address.",
        json_schema_extra={'widget': 'text'},
    )
    is_individual: bool = Field(
        False, title="Individual",
        description="Yes when the customer or vendor is a person, not a company.",
        json_schema_extra={'widget': 'boolean'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


class TransactionTotals(BaseModel):
    """Header totals — computed by services/totals.py, never by React.

    This is the most critical PJPV schema. Every value here is computed
    by exactly one engine (recalculate_totals or update_received).
    React reads via path resolution: data?.totals?.total
    Shadow fields (header.total, header.balance) are query indexes only.
    A credit memo is an invoice with negative totals.
    """
    amount: float = Field(
        0.0,
        title="Amount",
        description="Goods after discounts, before tax, shipping and other charges. The sum of the lines.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    discount: float = Field(
        0.0,
        title="Discount",
        description="All discounts given, on the lines and on the whole document. The sum of the lines.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    taxable: float = Field(
        0.0,
        title="Taxable",
        description="The part of the document that was taxed: lines with a tax rate above 0, and shipping where it is taxed.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    tax: float = Field(
        0.0,
        title="Tax",
        description="Sales tax on the lines and on taxed shipping. The sum of the lines.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    shipping: float = Field(
        0.0,
        title="Shipping",
        description="Shipping and handling charged. The sum of the lines, including each line's share of a document charge.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    other: float = Field(
        0.0,
        title="Other",
        description="Charges that are not goods, tax or shipping, such as duty on a receipt. The sum of the lines.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    finance_charge: float = Field(
        0.0,
        title="Finance Charge",
        description="Interest charged on past-due balances. The sum of the finance-charge lines.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    total: float = Field(
        0.0,
        title="Total",
        description="What the document comes to: amount + tax + shipping + other + finance charge.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    cost: float = Field(
        0.0,
        title="Cost",
        description="What the goods cost the company. The sum of the lines.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    margin: float = Field(
        0.0,
        title="Margin",
        description="Amount less cost: what is earned on the goods before tax and shipping. 0 on a purchase or receipt.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    margin_pc: float = Field(
        0.0,
        title="Margin %",
        description="Margin as a percent of amount: 25 is 25%.",
        json_schema_extra={'widget': 'number', 'precision': 1, 'readonly': True},
    )
    received: float = Field(
        0.0,
        title="Received",
        description="Cash applied to this document so far. Negative on a settled credit memo. WebClerk works it out from the cash.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    adjusted: float = Field(
        0.0, title="Adjusted",
        description="Settled without money: write-offs, small balances, settlement discounts and exchange differences.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    balance: float = Field(
        0.0,
        title="Balance",
        description="Still owed: total less received (paid, on a receipt) less adjusted. WebClerk keeps it current.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    cash_state: str = Field(
        '',
        title="Cash State",
        description="Where payment stands: open, partial, paid, credit or over. WebClerk sets it on invoices and receipts only.",
        json_schema_extra={'widget': 'text', 'readonly': True},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    # ── AP leaves — a receipt is a transaction too (Bill, 2026-09-19) ──
    # Landed costs spread over the lines; 'paid' is AP's 'received'.
    freight: float = Field(
        0.0, title="Freight", description="Receipt only: freight charged on the delivery, the sum of what the lines carry of it.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    duty: float = Field(
        0.0, title="Duty", description="Receipt only: duties and tariffs, the sum of what the lines carry of them.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    handling: float = Field(
        0.0, title="Handling", description="Receipt only: handling and insurance, the sum of what the lines carry of them.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    vat: float = Field(
        0.0, title="VAT", description="Receipt only: VAT, the sum of what the lines carry of it.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    paid: float = Field(
        0.0, title="Paid", description="Receipt only: cash paid to the vendor and applied to this receipt so far.",
        json_schema_extra={'widget': 'currency', 'precision': 2, 'readonly': True},
    )
    unallocated: Optional['LandedShares'] = Field(
        None, title="Unallocated",
        description="Receipt only: the part of each charge that the lines do not carry yet. Anything but 0 posts to that charge's own account.",
        json_schema_extra={'widget': 'json-tree', 'readonly': True},
    )

    class Config:
        extra = "forbid"  # PJPV: unknown keys fail — use custom{} for extensions


class TransactionFinance(BaseModel):
    """Tax configuration and financial metadata on the transaction header."""
    sales_tax_id: int = Field(
        0, title="Sales Tax ID",
        description="The tax area whose tax payable account is used when this document is posted to the ledger.",
        json_schema_extra={'widget': 'lookup', 'model': 'tax_jurisdiction'},
    )
    sales_tax_name: str = Field(
        "", title="Sales Tax Name",
        description="Name of the tax area the sales tax rate came from.",
        json_schema_extra={'widget': 'text'},
    )
    sales_tax_rate: Optional[float] = Field(
        None, title="Sales Tax Rate",
        description="Sales tax rate for the document, a percent: 8.25 is 8.25%. Used on lines with no rate of their own.",
        json_schema_extra={'widget': 'number', 'precision': 6},
    )
    sales_tax: Optional[float] = Field(
        None, title="Sales Tax Amount",
        description="Meant for the sales tax amount. Not filled in: the tax is in totals, tax.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    cost_tax_id: int = Field(
        0, title="Cost Tax ID",
        description="Meant for the tax area of the tax we pay on a purchase. WebClerk does not fill it in.",
        json_schema_extra={'widget': 'lookup', 'model': 'tax_jurisdiction'},
    )
    cost_tax_name: str = Field(
        "", title="Cost Tax Name",
        description="Meant for the name of the tax area of the tax we pay on a purchase. WebClerk does not fill it in.",
        json_schema_extra={'widget': 'text'},
    )
    cost_tax_rate: Optional[float] = Field(
        None, title="Cost Tax Rate", description="Tax area's rate on what we buy, a percent: 8.25 is 8.25%. Kept for reference; the totals do not use it.",
        json_schema_extra={'widget': 'number', 'precision': 6},
    )
    cost_tax: Optional[float] = Field(
        None, title="Cost Tax Amount",
        description="Meant for the amount of tax we pay. Not filled in: the tax is in totals, tax.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    tax_subtotal: Optional[float] = Field(
        None, title="Tax Subtotal",
        description="Meant for the amount the tax is worked from. Not filled in: see totals, taxable.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    tax_pc: Optional[float] = Field(
        None, title="Tax %",
        description="Meant for a tax percent. Not filled in: the rate in use is the sales tax rate.",
        json_schema_extra={'widget': 'number', 'precision': 2},
    )
    collection_expense: Optional[float] = Field(
        None, title="Collection Expense",
        description="Meant for what it cost to collect the money. WebClerk does not fill it in.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    exchange_expense: Optional[float] = Field(
        None, title="Exchange Expense",
        description="Meant for what it cost to change the money into another currency. WebClerk does not fill it in.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    exchange_rate: Optional[float] = Field(
        None, title="Exchange Rate",
        description="Exchange rate for this document's currency, held from when it was made. Empty or 1 means the company's own currency.",
        json_schema_extra={'widget': 'number', 'precision': 6},
    )
    exchange_currency: str = Field(
        "", title="Exchange Currency", description="Three-letter code of the document's currency, such as EUR. Empty means the company's own currency.",
        json_schema_extra={'widget': 'text'},
    )
    dt_exchange: Optional[int] = Field(
        None, title="Exchange Captured", description="When WebClerk took the exchange rate from the company's list, UTC milliseconds. Empty when a person typed the rate.",
        json_schema_extra={'widget': 'date'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


def cost_log_field():
    """The leaf that holds a record's cost log (apps/core/services/cost_log.py): the costs an agent
    set, waiting for a person to check and clear. Absent when there is none, so a list filter on
    the leaf (…__isnull=false) is the records that have entries."""
    return Field(None, title="Cost Log",
                 description="Costs set by an agent, each waiting for a person to check it and clear it. "
                             "Written by the server; a person clears entries, no one adds or edits them.",
                 json_schema_extra={'widget': 'json-tree', 'readonly': True})


class TransactionCost(BaseModel):
    """Header-level cost summary (distinct from line-level LineCost)."""
    line_sum_goods: Optional[float] = Field(
        None, title="Line Sum Goods",
        description="Meant for the cost of the goods on all lines. WebClerk does not fill it in; the document's cost is in totals.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    line_sum_tax: Optional[float] = Field(
        None, title="Line Sum Tax",
        description="Meant for the cost tax on all lines. WebClerk does not fill it in; the document's cost is in totals.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    line_sum_shipping: Optional[float] = Field(
        None, title="Line Sum Shipping",
        description="Meant for the shipping cost on all lines. WebClerk does not fill it in; the document's cost is in totals.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    line_sum_handling: Optional[float] = Field(
        None, title="Line Sum Handling",
        description="Meant for the handling cost on all lines. WebClerk does not fill it in; the document's cost is in totals.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    handling: Optional[float] = Field(
        None, title="Handling",
        description="Meant for a handling cost on the whole document. WebClerk does not fill it in; the document's cost is in totals.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    freight: Optional[float] = Field(
        None, title="Freight",
        description="Meant for a freight cost on the whole document. WebClerk does not fill it in; the document's cost is in totals.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    tax_rate: Optional[float] = Field(
        None, title="Cost Tax Rate", description="Meant for the rate of tax we pay, a percent: 8.25 is 8.25%. The rate in use is under finance.",
        json_schema_extra={'widget': 'number', 'precision': 6},
    )
    tax: Optional[float] = Field(
        None, title="Cost Tax",
        description="Meant for the tax we pay on the whole document. WebClerk does not fill it in; the document's cost is in totals.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    commissions: Optional[float] = Field(
        None, title="Commissions",
        description="Meant for commissions on the whole document. The commission in use is under commission.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    total: Optional[float] = Field(
        None, title="Cost Total",
        description="Meant for the whole cost of the document. WebClerk does not fill it in; the document's cost is in totals.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


class WorkOrderCost(TransactionCost):
    """A work order's cost: the header summary, and the log of the costs an agent set on it or
    on its lines (an agent sets cost in operations, not on a sell document: Q656, Q628)."""
    log: Optional[list] = cost_log_field()


class TransactionTax(BaseModel):
    """Header-level tax configuration — per-line tax is in LineTax.

    Links to tax engine records and carries rate/amount for both sell-side
    and cost-side tax. Dollar amounts here mirror totals.tax and totals.cost_tax
    but this envelope owns the jurisdiction and rate detail.
    """
    sales_rate: Optional[float] = Field(
        None, title="Sales Tax Rate",
        description="A percent: 8.25 is 8.25%, and 1 is 1%",
        json_schema_extra={'widget': 'number', 'precision': 6},
    )
    sales: Optional[float] = Field(
        None, title="Sales Tax",
        description="Computed sales tax amount",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    cost_rate: Optional[float] = Field(
        None, title="Cost Tax Rate", description="A percent",
        json_schema_extra={'widget': 'number', 'precision': 6},
    )
    cost: Optional[float] = Field(
        None, title="Cost Tax",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    shipping: Optional[float] = Field(
        None, title="Tax on Shipping",
        description="Tax applied to shipping charges",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    tax_service_id: int = Field(
        0, title="Tax Service ID",
        description="Link to tax engine records (Avalara, TaxJar, etc.)",
        json_schema_extra={'widget': 'number'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="User-defined extensions — Alice tracks and documents")

    class Config:
        extra = "forbid"


class TransactionCommission(BaseModel):
    """Header-level commission summary — per-line commission is in LineCommission.

    Aggregates commission across all lines. reps[] carries the split when
    multiple reps share a transaction.
    """
    total: float = Field(
        0.0, title="Commission Total",
        description="Commission earned on the document, all reps together. The sum of the lines, worked out on save.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    reps: list = Field(
        default_factory=list, title="Rep Commissions",
        description="Who earns commission on the document: each rep with their rate and share, both percents, and the amount.",
        json_schema_extra={'widget': 'json-tree'},
    )
    basis: str = Field(
        "revenue", title="Basis",
        description="What commission is a percent of: revenue (the amount sold) or margin (amount less cost).",
        json_schema_extra={'widget': 'select'},
    )
    method: str = Field(
        "percentage", title="Method",
        description="Meant for how commission is worked out. WebClerk does not use it: commission is always a percent.",
        json_schema_extra={'widget': 'select'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


class TransactionFlow(BaseModel):
    """Transaction lineage — where this transaction came from and what it spawned.

    source[] tracks parent transactions (e.g., the Order that became this Invoice).
    children[] tracks downstream transactions (e.g., POs created from this Order).
    """
    source: list = Field(
        default_factory=list, title="Source",
        description="The order this document was split from, with its type and record number. Ordinary documents use parent instead.",
        json_schema_extra={'widget': 'json-tree'},
    )
    children: list = Field(
        default_factory=list, title="Children",
        description="Documents split off this one and work orders made for it, each with its type and record number.",
        json_schema_extra={'widget': 'json-tree'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


class TransactionSource(BaseModel):
    """Attribution — how and where this transaction originated.

    campaign_id links to a Project record used as a marketing campaign.
    vendor_id/manufacturer_id track originating supply-side entities.
    """
    campaign_id: int = Field(
        0, title="Campaign",
        description="Meant for the campaign that brought the sale. Not filled in: the campaign's name is in source name.",
        json_schema_extra={'widget': 'lookup', 'model': 'project'},
    )
    campaign_name: str = Field(
        "", title="Campaign Name",
        description="Meant for the campaign's name. Not filled in: see source name.",
        json_schema_extra={'widget': 'text'},
    )
    catalog_id: int = Field(
        0, title="Catalog",
        description="Meant for the catalog the sale came from. WebClerk does not fill it in.",
        json_schema_extra={'widget': 'lookup', 'model': 'catalog'},
    )
    vendor_id: int = Field(
        0, title="Vendor",
        description="Meant for a vendor that sent the sale. WebClerk does not fill it in.",
        json_schema_extra={'widget': 'lookup', 'model': 'orgbase'},
    )
    manufacturer_id: int = Field(
        0, title="Manufacturer",
        description="Meant for a manufacturer that sent the sale. WebClerk does not fill it in.",
        json_schema_extra={'widget': 'lookup', 'model': 'orgbase'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


class TransactionAction(BaseModel):
    """Next-action tracking on the transaction header."""
    action_next: dict = Field(
        default_factory=lambda: {"who": "", "when": 0, "what": ""},
        title="Next Action",
        description="Who needs to do what by when",
        json_schema_extra={'widget': 'json-tree'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="User-defined extensions — Alice tracks and documents")

    class Config:
        extra = "forbid"


# ═══════════════════════════════════════════════════════════════════════
# Line-Level Envelopes
# ═══════════════════════════════════════════════════════════════════════

class LineQuantity(BaseModel):
    """Line quantity envelope — the three canonical keys plus controls.

    quantity.active is the verb of the document:
      quote → proposed, order → ordered, invoice → shipped,
      purchase → purchased, receipt → received, workorder → produced.

    The same three keys carry every document type:
      active    — the quantity this line is acting on
      staged    — allocated FROM parent (mirrors active for standalone)
      remaining — available FOR children = active - sum(children.active)
    """
    staged: float = Field(
        0.0, title="Qty Staged",
        description="What was left to fill on the earlier document's line when this line was made from it. Equals active on a line entered by itself.",
        json_schema_extra={'widget': 'number'},
    )
    active: float = Field(
        0.0, title="Qty Active",
        description="The quantity this line is for: ordered on an order, invoiced on an invoice, purchased on a purchase.",
        json_schema_extra={'widget': 'number'},
    )
    remaining: float = Field(
        0.0, title="Qty Remaining",
        description="Still to be filled: active less what later documents took. Negative when more was taken, 0 when the line is complete.",
        json_schema_extra={'widget': 'number'},
    )
    is_fixed: bool = Field(
        False, title="Qty Fixed",
        description="Yes locks the line's price, cost and discounts. The quantity can still be changed.",
        json_schema_extra={'widget': 'boolean'},
    )
    is_complete: bool = Field(
        False, title="Qty Complete",
        description="Yes means nothing more will be filled: what was left moves to cancel. Clearing it brings the rest back.",
        json_schema_extra={'widget': 'boolean'},
    )
    precision: int = Field(
        2, ge=0, le=6, title="Qty Precision",
        description="Decimal places used for the quantity.",
        json_schema_extra={'widget': 'number'},
    )
    is_blanket: bool = Field(
        False, title="Blanket",
        description="Marks an order to be filled over time in parts. WebClerk stores it but does not use it.",
        json_schema_extra={'widget': 'boolean'},
    )
    increment: float = Field(
        0.0, ge=0, title="Increment",
        description="Meant for the smallest quantity to release at a time on a blanket order. WebClerk stores it but does not use it.",
        json_schema_extra={'widget': 'number'},
    )
    cancel: float = Field(
        0.0, title="Qty Canceled",
        description="Quantity ordered that will never be filled, taken off when the line was completed. Present only when above 0.",
        json_schema_extra={'widget': 'number'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


class LinePrice(BaseModel):
    """Line price envelope — sell-side lines only (quote, order, invoice).

    Extended is computed by recalculate_line():
      inputs only; results are in line totals (LineTotals)
    """
    unit: float = Field(
        0.0, ge=0, title="Unit Price",
        description="Selling price of one unit before the line's discount.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    unit_base: float = Field(
        0.0, ge=0, title="Base Price",
        description="The price of one unit before discounts, as it was when the line was made.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    discount_percent: float = Field(
        0.0, ge=0, le=100, title="Disc %",
        description="Discount on this line, a percent: 10 is 10%. If a money discount is given too, the larger one is used.",
        json_schema_extra={'widget': 'number', 'precision': 2},
    )
    discount_amount: float = Field(
        0.0, title="Disc Amt",
        description="Discount in money for the whole line, not for each unit. If a percent is given too, the larger one is used.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    is_fixed: bool = Field(
        False, title="Price Fixed",
        description="Yes keeps this price when the customer or price level of the document changes.",
        json_schema_extra={'widget': 'boolean'},
    )
    precision: int = Field(
        2, ge=0, le=6, title="Price Precision",
        description="Decimal places used for the unit price after discount.",
        json_schema_extra={'widget': 'number'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


LANDED_COMPONENTS = ('freight', 'duty', 'handling', 'vat')
LandedBasis = Literal['value', 'weight', 'quantity', 'manual']


class LandedMethod(BaseModel):
    """How each of a receipt's landed costs spreads over its lines (Bill, 2026-09-21).

    value    — by the line's amount (qty × discounted unit cost); the default
    weight   — by qty × the line's unit weight; a line with no weight sends the whole
               component back to value, and the decision says so
    quantity — by qty received
    manual   — the spread command leaves it alone: the person types each line's share
               (Bill, 2026-11-26: users will want variations)
    """
    freight: LandedBasis = Field('value', title="Freight By", description="How freight is divided over the receipt's lines: value, weight, quantity or manual.",
        json_schema_extra={'widget': 'text'})
    duty: LandedBasis = Field('value', title="Duty By", description="How duty is divided over the receipt's lines: value, weight, quantity or manual.",
        json_schema_extra={'widget': 'text'})
    handling: LandedBasis = Field('value', title="Handling By", description="How handling is divided over the receipt's lines: value, weight, quantity or manual.",
        json_schema_extra={'widget': 'text'})
    vat: LandedBasis = Field('value', title="VAT By", description="How VAT is divided over the receipt's lines: value, weight, quantity or manual.",
        json_schema_extra={'widget': 'text'})

    class Config:
        extra = "forbid"


class LineLanded(BaseModel):
    """A receipt line's share of each of its receipt's charges: a value the user owns (Bill,
    2026-11-25). The receipt's spread command writes it by each charge's basis; a person may type
    over it, and that changes this line only. What the lines do not carry is the receipt's
    totals.unallocated."""
    freight: float = Field(0.0, ge=0, title="Freight",
        description="This line's share of the receipt's freight.",
        json_schema_extra={'widget': 'currency', 'precision': 2})
    duty: float = Field(0.0, ge=0, title="Duty",
        description="This line's share of the receipt's duties and tariffs.",
        json_schema_extra={'widget': 'currency', 'precision': 2})
    handling: float = Field(0.0, ge=0, title="Handling",
        description="This line's share of the receipt's handling and insurance.",
        json_schema_extra={'widget': 'currency', 'precision': 2})
    vat: float = Field(0.0, ge=0, title="VAT",
        description="This line's share of the receipt's VAT.",
        json_schema_extra={'widget': 'currency', 'precision': 2})

    class Config:
        extra = "forbid"


class LineCost(BaseModel):
    """Line cost envelope — all lines (sell-side and exec-side).

    Extended is computed by recalculate_line():
      inputs only; results are in line totals (LineTotals)
    """
    unit: float = Field(
        0.0, ge=0, title="Unit Cost",
        description="What one unit costs the company, before the line's cost discount.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    unit_base: float = Field(
        0.0, ge=0, title="Base Cost",
        description="The cost of one unit before discounts, as it was when the line was made.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    discount_percent: float = Field(
        0.0, ge=0, le=100, title="Disc %",
        description="Discount on the cost, a percent: 10 is 10%. If a money discount is given too, the larger one is used.",
        json_schema_extra={'widget': 'number', 'precision': 2},
    )
    discount_amount: float = Field(
        0.0, title="Disc Amt",
        description="Discount on the cost in money, for the whole line. If a percent is given too, the larger one is used.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    shipping: float = Field(
        0.0, title="Cost: Shipping",
        description="Shipping charge for this line. It is added to the line's shipping in its totals.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    handling: float = Field(
        0.0, title="Cost: Handling",
        description="Handling charge for this line. It is added to the line's shipping in its totals.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    freight: float = Field(
        0.0, title="Cost: Freight",
        description="Meant for the line's freight cost. WebClerk does not use it in the totals.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    commissions: float = Field(
        0.0, title="Commissions",
        description="Meant for the line's commission cost. WebClerk does not use it: see commission on the line.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    tax_rate: float = Field(
        0.0, ge=0, title="Cost Tax Rate", description="Meant for the rate of tax we pay on this line, a percent. WebClerk does not use it in the totals.",
        json_schema_extra={'widget': 'number', 'precision': 6},
    )
    tax: float = Field(
        0.0, title="Cost: Tax",
        description="Meant for the tax we pay on this line. WebClerk does not use it in the totals.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    is_fixed: bool = Field(
        False, title="Cost Fixed",
        description="Marks the cost as fixed. WebClerk stores it but does not use it; the lock in use is on the quantity.",
        json_schema_extra={'widget': 'boolean'},
    )
    precision: int = Field(
        2, ge=0, le=6, title="Cost Precision",
        description="Decimal places used for the unit cost after discount.",
        json_schema_extra={'widget': 'number'},
    )
    tax_code: str = Field(
        "", title="Tax Code",
        description="EXEMPT, NONTAXABLE or NON-TAXABLE means no tax on this line. Empty means it is taxed as usual.",
        json_schema_extra={'widget': 'text'},
    )
    tax_code_id: int = Field(
        0, title="Tax Code ID",
        description="Record number of a tax code. WebClerk stores it but does not use it.",
        json_schema_extra={'widget': 'lookup', 'model': 'tax_jurisdiction'},
    )
    tax_lookup_id: int = Field(
        0, title="Tax Lookup ID",
        description="Record number of a tax lookup. WebClerk stores it but does not use it.",
        json_schema_extra={'widget': 'number'},
    )
    landed: Optional[LineLanded] = Field(
        None, title="Landed",
        description="Receipt lines: this line's share of each of the receipt's charges, divided by WebClerk or typed.",
        json_schema_extra={'widget': 'json-tree'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


class LineTax(BaseModel):
    """Line-level tax envelope — per-line tax overrides and results."""
    sales_rate: Optional[float] = Field(
        None, title="Sales Tax Rate",
        description="Sales tax rate typed on this line, a percent: 8.25 is 8.25%. Empty uses the document's rate.",
        json_schema_extra={'widget': 'number', 'precision': 6},
    )
    rate_source: Optional[str] = Field(
        None, title="Rate Source",
        description="Reads line when the sales tax rate was typed on this line. The rate used is in the line's totals.",
        json_schema_extra={'widget': 'text'},
    )
    cost_rate: Optional[float] = Field(
        None, title="Cost Tax Rate", description="Meant for the rate of tax we pay on this line, a percent. WebClerk does not use it in the totals.",
        json_schema_extra={'widget': 'number', 'precision': 6},
    )
    cost: Optional[float] = Field(
        None, title="Cost Tax",
        description="Meant for the amount of tax we pay on this line. WebClerk does not use it in the totals.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    shipping: Optional[float] = Field(
        None, title="Tax on Shipping",
        description="Meant for a tax rate on this line's shipping, a percent. WebClerk uses the document's rate instead.",
        json_schema_extra={'widget': 'number', 'precision': 6},
    )
    tax_service_id: int = Field(
        0, title="Tax Service ID",
        description="Record number at an outside tax service. WebClerk stores it but does not use it.",
        json_schema_extra={'widget': 'number'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


def _money(title, description):
    return Field(0.0, title=title, description=description,
                 json_schema_extra={'widget': 'currency', 'precision': 2, 'readonly': True})


class LandedShares(BaseModel):
    """A share of each landed cost: on a line's totals, the line's cost.landed as the totals engine
    read it; on a receipt's totals.unallocated, what the lines do not carry."""
    freight: float = _money("Freight", "Share of the receipt's freight. It counts in shipping.")
    duty: float = _money("Duty", "Share of the receipt's duties and tariffs. It counts in other.")
    handling: float = _money("Handling", "Share of the receipt's handling and insurance. It counts in other.")
    vat: float = _money("VAT", "Share of the receipt's VAT. It counts in other.")

    class Config:
        extra = "forbid"


# TransactionTotals.unallocated names LandedShares before it is defined. Resolve it now, so the
# leaf walker sees totals.unallocated.<comp> (the paths the stored access sets name), not one
# opaque totals.unallocated.
TransactionTotals.model_rebuild()


class LineTotals(BaseModel):
    """The results of a line's math, written only by the totals engine.

    The header's totals.X is Σ line totals.X for every X (Bill, 2026-09-19).
    The discounted unit comes first; the gap to an exact percentage is a rounding difference.
    """
    discounted_unit: float = Field(0.0, title="Discounted Unit",
        description="Price of one unit after every discount.",
        json_schema_extra={'widget': 'currency', 'precision': 6, 'readonly': True})
    amount: float = _money("Amount", "Quantity times the discounted unit price: the line before tax and shipping.")
    discount: float = _money("Discount", "All discount on this line in money, including its share of a discount on the whole document.")
    taxable: float = _money("Taxable", "The amount this line's tax was worked from. 0 when the line is not taxed.")
    tax_rate: float = Field(0.0, title="Tax Rate", description="The sales tax rate used, a percent: the line's own, or the document's, or 0 when exempt.",
        json_schema_extra={'widget': 'number', 'precision': 6, 'readonly': True})
    rate_source: str = Field('', title="Rate Source", description="Why that tax rate: line, header (the document's), exempt (customer), item-exempt or costs-not-taxed.",
        json_schema_extra={'widget': 'text', 'readonly': True})
    tax: float = _money("Tax", "Tax on the line, including tax on its shipping where shipping is taxed.")
    shipping: float = _money("Shipping", "The line's own shipping and handling, plus its share of the document's shipping.")
    other: float = _money("Other", "The line's share of the document's other charges.")
    finance_charge: float = _money("Finance Charge", "Interest on a past-due balance, when this is a finance-charge line.")
    cost: float = _money("Cost", "Quantity times the unit cost after discount: what the line costs the company.")
    margin: float = _money("Margin", "Amount less cost: what is earned on the line before tax and shipping.")
    total: float = _money("Total", "What the line comes to: amount + tax + shipping + other + finance charge.")
    landed: Optional[LandedShares] = Field(None, title="Landed",
        description="Receipt lines: how much of shipping and other is freight, duty, handling and VAT.",
        json_schema_extra={'widget': 'json-tree', 'readonly': True})

    class Config:
        extra = "allow"


class TransactionAllocations(BaseModel):
    """Document-level inputs the totals engine spreads over the lines — by amount, except
    a receipt's landed costs, which spread by allocations.method per component."""
    discount_percent: float = Field(0.0, title="Discount %",
        description="Discount on the whole document, a percent: 10 is 10%. If a money discount is given too, the larger one is used.",
        json_schema_extra={'widget': 'number', 'precision': 4})
    discount_amount: float = Field(0.0, title="Discount $",
        description="Discount on the whole document in money, divided over the lines by amount.",
        json_schema_extra={'widget': 'currency', 'precision': 2})
    shipping: float = Field(0.0, title="Shipping",
        description="Shipping charge for the whole document, divided over the lines by amount.",
        json_schema_extra={'widget': 'currency', 'precision': 2})
    other: float = Field(0.0, title="Other",
        description="Other charges for the whole document, divided over the lines by amount.",
        json_schema_extra={'widget': 'currency', 'precision': 2})

    # ── Buy side: a receipt's landed costs, spread the same way (Bill, 2026-09-19) ──
    freight: float = Field(0.0, title="Freight",
        description="Receipt only: freight for the whole delivery, to be divided over the lines. It counts in shipping.",
        json_schema_extra={'widget': 'currency', 'precision': 2})
    duty: float = Field(0.0, title="Duty",
        description="Receipt only: duties and tariffs to be divided over the lines. They count in other.",
        json_schema_extra={'widget': 'currency', 'precision': 2})
    handling: float = Field(0.0, title="Handling",
        description="Receipt only: handling and insurance to be divided over the lines. They count in other.",
        json_schema_extra={'widget': 'currency', 'precision': 2})
    vat: float = Field(0.0, title="VAT",
        description="Receipt only: VAT to be divided over the lines. It counts in other.",
        json_schema_extra={'widget': 'currency', 'precision': 2})
    method: LandedMethod = Field(default_factory=LandedMethod, title="Allocation Method",
        description="Receipt only: how each charge is divided over the lines.",
        json_schema_extra={'widget': 'json-tree'})
    spread: dict = Field(default_factory=dict, title="Spread",
        description="Receipt only: for each charge, when it was last divided over the lines, by whom and on what basis. Written by WebClerk.",
        json_schema_extra={'widget': 'json-tree', 'readonly': True})

    class Config:
        extra = "forbid"


class ConsumedLayer(BaseModel):
    """One layer a line's Pending moved: qty taken (+) or put back on the shelf (−)."""
    model_config = ConfigDict(extra='allow')
    layer_id: Optional[int] = Field(
        None, description="Record number of the inventory layer: stock that came in together at one cost.")
    qty: float = Field(0.0, description="Units taken from that layer. Negative means units put back.")
    unit_cost: float = Field(0.0, description="Cost of one unit in that layer.")
    found: Optional[bool] = Field(None, description="Yes when the units were extra stock found in a count.")
    build: Optional[bool] = Field(None, description="Yes when the units were made by a work order.")
    fallback: Optional[str] = Field(
        None, description="Reads avg when returned goods had no record of what they cost, so the item's average cost was used.")


class EventConsumed(BaseModel):
    """What the layers gave for one apply: the line's cost of goods (stock plan §16b)."""
    model_config = ConfigDict(extra='allow')
    layers: list[ConsumedLayer] = Field(default_factory=list,
        description="The inventory layers the units came from or went back to, with the cost of each.")
    cost: float = Field(0.0, description="Cost of all the units that moved.")
    short: float = Field(0.0, description="Units the stock could not supply when this happened.")
    short_settled: float = Field(0.0, description="How many of the units that were short have been supplied since.")
    method: str = Field('', description="Costing method used to choose the layers.")


class LineEvent(BaseModel):
    """One Pending applied to a stock line, appended by the applier — the line's record of what
    happened to it; never written by a request (plan §16c/§16d, workorder plan)."""
    model_config = ConfigDict(extra='allow')
    id: str = Field('', description="Unique code of this entry.")
    kind: str = Field('', description="What happened to the line, such as a shipment, a count or undone.")
    dt: Optional[int] = Field(None, description="When it happened, UTC milliseconds.")
    by: Optional[int | str] = Field(None, description="Who did it: the user's number, or the name of the program.")           # a Contact id, or '<kind>:<source>' for a system actor
    qty: float = Field(
        0.0, description="Change in stock on hand. Negative means units went out, positive means units came in.")
    reason: str = Field('', description="Why the stock was changed, as typed by the person who changed it.")
    book: Optional[float] = Field(
        None, description="Count lines: stock on hand in WebClerk when the count was saved.")
    counted: Optional[float] = Field(None, description="Count lines: units the person counted.")
    variance: Optional[float] = Field(
        None, description="Count lines: counted less book. Negative means units are missing.")
    book_now: Optional[float] = Field(
        None, description="Count lines: stock on hand in WebClerk when the count was put into effect.")
    moved_during_count: Optional[bool] = Field(
        None, description="Yes when stock on hand changed between saving the count and putting it into effect.")
    warehouse_id: Optional[int] = Field(None, description="Record number of the warehouse, when one is named.")
    layer_id: Optional[int] = Field(
        None, description="Record number of the inventory layer that was counted, when one is named.")
    unit_cost: Optional[float] = Field(None, description="Work order build: cost of one unit made.")
    parts_cost: Optional[float] = Field(
        None, description="Work order build: cost of everything used to make the units.")
    cost: Optional[float] = Field(None, description="Cost of labor undone on a work order, which moves no stock.")
    consumed: Optional[EventConsumed] = Field(
        None, description="Which stock the units came from or went back to, and what it cost.")


class LinePhysical(BaseModel):
    """Physical attributes for a line item — weight, dimensions, hazmat, and where it is."""
    warehouse_id: Optional[int] = Field(
        None, title="Warehouse",
        description="Warehouse this line's goods leave from or arrive at. WebClerk does not use it yet.",
        json_schema_extra={'widget': 'number'},
    )
    layer_id: Optional[int] = Field(
        None, title="Layer",
        description="On a count line, the inventory layer that was counted.",
        json_schema_extra={'widget': 'number'},
    )
    weight: float = Field(
        0.0, ge=0, title="Weight",
        description="Weight of one unit, a number and its unit. Used to divide freight and to weigh packages; empty uses the item's weight.",
        json_schema_extra={'widget': 'number', 'precision': 2},
    )
    weight_unit: str = Field(
        "lb", title="Weight Unit",
        description="Unit the weight is in, such as lbs or kg. WebClerk does not use it yet.",
        json_schema_extra={'widget': 'text'},
    )
    length: float = Field(
        0.0, ge=0, title="Length",
        description="Length of one unit. WebClerk does not use it yet.",
        json_schema_extra={'widget': 'number', 'precision': 2},
    )
    width: float = Field(
        0.0, ge=0, title="Width",
        description="Width of one unit. WebClerk does not use it yet.",
        json_schema_extra={'widget': 'number', 'precision': 2},
    )
    height: float = Field(
        0.0, ge=0, title="Height",
        description="Height of one unit. WebClerk does not use it yet.",
        json_schema_extra={'widget': 'number', 'precision': 2},
    )
    dimension_unit: str = Field(
        "in", title="Dimension Unit",
        description="Unit the length, width and height are in. WebClerk does not use it yet.",
        json_schema_extra={'widget': 'text'},
    )
    volume: float = Field(
        0.0, ge=0, title="Volume",
        description="Space the goods take up. WebClerk does not use it yet.",
        json_schema_extra={'widget': 'number', 'precision': 2},
    )
    package_count: int = Field(
        0, ge=0, title="Package Count",
        description="Number of packages for this line. WebClerk does not use it yet.",
        json_schema_extra={'widget': 'number'},
    )
    is_hazmat: bool = Field(
        False, title="Hazmat",
        description="Yes when the goods are hazardous to ship. WebClerk does not use it yet.",
        json_schema_extra={'widget': 'boolean'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


# ═══════════════════════════════════════════════════════════════════════
# Line Item & Commission Envelopes
# ═══════════════════════════════════════════════════════════════════════

class LineItem(BaseModel):
    """Denormalized item snapshot on a transaction line.

    Captures item identity at time of transaction. The item_fk FK is the
    source of truth for the relationship; this JSON carries display data
    for fast reads without joining.
    """
    item_id: Optional[int] = Field(
        None, title="Item ID",
        description="Record number of the item on this line.",
        json_schema_extra={'widget': 'lookup', 'model': 'item'},
    )
    ida_item: str = Field(
        "", title="Item Code",
        description="The item number. WebClerk copies it from the item.",
        json_schema_extra={'widget': 'text'},
    )
    uuid_item: str = Field(
        "", title="Item UUID",
        description="The item's permanent unique code. WebClerk copies it from the item.",
        json_schema_extra={'widget': 'readonly'},
    )
    description: str = Field(
        "", title="Description",
        description="What the customer or vendor reads for this line. Copied from the item and can be changed here.",
        json_schema_extra={'widget': 'text'},
    )
    description_text: str = Field(
        "", title="Description Text",
        description="The description as plain text, without formatting.",
        json_schema_extra={'widget': 'textarea'},
    )
    time_lead: Optional[float] = Field(
        None, title="Lead Time",
        description="Lead time in days.",
        json_schema_extra={'widget': 'number'},
    )
    addresses: list = Field(
        default_factory=list, title="Addresses",
        description="Meant for addresses for this line. WebClerk does not fill it in.",
        json_schema_extra={'widget': 'json-tree'},
    )
    unit_measure: str = Field(
        "", title="UOM",
        description="Unit the quantity is in, such as each, box or foot.",
        json_schema_extra={'widget': 'text'},
    )
    sequence: int = Field(
        0, ge=0, title="Sequence",
        description="Order the line is shown in. Starts as the line number and can be changed.",
        json_schema_extra={'widget': 'number'},
    )
    line_number: int = Field(
        0, ge=0, title="Line Number",
        description="An old copy of the line number. The one in use is the line's own line number.",
        json_schema_extra={'widget': 'number'},
    )
    is_active: bool = Field(
        True, title="Active",
        description="Meant to mark the line as in use. WebClerk does not use it.",
        json_schema_extra={'widget': 'boolean'},
    )
    is_archived: bool = Field(
        False, title="Archived",
        description="Meant to mark the line as put away. WebClerk does not use it.",
        json_schema_extra={'widget': 'boolean'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


class LineCommission(BaseModel):
    """Commission envelope on a transaction line — computed by commission.py."""
    total: float = Field(
        0.0, title="Commission Total",
        description="Commission earned on this line, all reps together. Worked out on save.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    reps: list = Field(
        default_factory=list, title="Rep Commissions",
        description="Who earns commission on this line: each rep with their rate and share, both percents, and the amount.",
        json_schema_extra={'widget': 'json-tree'},
    )
    basis: str = Field(
        "revenue", title="Basis",
        description="What commission is a percent of: revenue (the amount sold) or margin (amount less cost).",
        json_schema_extra={'widget': 'text'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


# ═══════════════════════════════════════════════════════════════════════
# Item Master Envelopes
# ═══════════════════════════════════════════════════════════════════════

class PriceQtyBreak(BaseModel):
    """One row in item.price.qty_breaks[] — quantity-based pricing."""
    min_qty: int = Field(
        0, ge=0, title="Min Qty",
        description="Smallest quantity on the line that gets this price.",
        json_schema_extra={'widget': 'number'},
    )
    unit_price: Optional[float] = Field(
        None, ge=0, title="Unit Price",
        description="Price of one unit at this quantity. Used only when it is lower than the customer's usual price.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    variant_item_id: Optional[int] = Field(
        None, title="Variant Item",
        description="Instead of a price, the record number of another item whose list price is used at this quantity.",
        json_schema_extra={'widget': 'lookup', 'model': 'item'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


class CostQtyBreak(BaseModel):
    """One row in item.cost.qty_breaks[] — quantity-based costing."""
    min_qty: int = Field(
        0, ge=0, title="Min Qty",
        description="Smallest quantity to buy to get this cost.",
        json_schema_extra={'widget': 'number'},
    )
    unit_cost: Optional[float] = Field(
        None, ge=0, title="Unit Cost",
        description="Cost of one unit when buying at least that quantity.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


class ItemPrice(BaseModel):
    """Item.price envelope — master pricing for all price levels.

    base is the primary sell price. Level prices (retail, wholesale,
    distributor, sample) are typically percentages of base. qty_breaks
    provide volume-based pricing tiers.
    """
    base: Optional[float] = Field(
        None, title="Base Price",
        description="The item's main selling price. Used as the list price when there is no retail price.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    msrp: Optional[float] = Field(
        None, title="MSRP",
        description="The maker's suggested retail price. WebClerk uses it to check for prices advertised too low.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    retail: Optional[float] = Field(
        None, title="Retail",
        description="Price for customers at the retail level. This is the list price; empty uses the base price.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    wholesale: Optional[float] = Field(
        None, title="Wholesale",
        description="Price for customers at the wholesale level. Typed, not worked out from the base price.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    distributor: Optional[float] = Field(
        None, title="Distributor",
        description="Price for customers at the distributor level. Typed, not worked out from the base price.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    sample: Optional[float] = Field(
        None, title="Sample",
        description="Price for customers at the sample level. Typed, not worked out from the base price.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    qty_breaks: list[PriceQtyBreak] = Field(
        default_factory=list, title="Qty Breaks",
        description="Lower prices for larger quantities, smallest quantity first.",
        json_schema_extra={'widget': 'json-tree'},
    )
    currency: str = Field(
        "USD", title="Currency",
        description="Three-letter code of the currency these prices are in, such as USD.",
        json_schema_extra={'widget': 'text'},
    )
    history: list = Field(
        default_factory=list, title="Price History",
        description="The last 50 changes to the base price. Written by WebClerk.",
        json_schema_extra={'widget': 'json-tree'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


class ItemCost(BaseModel):
    """Item.cost envelope — cost tracking across multiple methods.

    standard is for GL alignment. last is most recent receipt. avg is
    moving average. landed includes freight/duties/overhead. components
    breaks down the landed cost allocation.
    """
    standard: Optional[float] = Field(
        None, title="Standard Cost",
        description="A cost set by a person, used when the company values goods at standard cost or the usual cost is empty.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    last: Optional[float] = Field(
        None, title="Last Cost",
        description="Cost of one unit on the latest receipt. WebClerk updates it.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    avg: Optional[float] = Field(
        None, title="Avg Cost",
        description="Average cost of the units in stock, from what each delivery cost. WebClerk keeps it current.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    landed: Optional[float] = Field(
        None, title="Landed Cost",
        description="Cost of one unit with its share of freight, duty and other charges from the receipt. WebClerk updates it.",
        json_schema_extra={'widget': 'currency', 'precision': 2},
    )
    currency: str = Field(
        "USD", title="Currency",
        description="Three-letter code of the currency these costs are in, such as USD.",
        json_schema_extra={'widget': 'text'},
    )
    components: dict = Field(
        default_factory=dict, title="Cost Components",
        description="For an item made from parts: the cost of its parts, worked out by WebClerk.",
        json_schema_extra={'widget': 'json-tree'},
    )
    qty_breaks: list[CostQtyBreak] = Field(
        default_factory=list, title="Cost Qty Breaks",
        description="Lower costs for larger quantities. WebClerk stores them but does not use them to price a purchase.",
        json_schema_extra={'widget': 'json-tree'},
    )
    history: list = Field(
        default_factory=list, title="Cost History",
        description="The last 50 changes to the standard, last, average and landed cost. Written by WebClerk.",
        json_schema_extra={'widget': 'json-tree'},
    )
    log: Optional[list] = cost_log_field()
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


class ItemCatalogWeb(BaseModel):
    """Web presentation metadata for catalog display."""
    slug: str = Field("", title="URL Slug", description="The item's part of its web address. WebClerk makes it from the name when it is empty.",
        json_schema_extra={'widget': 'text'})
    title: str = Field("", title="Page Title", description="Name shown for the item on the web catalog.",
        json_schema_extra={'widget': 'text'})
    short: str = Field("", title="Short Description", description="Short description shown for the item on the web catalog.",
        json_schema_extra={'widget': 'textarea'})
    seo: dict = Field(default_factory=dict, title="SEO", description="Words for search engines about the item's web page.",
        json_schema_extra={'widget': 'json-tree'})
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


class ItemCatalog(BaseModel):
    """Item.catalog envelope — placement, attributes, web, and flags."""
    categories: list[str] = Field(
        default_factory=list, title="Categories",
        description="Categories the item is in. Catalog prices can be set for a whole category.",
        json_schema_extra={'widget': 'json-tree'},
    )
    attributes: dict = Field(
        default_factory=dict, title="Attributes",
        description="The item's specifications, each a name and a value, such as color: red.",
        json_schema_extra={'widget': 'json-tree'},
    )
    web: ItemCatalogWeb = Field(
        default_factory=ItemCatalogWeb, title="Web",
        description="How the item appears on the web catalog.",
        json_schema_extra={'widget': 'json-tree'},
    )
    flags: dict = Field(
        default_factory=dict, title="Flags",
        description="Yes or no marks for the catalog, such as featured or seasonal.",
        json_schema_extra={'widget': 'json-tree'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="Extra fields your company keeps that have no place of their own. WebClerk stores them but does not use them.")

    class Config:
        extra = "forbid"


# ═══════════════════════════════════════════════════════════════════════
# BOM Envelope
# ═══════════════════════════════════════════════════════════════════════

class BomOperationalData(BaseModel):
    """BillOfMaterial.op_data — lightweight routing and tooling notes.

    Intentionally open-ended (extra=allow). Structure emerges from usage;
    the schema declares the known fields and gives them labels.
    """
    operation: str = Field(
        "", title="Operation",
        description="Manufacturing operation or process step",
        json_schema_extra={'widget': 'text'},
    )
    work_center: str = Field(
        "", title="Work Center",
        description="Work center or machine group",
        json_schema_extra={'widget': 'text'},
    )
    setup_time: Optional[float] = Field(
        None, title="Setup Time",
        description="Setup time in minutes",
        json_schema_extra={'widget': 'number', 'precision': 1},
    )
    run_time: Optional[float] = Field(
        None, title="Run Time",
        description="Run time per unit in minutes",
        json_schema_extra={'widget': 'number', 'precision': 2},
    )
    tooling: str = Field(
        "", title="Tooling",
        description="Tooling requirements or notes",
        json_schema_extra={'widget': 'textarea'},
    )
    notes: str = Field(
        "", title="Notes",
        description="General routing/assembly notes",
        json_schema_extra={'widget': 'textarea'},
    )
    custom: dict = Field(default_factory=dict, title="Custom", description="User-defined extensions — Alice tracks and documents")

    class Config:
        extra = "forbid"


# ═══════════════════════════════════════════════════════════════════════
# Transaction Shipping — logistics envelope (not the dollar amount; that's totals.shipping)
# ═══════════════════════════════════════════════════════════════════════

class ShippingCosts(BaseModel):
    """Cost breakdown for a shipment."""
    freight: float = Field(0.0, ge=0, title="Freight", description="Meant for the carrier's basic charge. WebClerk does not use it; package costs are on the package.", json_schema_extra={'widget': 'currency', 'precision': 2})
    fuel_surcharge: float = Field(0.0, ge=0, title="Fuel Surcharge", description="Meant for the carrier's fuel charge. WebClerk does not use it; package costs are on the package.",
        json_schema_extra={'widget': 'currency', 'precision': 2})
    insurance: float = Field(0.0, ge=0, title="Insurance", description="Meant for the cost of insuring the shipment. WebClerk does not use it; package costs are on the package.",
        json_schema_extra={'widget': 'currency', 'precision': 2})
    handling: float = Field(0.0, ge=0, title="Handling", description="Meant for the cost of packing and handling. WebClerk does not use it; package costs are on the package.",
        json_schema_extra={'widget': 'currency', 'precision': 2})
    estimated: float = Field(0.0, ge=0, title="Estimated", description="Meant for the shipping cost expected before shipping. WebClerk does not use it; package costs are on the package.", json_schema_extra={'widget': 'currency', 'precision': 2})
    actual: float = Field(0.0, ge=0, title="Actual", description="Meant for what the carrier charged us. WebClerk does not use it; package costs are on the package.", json_schema_extra={'widget': 'currency', 'precision': 2})
    customer: float = Field(0.0, ge=0, title="Customer Charge", description="Meant for what the customer pays for shipping. The charge in use is totals, shipping.", json_schema_extra={'widget': 'currency', 'precision': 2})

    class Config:
        extra = 'forbid'


class ShippingWeight(BaseModel):
    """Weight summary for a shipment."""
    gross: float = Field(0.0, ge=0, title="Gross Weight", description="Total weight of the shipment, in the unit below.",
        json_schema_extra={'widget': 'number', 'precision': 1})
    unit: str = Field('lbs', title="Weight Unit", description="Unit the weights are in: lbs, kg, oz or g.",
        json_schema_extra={'widget': 'select'})
    dimensional: float = Field(0.0, ge=0, title="Dimensional Weight", description="Meant for the weight a carrier works out from a package's size. WebClerk does not fill it in.",
        json_schema_extra={'widget': 'number', 'precision': 1})
    billable: float = Field(0.0, ge=0, title="Billable Weight", description="Meant for the weight the carrier charges for. WebClerk does not fill it in.",
        json_schema_extra={'widget': 'number', 'precision': 1})

    class Config:
        extra = 'forbid'


class ShipToSnapshot(BaseModel):
    """The address a shipment actually went to, frozen at ship time.

    Not a copy of addresses.ship_to: that is where the customer wants goods now;
    this is where these goods went. Phone is here because the carrier needs it.
    """
    company: str = Field('', title="Ship To Company", description="Company name on the shipping label.")
    attention: str = Field('', title="Ship To Attention", description="Person the goods are addressed to.")
    full_address: str = Field('', title="Ship To Address", description="Where to ship, written out in full. When filled in, packages use it instead of the ship-to address.",
        json_schema_extra={'widget': 'textarea'})
    phone: str = Field('', title="Ship To Phone", description="Phone number for the delivery.")

    class Config:
        extra = 'forbid'


class TransactionShipping(BaseModel):
    """Shipping logistics on a transaction header — carrier, costs, weight.

    What went in which package is a Package record that names the document (transactions/models/package.py).
    """
    status: str = Field('', title="Status", description="How far shipping has gone: pending, partial, shipped, in-transit, delivered or returned.", json_schema_extra={'widget': 'select'})
    carrier: str = Field('', title="Carrier", description="Who carries the goods, such as UPS or FedEx. New packages start with it.", json_schema_extra={'widget': 'select'})
    carrier_account: str = Field('', title="Carrier Account", description="Carrier account number to bill. WebClerk stores it but does not use it.", json_schema_extra={'widget': 'text'})
    service: str = Field('', title="Service", description="The carrier's service, such as Ground or 2Day. New packages start with it.", json_schema_extra={'widget': 'select'})
    warehouse_id: Optional[int] = Field(None, title="Warehouse", description="Warehouse the goods leave from or return to. WebClerk does not use it yet.", json_schema_extra={'widget': 'number'})
    ship_to: ShipToSnapshot = Field(default_factory=ShipToSnapshot,
        description="Who and where to ship to, when it is not the document's ship-to address.")
    costs: ShippingCosts = Field(default_factory=ShippingCosts,
        description="What shipping costs. WebClerk does not fill it in; package costs are on the package.")
    weight: ShippingWeight = Field(default_factory=ShippingWeight, description="Weight of the shipment.")
    dt_shipped: Optional[int] = Field(None, title="Date Shipped", description="Meant for when the goods shipped, UTC milliseconds. WebClerk records this on each package instead.", json_schema_extra={'widget': 'date'})
    dt_delivered: Optional[int] = Field(None, title="Date Delivered", description="Meant for when the goods were delivered, UTC milliseconds. WebClerk records this on each package instead.", json_schema_extra={'widget': 'date'})
    notes: str = Field('', title="Notes", description="Notes about shipping this document.",
        json_schema_extra={'widget': 'textarea'})

    class Config:
        extra = 'forbid'


# ═══════════════════════════════════════════════════════════════════════
# Schema → LEAF_BEHAVIORS bridge
# ═══════════════════════════════════════════════════════════════════════

# Maps envelope field names to their Pydantic schema classes.
# Used by field_behaviors.py to generate LEAF_BEHAVIORS from schemas
# instead of maintaining a parallel hardcoded dict.
ENVELOPE_SCHEMA_MAP = {
    # Transaction header envelopes
    'company': TransactionCompany,
    'totals': TransactionTotals,
    'allocations': TransactionAllocations,
    'finance': TransactionFinance,
    'header_cost': TransactionCost,
    'header_tax': TransactionTax,
    'header_commission': TransactionCommission,
    'flow': TransactionFlow,
    'source': TransactionSource,
    'actions': TransactionAction,
    'shipping': TransactionShipping,
    # Line-level envelopes
    'quantity': LineQuantity,
    'price': LinePrice,
    'cost': LineCost,
    'tax': LineTax,
    'line_totals': LineTotals,
    'physical': LinePhysical,
    'item': LineItem,
    'commission': LineCommission,
}

# Item master envelopes — separate map because these are on Item, not transactions.
# Not included in ENVELOPE_SCHEMA_MAP to avoid field_behaviors collision
# (Item.price schema differs from line price schema).
ITEM_SCHEMA_MAP = {
    'item_price': ItemPrice,
    'item_cost': ItemCost,
    'item_catalog': ItemCatalog,
}

# The bill of material's own operations. An organization's aspects are in org_aspects.py and aspects.py, and
# comments in envelopes.py: one schema each, and this file held a second (L9-108).
AUXILIARY_SCHEMA_MAP = {
    'bom_op_data': BomOperationalData,
}


def schema_to_leaf_behaviors(schema_cls: type[BaseModel], _prefix: str = '') -> dict:
    """Convert a Pydantic schema to LEAF_BEHAVIORS format.

    Reads Field(title=, json_schema_extra={widget, precision, readonly})
    and produces the dict format that field_behaviors.py expects:
      {field_name: {type, label, precision?, readonly?}}

    A nested schema is a container, not a leaf: its fields appear under their
    dotted path ("costs.freight") and the container itself gets no entry.
    """
    import typing
    behaviors = {}
    for name, field_info in schema_cls.model_fields.items():
        ann = field_info.annotation
        if typing.get_origin(ann) in (typing.Union, getattr(__import__('types'), 'UnionType', None)):
            args = [a for a in typing.get_args(ann) if a is not type(None)]
            ann = args[0] if len(args) == 1 else ann
        if isinstance(ann, type) and issubclass(ann, BaseModel):
            behaviors.update(schema_to_leaf_behaviors(ann, f'{_prefix}{name}.'))
            continue
        extra = field_info.json_schema_extra or {}
        widget = extra.get('widget', 'text')
        entry = {
            'type': widget,
            'label': field_info.title or name,
        }
        if 'precision' in extra:
            entry['precision'] = extra['precision']
        if extra.get('readonly'):
            entry['readonly'] = True
        if field_info.description:
            entry['description'] = field_info.description
        behaviors[f'{_prefix}{name}'] = entry
    return behaviors


def get_all_leaf_behaviors() -> dict:
    """Generate complete LEAF_BEHAVIORS dict from all envelope schemas.

    Returns the same structure as the hardcoded LEAF_BEHAVIORS in
    field_behaviors.py, but derived from Pydantic schemas.
    Includes transaction envelopes, item envelopes, financial leaves,
    and comments.
    """
    result = {}
    for envelope_name, schema_cls in ENVELOPE_SCHEMA_MAP.items():
        result[envelope_name] = schema_to_leaf_behaviors(schema_cls)
    for envelope_name, schema_cls in AUXILIARY_SCHEMA_MAP.items():
        result[envelope_name] = schema_to_leaf_behaviors(schema_cls)
    return result


# ═══════════════════════════════════════════════════════════════════════
# Signoff — approval workflow on transaction config
# ═══════════════════════════════════════════════════════════════════════

class SignoffAssignee(BaseModel):
    """One approver in the signoff workflow."""
    contact_id: int = Field(description="Record number of the person asked to approve.")
    name: str = Field('', description="Name of the person asked to approve.")
    approved: bool = Field(False, description="Meant to show this person approved. Not filled in: see approvals.")
    rejected: bool = Field(False, description="Meant to show this person refused. Not filled in: see approvals.")
    dt_requested: Optional[int] = Field(None, description="When this person was asked to approve.")        # epoch ms
    dt_response: Optional[int] = Field(None, description="When this person answered.")         # epoch ms
    notes: str = Field('', description="Meant for a note from this person. WebClerk does not fill it in.")

    class Config:
        extra = 'forbid'


class SignoffBlockedTransition(BaseModel):
    """The status transition that triggered signoff."""
    from_status: str = Field('', alias='from', description="Status the document is in while it waits.")
    to_status: str = Field('', alias='to', description="Status the document takes once it is approved.")

    class Config:
        extra = 'forbid'
        populate_by_name = True


class TransactionSignoff(BaseModel):
    """Approval workflow stamped on config['signoff'] by validate_status.py.

    Written to Invoice, Order, Quote, Purchase, WorkOrder.
    """
    required: bool = Field(True, description="Yes when the document cannot go on until it is approved.")
    action_id: Optional[int] = Field(None, description="Record number of the action that asks for the approval.")           # linked Action record
    rule_name: str = Field('', description="Name of the approval rule that stopped the document.")
    blocked_transition: SignoffBlockedTransition = Field(
        default_factory=SignoffBlockedTransition,
        description="The change of status that is waiting for approval.",
    )
    assigned_to: list[SignoffAssignee] = Field(default_factory=list, description="The people asked to approve, in order.")
    approvals: list[dict] = Field(default_factory=list, description="The answers so far: who, their answer and when.")
    status: str = Field('pending', description="Where the approval stands: pending, approved or rejected.")                   # pending | approved | rejected

    class Config:
        extra = 'forbid'


# ═══════════════════════════════════════════════════════════════════════
# Shipping — fulfillment structure on transaction header
# ═══════════════════════════════════════════════════════════════════════

