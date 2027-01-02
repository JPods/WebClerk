"""Org aspects — the JSON fields every organisation carries.

Customer, vendor, manufacturer, rep, employee and other orgs share one OrgBase,
so they share these shapes. Each class is the single description of its field:
the default factories in apps/orgs/models/constants.py return
``<Class>().model_dump()``, and the positive view/edit lists may name only the
leaves declared here (apps/core/services/field_leaves.py).

Counters that were open maps (stats, relationship_stats) are declared key by
key. A key that is not declared is not a leaf and cannot be shown to anyone.

Money is float. Counts and day spans are int. dt_* are epoch milliseconds (UTC).
"""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


# ── Financial: common ───────────────────────────────────────────────────

class FinAccount(BaseModel):
    dt_opened: Optional[int] = Field(None,
        description="When the account was opened, in UTC milliseconds. WebClerk does not fill it in.")
    dt_last_activity: Optional[int] = Field(None,
        description="When the account last had any activity, in UTC milliseconds. WebClerk does not fill it in.")
    hold: bool = Field(False,
        description="Marks the account as on hold. A label only: it does not stop an order or an invoice. WebClerk does not fill it in.")
    cod_only: bool = Field(False,
        description="Marks the account as cash on delivery only. A label only: the terms field sets how documents are due. WebClerk does not fill it in.")
    inactive: bool = Field(False,
        description="Marks the account as no longer trading. A label only: is_active is what WebClerk uses. WebClerk does not fill it in.")


class FinRating(BaseModel):
    internal: Optional[str] = Field(None,
        description="Your company's own rating of this account, such as A, B, C or 1 to 10. WebClerk does not fill it in.")       # A/B/C or 1-10, the company's own score
    comments: str = Field('',
        description="Notes on why the account is rated as it is. WebClerk does not fill it in.")
    credit_score: Optional[int] = Field(None,
        description="Credit score from an outside credit agency. WebClerk does not fill it in.")   # external credit score


class FinSettings(BaseModel):
    discount_pct: float = Field(0,
        description="Usual discount for this account, in percent: 5 is 5%. Prices do not use it. WebClerk does not fill it in.")
    tax_exempt: bool = Field(False,
        description="Customer pays no sales tax on any line. Typed by staff; a tax rate typed on a line does not override it.")
    tax_exempt_id: str = Field('',
        description="The customer's sales tax exemption certificate number. Any value here means no sales tax is charged on any line.")
    statement_interval_days: int = Field(30,
        description="Fewest days between two statements sent to this account; 30 to start with. Nothing in WebClerk reads it.")    # min days between statement sends
    notes: str = Field('',
        description="Notes about how this account is handled. WebClerk does not fill it in.")


class FinCommon(BaseModel):
    currency: str = Field('USD',
        description="Currency code the financial panel shows these amounts in, such as USD.")                # ISO 4217
    net_balance: float = Field(0,
        description="What stands between us overall. Customer: above 0, they owe us. Vendor: below 0, we owe them. Set by the system.")               # net ledger balance across every role
    account: FinAccount = Field(default_factory=FinAccount,
        description="Account dates and labels: opened, on hold, cash on delivery only, inactive.")
    rating: FinRating = Field(default_factory=FinRating,
        description="How good a risk this account is: our own rating and an outside credit score.")
    settings: FinSettings = Field(default_factory=FinSettings,
        description="Standing choices for the account, such as sales tax exemption.")


# ── Financial: shared pieces ────────────────────────────────────────────

class Aging(BaseModel):
    future: float = Field(0,
        description="Open balance not due for more than 30 days from now. Set by the system.")
    period_1: float = Field(0,
        description="Open balance 1 to 30 days past due. Set by the system.")                  # 1-30 days
    period_2: float = Field(0,
        description="Open balance 31 to 60 days past due. Set by the system.")                  # 31-60 days
    period_3: float = Field(0,
        description="Open balance more than 60 days past due. Set by the system.")                  # 61-90+ days


class Period(BaseModel):
    mtd: float = Field(0,
        description="Amount so far this calendar month; the month starts at midnight UTC.")
    ytd: float = Field(0,
        description="Amount so far this calendar year; the year starts at midnight UTC.")


class PeriodLifetime(Period):
    last_year: float = Field(0,
        description="Amount for the whole of the previous calendar year.")      # the previous calendar year
    lifetime: float = Field(0,
        description="Amount for all years together.")


