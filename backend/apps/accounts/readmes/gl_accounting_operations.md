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
  │                          moment after the last close when that is closed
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
| `tax_summary_by_period(year, month, months)` | Tax collected by jurisdiction for filing |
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

## Closing the books

Screen: **Close the books** (`/period-close`, in the sidebar's dashboards and on the Journalize report).
API: `POST /wcapi/_manage/` with `get_period_status` `{end_date}`, `close_period` `{end_date, proceed}`,
`reopen_period` `{reason}`. Employees may read; accounting, admin and superuser close and reopen.

**A close has an end date, and the books are closed through it.** The next period begins the moment after.
A week, a month or several closes in a month are the same thing. `period_close.closed_through()` is the
one answer to what is closed.

- **The day** is the company's (`regional.timezone`), from its midnight to the next, stored as UTC epoch ms.
  The record keeps the moments, so a later change of time zone moves no period.
- **The date** may be today or any day after the last close, not a future one. `accounting.period` in the
  company profile, `{"length": "month"}` or `{"length": "week", "week_ends": "sunday"}`, only suggests it.
- **Closing the last period again** makes a new record that stands; the one before is kept as `superseded`.
- **Reopening** takes back the last close. Reopen again to go further back.

What a close does. All of it stands or none of it: a step that fails is an error and nothing is closed.

1. GL balance of the rows dated in the period (`dt_document`). Debits that do not equal credits refuse the
   close (`gl_out_of_balance`) and the entries are named: the correction belongs in this period.
2. Warnings, never barriers: cash with money left to apply, for receivables and payables, and documents not
   journalized, which will post to the next period. They answer 409 `confirm_close` until `"proceed": true`.
   Money paid out is negative. An expense is on nobody's account, so it is not listed.
3. Summary: the invoices, purchases and cash made in the period (`dt_created`), and refunds by count and
   amount, those against a credit memo apart from those with nothing returned
4. Aging at the end date, kept on the close record; an org's own aging stays live. Money applied before the
   close runs counts as applied.
5. `metadata.period_close.end_date` on the journalized documents whose GL rows are in the period
6. The close record: a Document (`target_model` `period_close`) holding all of the above

**A closed period takes no new GL row.** Any entry that belongs in one (a late posting, a reversal, the move
an application needs) is dated at the first moment after the last close. `period_close.open_date` decides, and
`GlJournal.save` asks it for every new row. The record's `comments.process` says which day and why.

On the screen, **Reopen** asks for a reason. The close record keeps who, when and why (`config.reopened`) and
its status becomes `reopened`. When the period was sent to accounting or confirmed, reopening answers 409
`confirm_reopen` until `"proceed": true`: a warning, not a barrier.

## Sending a period to accounting

On **Close the books**, under "Send to accounting". The period sent is a close: the stretch between two closes.
`services/period_send.py` decides what is in it.

| Step | API |
|---|---|
| Send the entries never sent before | `POST /wcapi/_manage/` `send_period` `{close_id, division?}` |
| Download a send's file, as often as needed | `GET /wcapi/reports/gl-export/?send=<id>&report=GL Export — Generic CSV` |
| Say accounting's books agree with the period | `reconcile_period` `{close_id}`; `"reconciled": false` takes it back |

**An entry is sent once.** A send is a Document (`target_model` `period_send`) with who, when, the count, the
debits and credits, and every download. Each entry it took carries `metadata.sent` `{id, dt}`.

| What happens | What is sent |
|---|---|
| The period is sent again | Nothing: 409 `already_sent`, and the earlier send can be downloaded again with the same entries |
| An entry comes late | It is dated in the next period and goes with that one |
| The period is closed again | Nothing new. The new close record shows the earlier send |
| It is reopened after it was sent, and closed | Only the entries added since, reversals included, as a further send |

A confirmation is on the close record, so it is asked for again after the period is closed again.
A file dates an entry by `dt_document`, in the company's day, whatever day it was posted.

## Refunds to a customer

| Cash category | Use it when | Posts |
|---|---|---|
| Refund against a credit memo (`refund`) | there is a credit memo: goods came back, or a price was corrected | debit receivables, credit cash; it waits for its credit memo |
| Refund, nothing returned (`refund-expense`) | nothing comes back and there is no credit memo | debit 6570-refunds_nothing_returned, credit cash; no balance or stock moves |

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
