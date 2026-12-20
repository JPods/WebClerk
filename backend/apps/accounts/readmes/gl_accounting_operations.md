# GL & Accounting — Operations Guide
**Built:** 2026-07-04 | **Source:** WC2 GL_* mining (36 methods → 8 WC3 functions)

---

## Principle

WebClerk is commerce, not accounting. WC3 produces GL journal entries. Accounting programs consume them. We never build P&L, Balance Sheet, or trial balance.

---

## Journal Types

| Type | Source | Debit | Credit |
|---|---|---|---|
| **Sales** | Invoice | AR | Revenue + COGS/Inventory |
| **Cash** | Cash | Cash | AR |
| **Purchase** | Receipt | Inventory, through received not billed | AP |
| **Workorder** | Parts used, goods built, scrap, count | Work in process, inventory or scrap | Inventory, work in process or labor applied |
| **Adjustment** | Count variance, scrap | Inventory or COGS | COGS or Inventory |

All of them flow through `journalize.py`. One file, no redundancy (WC2 had 36 methods).

---

## GlJournal Model

```
GlJournal
  ├── account              → GL account code
  ├── debit / credit       → one is set, other is null
  ├── source               → 'automation' | 'manual'
  ├── type                 → 'sales' | 'general' | 'purchase' | 'inventory' | 'adjustment'
  ├── source_id            → FK to originating record (invoice, cash, etc.)
  ├── source_model         → 'invoice' | 'cash' | 'receipt' | 'workorder' | 'adjustment'; a reversal adds `_reversal`
  ├── event_id             → the one event inside the record this row posts
  ├── reversal_of          → the row this row reverses
  ├── division             → department/division code
  ├── batch_id             → groups lines into one posting batch
  ├── dt_document          → the period the row reports in: the document's dt_created, or the first
  │                          moment of the next open month when that month is closed
  ├── dt_journaled         → when the row was posted (a row is posted when it is written)
  └── note                 → description
```

---

## Core Functions

| Function | What It Does |
|---|---|
| `journalize_invoice(id)` | AR + Revenue + COGS + Inventory per line, with commission |
| `journalize_cash(id)` | Cash + AR. A payment on a foreign-currency invoice posts its exchange difference in the same entry: a gain debits cash and credits `fx_gain_loss`, a loss the reverse |
| `journalize_receipt(id)` | A received receipt: its layers' value (Inventory / Received Not Billed, per movement) and the payable (Received Not Billed / AP). A purchase posts nothing |
| `journalize_workorder(id)` | A workorder's unposted events: parts used, goods built, scrap, labor, or what a count found |
| `journalize_adjustment(item_id, qty, cost, reason)` | Inventory ↔ COGS (positive = found, negative = lost/scrapped) |
| Journalize reports (`journalize_report.unposted` / `post_selected`) | One report per posting model lists its unposted records, ready (with the entry) or waiting (with the reason); the person ticks and posts, each row through the door command `journalize`. Never automatic (Bill, 2026-11-07) |
| `account_summary_by_period(year, month)` | $ by account code — the screen users retype |
| `export_journals(year, month, format)` | CSV / JSON / Tab / QuickBooks IIF |
| `tax_summary_by_period(year, month, months)` | Tax collected by jurisdiction for filing |
| `mark_period_reconciled(year, month)` | User confirms GL export matches accounting package |
| `reverse_gl_entries(instance)` | Void — creates contra entries (debit↔credit swap) |

---

## Account Mapping (4-level lookup)

```
1. Item.gls (per-item: revenue, cogs, inventory accounts)
2. Customer/Org override (customer-specific revenue or AR account)
3. TaxJurisdiction (tax payable account)
4. DEFAULTS fallback (ASSET-AR-000, REV-SALES-000, etc.)
```

---

## Ledger System (AR/AP Aging)

```
Ledger (one per invoice or receipt installment + one per cash)
  ├── value_original       → immutable initial amount
  ├── value_available      → current unpaid balance (decreases with cash_entries)
  ├── dt_due               → when cash is owed — drives aging
  ├── dt_discount_due      → when early-pay discount expires
  ├── discount_potential   → discount rate (e.g., 0.02 = 2%)
  ├── org FK               → customer/vendor for indexed queries
  ├── invoice FK           → which invoice
  ├── terms                → ida of the term used
```

Invoice ledgers: positive. Cash ledgers: negative. Sum = current balance.