class CountValue(BaseModel):
    count: int = Field(0,
        description="How many there are. WebClerk does not fill it in.")
    value: float = Field(0,
        description="What they add up to, in money. WebClerk does not fill it in.")


class DocStats(BaseModel):
    """Issued / canceled / executed for one document kind."""
    issued: CountValue = Field(default_factory=CountValue,
        description="Documents created: how many and what they add up to. WebClerk does not fill it in.")
    canceled: CountValue = Field(default_factory=CountValue,
        description="Documents canceled: how many and what they add up to. WebClerk does not fill it in.")
    executed: CountValue = Field(default_factory=CountValue,
        description="Documents carried through: how many and what they add up to. WebClerk does not fill it in.")


class DocStatsIssuedExecuted(BaseModel):
    issued: CountValue = Field(default_factory=CountValue,
        description="Documents created: how many and what they add up to. WebClerk does not fill it in.")
    executed: CountValue = Field(default_factory=CountValue,
        description="Documents carried through: how many and what they add up to. WebClerk does not fill it in.")


class ComplaintCosts(BaseModel):
    us: float = Field(0,
        description="What complaints have cost our company. WebClerk does not fill it in.")
    partner: float = Field(0,
        description="What complaints have cost the other party, the customer or vendor. WebClerk does not fill it in.")
    rep: float = Field(0,
        description="What complaints have cost the sales rep. WebClerk does not fill it in.")


class Complaints(BaseModel):
    our_fault: int = Field(0,
        description="Number of complaints where we were at fault. WebClerk does not fill it in.")
    their_fault: int = Field(0,
        description="Number of complaints where they were at fault. On a vendor it lowers the quality score. WebClerk does not fill it in.")
    unresolved: int = Field(0,
        description="Number of complaints still open. On a vendor it lowers the quality score. WebClerk does not fill it in.")
    costs: ComplaintCosts = Field(default_factory=ComplaintCosts,
        description="What complaints have cost, by who paid. WebClerk does not fill it in.")


class StingsReceived(BaseModel):
    count: int = Field(0,
        description="Number of fines charged to us for our errors. WebClerk does not fill it in.")
    value: float = Field(0,
        description="Total of the fines charged to us. WebClerk does not fill it in.")
    paid: float = Field(0,
        description="How much of the fines charged to us we have paid. WebClerk does not fill it in.")
    pending: float = Field(0,
        description="How much of the fines charged to us is still unpaid. WebClerk does not fill it in.")


class StingsIssued(BaseModel):
    count: int = Field(0,
        description="Number of fines we charged them for their errors. WebClerk does not fill it in.")
    value: float = Field(0,
        description="Total of the fines we charged them. WebClerk does not fill it in.")
    collected: float = Field(0,
        description="How much of the fines we charged them they have paid. WebClerk does not fill it in.")
    pending: float = Field(0,
        description="How much of the fines we charged them is still unpaid. WebClerk does not fill it in.")


class StingsByCategory(BaseModel):
    shipping: CountValue = Field(default_factory=CountValue,
        description="Fines for shipping errors. WebClerk does not fill it in.")
    billing: CountValue = Field(default_factory=CountValue,
        description="Fines for billing errors. WebClerk does not fill it in.")
    quality: CountValue = Field(default_factory=CountValue,
        description="Fines for poor quality. WebClerk does not fill it in.")
    service: CountValue = Field(default_factory=CountValue,
        description="Fines for poor service. WebClerk does not fill it in.")
    other: CountValue = Field(default_factory=CountValue,
        description="Fines for any other kind of error. WebClerk does not fill it in.")


class SmallStings(BaseModel):
    received: StingsReceived = Field(default_factory=StingsReceived,
        description="Fines charged to us for our errors. WebClerk does not fill it in.")
    issued: StingsIssued = Field(default_factory=StingsIssued,
        description="Fines we charged them for their errors. WebClerk does not fill it in.")
    by_category: StingsByCategory = Field(default_factory=StingsByCategory,
        description="The same fines split by the kind of error. WebClerk does not fill it in.")


# ── Financial: customer (what they owe us) ──────────────────────────────

class CustCredit(BaseModel):
    limit: float = Field(0,
        description="The most the customer may owe, typed by staff; 0 means no limit. Going over it gives a warning and does not stop the sale.")
    high: float = Field(0,
        description="The highest balance due this customer has reached. Set by the system.")                      # historical high balance
    available: float = Field(0,
        description="Credit left: the limit less the balance due, never below 0. Set by the system when there is a limit.")
    used: float = Field(0,
        description="Credit in use: the balance due now. Set by the system when there is a limit.")


class CustBalances(BaseModel):
    due: float = Field(0,
        description="Everything the customer owes on open invoices, past due or not. Set by the system.")
    current: float = Field(0,
        description="The part of the balance due that is not past due yet. Set by the system.")                   # not past due, including aging.future
    open_orders: float = Field(0,
        description="What is left to invoice on the customer's open orders. Set by the system.")
    total_exposure: float = Field(0,
        description="Balance due plus open orders, less cash received and not yet applied. Set by the system.")            # due + open_orders - deposits.unapplied


class CustCash(BaseModel):
    days_avg_paid: int = Field(0,
        description="Average days from the due date to full payment: 5 is five days late, -5 is five days early. Set by the system.")
    invoices_settled: int = Field(0,
        description="Number of paid invoices behind the average days paid. Set by the system.")            # invoices in the days_avg_paid mean
    days_pay: int = Field(0,
        description="Payment terms in days, as the financial panel shows them. The terms field is what sets due dates. WebClerk does not fill it in.")
    dt_last_cash: Optional[int] = Field(None,
        description="When the customer last paid us, in UTC milliseconds. WebClerk does not fill it in.")
    last_cash_amount: float = Field(0,
        description="Amount of the customer's last payment. WebClerk does not fill it in.")


class CustSales(PeriodLifetime):
    dt_last_sale: Optional[int] = Field(None,
        description="When the customer's latest invoice was made, in UTC milliseconds. Set by the system.")
    last_sale_amount: float = Field(0,
        description="Goods amount of the customer's latest invoice, before tax and shipping. Set by the system.")


class CustMargin(Period):
    last_year: float = Field(0,
        description="Margin for the whole of the previous calendar year, in money. Set by the system.")
    pct: float = Field(0,
        description="Margin this year as a percent of sales this year: 35 is 35%. Set by the system.")            # year-to-date margin ÷ year-to-date sales × 100


class CustReturns(Period):
    count: int = Field(0,
        description="Number of returns from this customer. WebClerk does not fill it in.")


class CustDeposits(BaseModel):
    unapplied: float = Field(0,
        description="Cash received from the customer, less cash paid back, that is not applied to an invoice yet. Set by the system.")                 # received less paid out to them, not yet applied (WC2 balanceAvailableCashEntries)


class CustCollection(BaseModel):
    cost_mtd: float = Field(0,
        description="What collecting from this customer has cost this month. WebClerk does not fill it in.")
    cost_ytd: float = Field(0,
        description="What collecting from this customer has cost this year. WebClerk does not fill it in.")
    cost_alltime: float = Field(0,
        description="What collecting from this customer has cost in all. WebClerk does not fill it in.")
    dt_last_statement: Optional[int] = Field(None,
        description="When a statement was last sent, in UTC milliseconds. WebClerk does not fill it in.")
    dt_last_contact: Optional[int] = Field(None,
        description="When we last contacted the customer about payment, in UTC milliseconds. WebClerk does not fill it in.")
    health_score: str = Field('green',
        description="How well the customer pays: green, yellow or red. The collections dashboard works out its own. WebClerk does not fill it in.")          # green / yellow / red
    velocity_trend: str = Field('stable',
        description="Whether the customer is paying faster or slower: improving, stable or deteriorating. WebClerk does not fill it in.")       # improving / stable / deteriorating


class MinimumOrder(BaseModel):
    order: float = Field(0,
        description="Smallest order we take from this customer, in money. Orders are not checked against it. WebClerk does not fill it in.")


class CustStats(BaseModel):
    quotes: DocStats = Field(default_factory=DocStats,
        description="Counts and totals of this customer's quotes. WebClerk does not fill it in.")
    orders: DocStats = Field(default_factory=DocStats,
        description="Counts and totals of this customer's orders. WebClerk does not fill it in.")
    invoices: DocStats = Field(default_factory=DocStats,
        description="Counts and totals of this customer's invoices. WebClerk does not fill it in.")
    cash_entries: DocStats = Field(default_factory=DocStats,
        description="Counts and totals of this customer's payments. WebClerk does not fill it in.")