An invoice with a zero total and no money applied has no ledger row. A row is rebuilt when the document's total,
terms or customer changes.

Multi-period installments: one invoice → N ledger records, each aging independently. Terms like "3-Pay Net 90" create 3 records with staggered due dates.

---

## Aging Buckets

```
Future:    due > today + 30
Current:   today ≤ due ≤ today + 30, or no due date
Period 1:  1-30 days past due
Period 2:  31-60 days past due
Period 3:  61+ days past due
Credits:   payments not applied (never late)
```

The rule is `apps/accounts/services/aging.py`, used by the receivables and payables reports, the customer's
statement, stored aging and the period close. The close keeps its aging, as of the period's last day, on the
close record; stored aging (`financial.<customer|vendor>.balances` and `.aging`) is only ever live.

The reports and the statement are live queries — no batch calculation needed.

---

## Credit Decision Metrics (on org.financial)

| Metric | What It Is |
|---|---|
| `days_avg_paid` | Mean days from due to settled on closed invoices |
| `high_credit` | Peak balance ever reached |
| `open_orders` | Sum of unfilled order backlog |
| `total_exposure` | AR + open orders |

---

## EOM Close

`POST /wcapi/_manage/` with `run_eom_close` `{period_year, period_month, proceed}` (admin, accounting).
No screen calls it yet. All of it stands or none of it: a step that fails is an error and nothing is closed.

0. **Unapplied cash is a warning, not a barrier** (Bill, 2026-12-20, Q426). Cash made by the end of the
   month with money left to apply answers 409 `unapplied_cash`, listed for receivables and payables by
   customer or vendor, and nothing has run. Send `"proceed": true` to close. `get_eom_status` shows the
   same list at any time. Money paid out is negative. An expense is on nobody's account, so it is not listed.
1. Aging as of the last day, customers and vendors. It is kept on the close record; an org's own aging
   stays live. Money applied before the close runs counts as applied.
2. GL balance (debits = credits) of the rows dated in the month (`dt_document`)
3. Period summary: the invoices, purchases and cash made in the month (`dt_created`)
4. `metadata.eom.period_locked` on the journalized documents whose GL rows are dated in the month
5. The close record: a Document (`target_model` `eom_close`) holding all of the above

**A closed month takes no new GL row.** Any entry that belongs in one (a late posting, a reversal, the move
an application needs) is dated at the first moment of the next open month. `period_close.open_date` decides,
and `GlJournal.save` asks it for every new row. The record's `comments.process` says which month the entry
went to and why. Closing a month again writes a new close record; the last one counts.

`reopen_period()` takes the marks off and opens the month. Entries already dated later stay where they are.

---

## Export Formats

| Format | Use Case |
|---|---|
| CSV | Bookkeeper opens in Excel, copy-pastes into QuickBooks |
| JSON | API integration or archive |
| Tab | Tab-delimited for older systems |
| QuickBooks IIF | Direct import into QuickBooks Desktop |

Most users read the account summary screen and retype. The export is for the bookkeeper.

---

## Commerce Dashboard — Accounting Tab

Shows: AR aging buckets, credit metrics, document counts for period, unaccounted prior period (clickable → DataBrowser), $ by account code table, export buttons, reconciliation status.

---

## Company Profile (Setting #438)

Company name, address, phone, EIN, logo paths, print defaults, accounting interface config (package, format, fiscal year). Used for letterhead on all printed reports.

---

## Files

| File | Purpose |
|------|---------|
| `apps/accounts/services/journalize.py` | All journal functions + export + tax summary + reconciliation |
| `apps/accounts/services/period_close.py` | EOM close, reopen, status |
| `apps/accounts/services/aging.py` | The one rule for how late a document is |
| `apps/accounts/services/aged_receivables.py` | Aged receivables and the customer's statement |
| `apps/accounts/services/finance_charges.py` | Finance-charge invoices; a new company's rate is 0, so none are made until it is set |
| `apps/accounts/services/ledger_balance.py` | Aging, balances, credit metrics, reconcile, rebuild |
| `apps/accounts/services/terms_ledger.py` | Cash schedule → ledger records |
| `apps/accounts/services/gl_defaults.py` | Account mapping defaults |
| `apps/accounts/models/gl_account.py` | Chart of accounts |
| `apps/accounts/models/gl_journal.py` | Journal entries |
| `apps/accounts/models/ledger.py` | AR/AP aging tracker |
| `apps/core/management/commands/seed_company_settings.py` | Company profile |