class FinCustomer(BaseModel):
    credit: CustCredit = Field(default_factory=CustCredit,
        description="Credit we give this customer: the limit, what is used and what is left.")
    balances: CustBalances = Field(default_factory=CustBalances,
        description="What the customer owes now and what is still on order. Set by the system.")
    aging: Aging = Field(default_factory=Aging,
        description="The customer's open balance by how far past due it is. Set by the system.")
    cash: CustCash = Field(default_factory=CustCash,
        description="How the customer pays: how early or late, and the latest payment.")
    sales: CustSales = Field(default_factory=CustSales,
        description="Invoiced goods by month and year, before tax and shipping; credit memos reduce it. Set by the system.")
    margin: CustMargin = Field(default_factory=CustMargin,
        description="Sales less cost on this customer's invoices, in money and percent. Set by the system.")
    returns: CustReturns = Field(default_factory=CustReturns,
        description="Goods this customer has sent back. WebClerk does not fill it in.")
    deposits: CustDeposits = Field(default_factory=CustDeposits,
        description="Money we hold from the customer that is not applied to an invoice yet. Set by the system.")
    collection: CustCollection = Field(default_factory=CustCollection,
        description="Collecting overdue money from this customer: cost, last contact and trend. WebClerk does not fill it in.")
    minimums: MinimumOrder = Field(default_factory=MinimumOrder,
        description="Smallest order we take from this customer. WebClerk does not fill it in.")
    stats: CustStats = Field(default_factory=CustStats,
        description="Counts and totals of this customer's quotes, orders, invoices and payments. WebClerk does not fill it in.")
    complaints: Complaints = Field(default_factory=Complaints,
        description="Complaints between us and this customer, by who was at fault. WebClerk does not fill it in.")
    small_stings: SmallStings = Field(default_factory=SmallStings,
        description="Small-Stings: fines charged for a problem left unresolved, by them to us and by us to them. WebClerk does not fill it in.")


# ── Financial: vendor (what we owe them) ────────────────────────────────

class VendCredit(BaseModel):
    limit: float = Field(0,
        description="The most the vendor lets us owe them, typed by staff; 0 means none is recorded.")
    terms_days: int = Field(0,
        description="Days the vendor gives us to pay. WebClerk does not fill it in.")
    available: float = Field(0,
        description="Credit left with the vendor: the limit less what we owe, never below 0. Set by the system when there is a limit.")
    used: float = Field(0,
        description="Credit in use with the vendor: what we owe them now. Set by the system when there is a limit.")


class VendBalances(BaseModel):
    due: float = Field(0,
        description="Everything we owe the vendor on open receipts, past due or not. Set by the system.")
    current: float = Field(0,
        description="The part of what we owe the vendor that is not past due yet. Set by the system.")                   # not past due, including aging.future
    open_pos: float = Field(0,
        description="What is still to be received on open purchase orders. WebClerk does not fill it in.")


class VendPurchases(PeriodLifetime):
    dt_last_purchase: Optional[int] = Field(None,
        description="When our latest purchase order to this vendor was made, in UTC milliseconds. Set by the system.")
    last_purchase_amount: float = Field(0,
        description="Goods amount of our latest purchase order to this vendor. Set by the system.")


class VendCashMade(Period):
    dt_last_cash: Optional[int] = Field(None,
        description="When we last paid this vendor, in UTC milliseconds. WebClerk does not fill it in.")


class VendMinimums(BaseModel):
    order: float = Field(0,
        description="Smallest order the vendor takes from us, in money. WebClerk does not fill it in.")
    purchase: float = Field(0,
        description="Smallest purchase the vendor takes from us, in money. WebClerk does not fill it in.")


class PurchaseStats(BaseModel):
    purchases: DocStats = Field(default_factory=DocStats,
        description="Counts and totals of our purchase orders. WebClerk does not fill it in.")


class FinVendor(BaseModel):
    credit: VendCredit = Field(default_factory=VendCredit,
        description="Credit the vendor gives us: the limit, what is used and what is left.")
    balances: VendBalances = Field(default_factory=VendBalances,
        description="What we owe the vendor now. Set by the system.")
    aging: Aging = Field(default_factory=Aging,
        description="What we owe the vendor by how far past due it is. Set by the system.")
    purchases: VendPurchases = Field(default_factory=VendPurchases,
        description="Goods on our purchase orders to this vendor, by month and year. Set by the system.")
    costs: Period = Field(default_factory=Period,
        description="Costs from this vendor this month and this year. WebClerk does not fill it in.")
    cash_entries_made: VendCashMade = Field(default_factory=VendCashMade,
        description="Payments we made to this vendor this month and this year. WebClerk does not fill it in.")
    minimums: VendMinimums = Field(default_factory=VendMinimums,
        description="Smallest order or purchase the vendor takes from us. WebClerk does not fill it in.")
    stats: PurchaseStats = Field(default_factory=PurchaseStats,
        description="Counts and totals of our purchase orders to this vendor. WebClerk does not fill it in.")
    complaints: Complaints = Field(default_factory=Complaints,
        description="Complaints between us and this vendor. The vendor's quality score reads them. WebClerk does not fill it in.")
    small_stings: SmallStings = Field(default_factory=SmallStings,
        description="Small-Stings: fines charged for a problem left unresolved, by them to us and by us to them. WebClerk does not fill it in.")


# ── Financial: rep, employee, manufacturer, fx ──────────────────────────

class RepCommissions(PeriodLifetime):
    pending: float = Field(0,
        description="Commission earned and not paid yet. WebClerk does not fill it in.")
    paid: float = Field(0,
        description="Commission already paid to the rep. WebClerk does not fill it in.")
    rate_pct: float = Field(0,
        description="The rep's commission rate in percent: 5 is 5%. Typed by staff and used to work out commission on documents.")


class RepStats(BaseModel):
    quotes: DocStatsIssuedExecuted = Field(default_factory=DocStatsIssuedExecuted,
        description="Counts and totals of quotes credited to this rep. WebClerk does not fill it in.")
    orders: DocStatsIssuedExecuted = Field(default_factory=DocStatsIssuedExecuted,
        description="Counts and totals of orders credited to this rep. WebClerk does not fill it in.")


class FinRep(BaseModel):
    commissions: RepCommissions = Field(default_factory=RepCommissions,
        description="The rep's commission rate, and commission by month and year. WebClerk fills in none of the amounts.")
    sales_credited: PeriodLifetime = Field(default_factory=PeriodLifetime,
        description="Sales credited to this rep, by month and year. WebClerk does not fill it in.")
    customers_count: int = Field(0,
        description="Number of customers this rep looks after. WebClerk does not fill it in.")
    stats: RepStats = Field(default_factory=RepStats,
        description="Counts and totals of the quotes and orders credited to this rep. WebClerk does not fill it in.")


class EmpPayroll(BaseModel):
    salary: float = Field(0,
        description="Salary of a salaried employee, in money. WebClerk does not fill it in.")
    rate_hourly: float = Field(0,
        description="Pay for one hour, in money. WebClerk does not fill it in.")
    rate_type: str = Field('salary',
        description="How the employee is paid: salary, hourly or commission. WebClerk does not act on it.")            # salary | hourly | commission


class EmpExpenses(Period):
    pending: float = Field(0,
        description="Expenses claimed and not paid back yet. WebClerk does not fill it in.")


class EmpTime(BaseModel):
    hours_mtd: float = Field(0,
        description="Hours worked so far this calendar month. WebClerk does not fill it in.")
    hours_ytd: float = Field(0,
        description="Hours worked so far this calendar year. WebClerk does not fill it in.")


class FinEmployee(BaseModel):
    payroll: EmpPayroll = Field(default_factory=EmpPayroll,
        description="How and how much the employee is paid. WebClerk does not fill it in.")
    expenses: EmpExpenses = Field(default_factory=EmpExpenses,
        description="The employee's expenses, by month and year. WebClerk does not fill it in.")
    commissions: Period = Field(default_factory=Period,
        description="The employee's commission, by month and year. WebClerk does not fill it in.")
    time: EmpTime = Field(default_factory=EmpTime,
        description="The employee's hours, by month and year. WebClerk does not fill it in.")


class MfrRebates(BaseModel):
    earned_ytd: float = Field(0,
        description="Rebates earned from this manufacturer. Added to by the system and not set back to 0 at year end.")
    received_ytd: float = Field(0,
        description="Rebates this manufacturer has paid us this year. WebClerk does not fill it in.")
    pending: float = Field(0,
        description="Rebates earned from this manufacturer and not received yet. Added to by the system.")


class FinManufacturer(BaseModel):
    purchases: PeriodLifetime = Field(default_factory=PeriodLifetime,
        description="What we bought of this manufacturer's goods, by month and year. WebClerk does not fill it in.")
    rebates: MfrRebates = Field(default_factory=MfrRebates,
        description="Rebates from this manufacturer: earned, received and still to come.")
    pricing_tier: Optional[str] = Field(None,
        description="The price tier this manufacturer gives us. WebClerk does not fill it in.")
    lead_time_days: int = Field(0,
        description="Days from our order to delivery. WebClerk does not fill it in.")
    freight_terms: str = Field('',
        description="Who pays the freight on our orders from this manufacturer, and from where. WebClerk does not fill it in.")
    min_order: float = Field(0,
        description="Smallest order this manufacturer takes from us, in money. WebClerk does not fill it in.")
    stats: PurchaseStats = Field(default_factory=PurchaseStats,
        description="Counts and totals of our purchase orders to this manufacturer. WebClerk does not fill it in.")


class FinFx(BaseModel):
    gain_loss_mtd: float = Field(0,
        description="Gain or loss from exchange rates so far this month. WebClerk does not fill it in.")
    gain_loss_ytd: float = Field(0,
        description="Gain or loss from exchange rates so far this year. WebClerk does not fill it in.")
    gain_loss_alltime: float = Field(0,
        description="Gain or loss from exchange rates in all. WebClerk does not fill it in.")


class FinSummary(BaseModel):
    """What the source records say, next to their ledger echoes (Bill, 2026-09-19:
    "Ledger records are echos of their primary records"; unapplied cash and its
    ledger records should match). Computed, never typed."""
    receivable: float = Field(0,
        description="What the customer owes on open invoices, added up from the invoices. Set by the system.")             # Σ open invoice balances (invoice.totals.balance)
    receivable_ledger: float = Field(0,
        description="The same receivable added up from the ledger; it should equal receivable. Set by the system.")      # Σ invoice ledger value_available — the echo
    unapplied_cash: float = Field(0,
        description="Cash from the customer not applied to an invoice yet, added up from the payments. Set by the system.")         # Σ cash.available — received less paid out, not applied
    unapplied_cash_ledger: float = Field(0,
        description="The same unapplied cash added up from the ledger; it should equal unapplied_cash. Set by the system.")  # Σ cash ledger value_available, sign flipped — the echo
    payable: float = Field(0,
        description="What we owe the vendor on open receipts, added up from the receipts. Set by the system.")                # Σ open payable balances (receipt.totals.balance) — AP
    payable_ledger: float = Field(0,
        description="The same payable added up from the ledger; it should equal payable. Set by the system.")         # Σ receipt ledger value_available — the echo
    unapplied_payments: float = Field(0,
        description="Payments we made to the vendor that are not applied to a receipt yet. Set by the system.")     # Σ available on cash-out not yet applied
    net: float = Field(0,
        description="Customer: receivable less unapplied cash, what they owe us. Vendor: payable less unapplied payments, what we owe. Set by the system.")                    # AR: receivable − unapplied_cash; AP: payable − unapplied_payments
    in_step: bool = Field(True,
        description="Yes when every document agrees with its ledger entry. No means the mismatches need looking at. Set by the system.")              # every echo equals its source
    mismatches: List[str] = Field(default_factory=list,
        description="The documents that do not agree with the ledger, one line each, at most 50. Set by the system.")   # e.g. "invoice 132: balance 13.00, ledger 0.00"
    dt_computed: str = Field('',
        description="When these totals were last worked out, as UTC date and time text. Set by the system.")             # UTC ISO-8601


class OrgMetrics(BaseModel):
    """Keep-in-touch metrics, computed from source records (apps/orgs/services/org_metrics.py).
    Amend and reduce as experience shows what matters (Bill, 2026-09-19)."""
    dt_computed: str = ''
    periods: dict = Field(default_factory=dict)     # mtd, ytd, ytd_last_year, last_year, last_90, prior_90, lifetime
    years: list = Field(default_factory=list)       # one entry per calendar year: count, amount, margin, size_bands, channel, fulfillment, online_pickup, …
    largest: dict = Field(default_factory=dict)
    rhythm: dict = Field(default_factory=dict)      # first/last sale, days_since_last, usual_interval_days, expected_next_dt, quiet
    trend: dict = Field(default_factory=dict)
    quotes: dict = Field(default_factory=dict)
    payments: dict = Field(default_factory=dict)
    contact: dict = Field(default_factory=dict)
    proximity: dict = Field(default_factory=dict)
    size_band_edges: list = Field(default_factory=list)
    counts: dict = Field(default_factory=dict)       # legacy keys of default_metrics
    periods_legacy: dict = Field(default_factory=dict)


class OrgFinancial(BaseModel):
    """Type-keyed financial profile. An org may be several types at once."""
    summary: FinSummary = Field(default_factory=FinSummary,
        description="Totals from the documents beside the same totals from the ledger, to show they agree. Set by the system.")
    common: FinCommon = Field(default_factory=FinCommon,
        description="Figures and choices that hold for the account whatever its type: net balance, tax exemption, rating.")
    customer: FinCustomer = Field(default_factory=FinCustomer,
        description="Figures for a customer: what they owe us, how they pay, sales and margin.")
    vendor: FinVendor = Field(default_factory=FinVendor,
        description="Figures for a vendor: what we owe them and what we buy.")
    rep: FinRep = Field(default_factory=FinRep,
        description="Figures for a sales rep: commission rate, commission and credited sales.")
    employee: FinEmployee = Field(default_factory=FinEmployee,
        description="Figures for an employee: pay, expenses and hours. WebClerk does not fill it in.")
    manufacturer: FinManufacturer = Field(default_factory=FinManufacturer,
        description="Figures for a manufacturer: rebates, purchases and order terms.")
    fx: FinFx = Field(default_factory=FinFx,
        description="Gain or loss from exchange rates on this account. WebClerk does not fill it in.")


# ── Relations and counters ──────────────────────────────────────────────

class OrgRelations(BaseModel):
    parents: List[int] = Field(default_factory=list,
        description="Ids of the organizations this one belongs to, such as a head office. WebClerk does not fill it in.")
    children: List[int] = Field(default_factory=list,
        description="Ids of the organizations that belong to this one, such as branches. WebClerk does not fill it in.")
    linked_ids: List[int] = Field(default_factory=list,
        description="Ids of other organizations connected with this one. WebClerk does not fill it in.")


class RelationCounts(BaseModel):
    parents: int = Field(0,
        description="Number of parent organizations listed in relations. Counted by the system.")
    children: int = Field(0,
        description="Number of child organizations listed in relations. Counted by the system.")
    linked: int = Field(0,
        description="Number of other connected organizations listed in relations. Counted by the system.")


class RelationDtLast(BaseModel):
    parents: Optional[int] = Field(None,
        description="When the parents last changed, in UTC milliseconds. WebClerk does not fill it in.")
    children: Optional[int] = Field(None,
        description="When the children last changed, in UTC milliseconds. WebClerk does not fill it in.")
    linked: Optional[int] = Field(None,
        description="When the other connections last changed, in UTC milliseconds. WebClerk does not fill it in.")


class OrgRelationshipStats(BaseModel):
    counts: RelationCounts = Field(default_factory=RelationCounts,
        description="How many parents, children and other connections the organization has. Counted by the system.")
    dt_last: RelationDtLast = Field(default_factory=RelationDtLast,
        description="When each kind of connection last changed. WebClerk does not fill it in.")


class StatCounts(BaseModel):
    tx_total: int = Field(0,
        description="Number of transactions of every kind. WebClerk does not fill it in.")
    tx_sale_count: int = Field(0,
        description="Number of sales. WebClerk does not fill it in.")
    tx_purchase_count: int = Field(0,
        description="Number of purchases. WebClerk does not fill it in.")
    tx_return_count: int = Field(0,
        description="Number of returns. WebClerk does not fill it in.")
    tx_adjust_count: int = Field(0,
        description="Number of adjustments. WebClerk does not fill it in.")
    service_calls: int = Field(0,
        description="Number of service calls. WebClerk does not fill it in.")


class StatValues(BaseModel):
    tx_sale_total_value: float = Field(0,
        description="Total of all sales, in money. WebClerk does not fill it in.")
    tx_purchase_total_value: float = Field(0,
        description="Total of all purchases, in money. WebClerk does not fill it in.")
    tx_return_total_value: float = Field(0,
        description="Total of all returns, in money. WebClerk does not fill it in.")
    avg_margin_pct: float = Field(0,
        description="Average margin on sales, as a fraction: 0.235 is 23.5%. WebClerk does not fill it in.")
    last_margin_pct: float = Field(0,
        description="Margin on the latest sale, as a fraction: 0.235 is 23.5%. WebClerk does not fill it in.")
    last_sale_value: float = Field(0,
        description="Amount of the latest sale. WebClerk does not fill it in.")
    last_purchase_value: float = Field(0,
        description="Amount of the latest purchase. WebClerk does not fill it in.")


class StatSample(BaseModel):
    dt: int = Field(0,
        description="When this figure was taken, in UTC milliseconds. WebClerk does not fill it in.")
    v: float = Field(0,
        description="The figure at that time. WebClerk does not fill it in.")


class StatSeries(BaseModel):
    weekly_sales: List[StatSample] = Field(default_factory=list,
        description="Sales week by week, for a small chart. WebClerk does not fill it in.")
    margin_trend: List[StatSample] = Field(default_factory=list,
        description="Margin over time, for a small chart. WebClerk does not fill it in.")


class StatLast(BaseModel):
    dt_last_sale: Optional[int] = Field(None,
        description="When the latest sale was made, in UTC milliseconds. WebClerk does not fill it in.")
    dt_last_purchase: Optional[int] = Field(None,
        description="When the latest purchase was made, in UTC milliseconds. WebClerk does not fill it in.")
    dt_last_return: Optional[int] = Field(None,
        description="When the latest return was made, in UTC milliseconds. WebClerk does not fill it in.")
    dt_last_service_call: Optional[int] = Field(None,
        description="When the latest service call was made, in UTC milliseconds. WebClerk does not fill it in.")


class RecordStats(BaseModel):
    """Per-record counters (common.stats_mixin). Shared by orgs and items."""
    counts: StatCounts = Field(default_factory=StatCounts,
        description="How many sales, purchases, returns and service calls. WebClerk does not fill it in.")
    values: StatValues = Field(default_factory=StatValues,
        description="Money totals and margins of sales, purchases and returns. WebClerk does not fill it in.")
    series: StatSeries = Field(default_factory=StatSeries,
        description="Figures over time, for small charts. WebClerk does not fill it in.")
    last: StatLast = Field(default_factory=StatLast,
        description="Dates of the latest sale, purchase, return and service call. WebClerk does not fill it in.")


# ── Lists of people, domains, documents ─────────────────────────────────

class OrgContactRef(BaseModel):
    id: Optional[int] = Field(None,
        description="Id of the contact record. WebClerk does not fill it in.")
    name: str = Field('',
        description="The person's name. WebClerk does not fill it in.")
    role: str = Field('',
        description="What the person does there, such as buyer or accounts payable. WebClerk does not fill it in.")


class OrgDomain(BaseModel):
    domain: str = Field('',
        description="Web domain, such as example.com. WebClerk does not fill it in.")
    verified: bool = Field(False,
        description="Yes when the domain was checked to be theirs. WebClerk does not fill it in.")
    dt_verified: Optional[int] = Field(None,
        description="When the domain was checked, in UTC milliseconds. WebClerk does not fill it in.")


class OrgDoc(BaseModel):
    id: Optional[int] = Field(None,
        description="Id of the document record. WebClerk does not fill it in.")
    kind: str = Field('',
        description="What kind of file it is. WebClerk does not fill it in.")
    name: str = Field('',
        description="File name. WebClerk does not fill it in.")
    size: int = Field(0,
        description="File size in bytes. WebClerk does not fill it in.")
    sha256: str = Field('',
        description="Fingerprint of the file's contents, to tell whether it has changed. WebClerk does not fill it in.")


class OrgConnections(BaseModel):
    """Pointers only — never a secret. e.g. email_svc = 'vault:cred:123'."""
    email_svc: Optional[str] = Field(None,
        description="Names the outside email service this organization uses. Never a password. WebClerk does not fill it in.")


class OrgGlAccounts(BaseModel):
    """GL account per activity, e.g. sales = '4000-sales'."""
    sales: str = Field('',
        description="Ledger account for sales. No posting reads it; an invoice posts to the item's revenue account. Must be in the chart of accounts.")
    purchase: str = Field('',
        description="Ledger account for purchases from a vendor or manufacturer. When blank, a save fills in the company's accounts payable account.")
    expense: str = Field('',
        description="Ledger account for expenses. On an employee a blank is filled in on save; on a rep, commission expense posts here.")
    activity: str = Field('',
        description="Ledger account for this organization's general activity. When blank, a save fills in the company default, except on a customer.")
    commission: str = Field('',
        description="Ledger account for a rep's commission. When blank, a save fills in the company's. No posting reads it: commission posts to expense.")
