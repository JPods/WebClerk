# Balance Check

For the bookkeeper. Written 2026-12-29 (owner's ruling Q868).

WebClerk lets people do things that are discouraged: invoice stock that is not there, take cash on a planned
invoice, change a cost after the goods came in. The owner's rule is "We balance. We do not over police." The
Balance Check is how the company sees that whatever was done, the books were left balanced. Run it as often as
you like. It only reads. It repairs nothing.

## Running it

1. Open the GL Journal list: on the Administration page choose GL Journal (its address is `/gl_journal`).
2. Press Reports on the toolbar (the printer).
3. Choose **Balance Check**. It opens as a PDF in a new tab. On a large company it can take a minute.

Who may run it: accounting, an admin and a superuser. It shows every customer's and vendor's figures, so other
roles are refused.

The same check, from the same code, is `manage.py check_balances` on the server (add `--json` for the whole
answer), and it is what Alice runs. The command can be narrowed to one item or one customer or vendor; it then says
which checks it could not narrow and ran whole, and which it left out. The report is never narrowed. If the report and the command ever disagree, that is a fault: report it.

## Reading it

- **The box at the top** says one of three things. "The books balance", with the time the check ran in the
  company's time and in UTC. "Not balanced", with how many differences in how many checks. "Not verified", when a
  check met an error and could not run, or a record holds something that is no number where a figure belongs: what
  that covers is then not known, and the report never calls that clean.
- **Every check** lists each thing compared, in plain words, with `clean`, a count that differs, `to look at`
  (advice) or `could not run`.
- **Differences** gives, for each check that is not clean: one sentence on what usually causes it and what to do;
  then a row for each difference with what it is about (a link opens the record), the figure it shows, the figure
  its records say, the difference, and the other records involved (links).
- **Ended documents that still count** lists the void, canceled or deleted documents that still hold money or
  goods. They are from before WebClerk made an ended document give back what it did.
- **Advice** is something for a person to settle that is no imbalance: the books still balance with it there.

## When it is not clean

1. Start with the first difference of a customer, vendor or item. Later ones on the same record often follow from
   it and go when it is put right.
2. Read the sentence under the check's name and do what it says. Where it names a `manage.py` command, give the
   line to whoever keeps the server.
3. Run the Balance Check again. A difference that stays after you did what the sentence says is a fault of the
   program: report it with the report's PDF.

Do not post a manual journal entry to make a figure agree unless the sentence says to. An entry hides the
difference from the general ledger and leaves its cause in place.

## What each check compares

### Stock
- **Each stock figure of an item equals the stock changes recorded for it.** Every change to on hand, allocated,
  on order and the other figures is written down as it happens. The figure must equal the sum of what was written.
- **An item's available equals its on hand less its allocated.**
- **An item's on hand (with its open shortages) equals what its cost layers hold.** Each receipt makes a layer of
  stock at its cost. What is on the shelf must be what the layers still hold.
- **No cost layer has had more go out than came in.**
- **No shortage is still open once the stock is back.** Selling below zero opens a shortage that the next receipt
  fills.
- **An item's in process equals the parts its work orders hold.**
- **An item marked not tracked holds no stock.** Labor and freight are not counted.
- **On quote, on order, on purchase and on work order equal what the open documents commit.**
- **Every receipt line that put stock on the shelf has its cost layer.**

### Documents that ended
- **No void, canceled or deleted document still counts in a balance.** Its balance, its ledger rows and its
  payments must be gone or given back, and so must the erosion records WebClerk worked out from its figures (the
  margin and discount it lost, a payment's carrying cost and exchange loss): a document worth nothing lost nothing.
  The cash, period and commission reports leave an ended document out by what it is, so there is nothing stored
  for the check to find there.
- **No void, canceled or deleted document still holds goods it moved.** Advice: the money is right, the stock is
  out of place.
- **No void, canceled or inactive document still stands posted.** Advice: it is in the general ledger and cannot
  be opened to be reversed until its status is set back.

### Costs on open lines
- **No open line is at cost 0 while its item has a cost.** Advice. A line at 0 receives or builds at nothing.
  A count or adjust line that found no stock is not listed: what it took out is valued from the layers.

### Recorded changes waiting
- **Every recorded stock or cash change has been applied.** A change is listed once it has waited ten minutes.
- **No cash application is marked processed without having been applied.**
- **No ledger refresh is left unconfirmed.** Advice.

### Money: payments, documents, ledger and stored balances
- **Each payment's available equals its amount less what is applied and refunded.**
- **No payment has more applied than it holds.**
- **Every refund on a posted payment has its journal entry.**
- **Each customer's invoices, payments and ledger agree with one another.**
- **Each vendor's receipts, payments and ledger agree with one another.**
- **Each invoice's received equals the payments applied to it.**
- **Each invoice's adjusted equals the discounts and write-offs applied to it.**
- **Each invoice's balance equals its total less received and adjusted.**
- **Each receipt's paid equals the payments applied to it.**
- **Each receipt's balance equals its total less paid.**
- **Every invoice and receipt has terms that can be read.** The terms say how many instalments the ledger holds.
- **Each invoice and receipt has the ledger rows its terms call for.**
- **Each document's ledger rows add up to its balance.**
- **Each customer's and vendor's ledger equals their unpaid documents less their payments not yet applied.** The
  ledger carries what its documents are worth and has no value of its own.
- **No ledger row stands for a record that is gone.**
- **A payment that names no customer is on its invoice's customer's account.**
- **Each customer's and vendor's stored balances equal their records.** The financial panel and the credit check
  read the stored due, aging, unapplied cash and net.
- **No money is applied to a payment or document that is gone.**

### General ledger
- **The inventory accounts equal the posted stock at its cost.** The balance of the inventory accounts against
  every posted stock movement at its layer's cost, less what posted documents took short.
- **No manual entry on the inventory accounts stands against the stock.** Advice. An entry accounting typed is
  named, and what it alone explains is no fault.
- Beside these the check reports, and does not judge, what stands in received-not-billed: goods received that no
  vendor bill has cleared yet, and landed cost someone else bills. It reads the account the company profile gives
  the role `received_not_billed` (`config.gl_defaults.received_not_billed`), the account a receipt posts to, so a
  chart with its own account numbers gets the same figure.

### Packages
- **Every package names an order that is there.**
- **Every package that names an invoice names one that is there.** Advice.
- **No order line has more invoiced than was ordered.**
- **No order line has more in packages than was ordered.** Advice: right when goods were credited and packed again.

### The check itself
- **Every figure the checks read is a number.** A record holding something else where a figure belongs is listed and
  was not compared. The run is then "Not verified": an unreadable figure is never counted as 0.

## For whoever keeps the program

- The checks: `apps/core/services/balance_checker.py`. The one entry is `check_balances()`.
- The plain words and the coaching sentence of each kind of difference: `EXPLAINED` in that file, beside the
  checks. Add a kind there when a check writes a new one; `tests/test_balance_check_report.py` fails until you do,
  and until its name is in this file.
- The page: `apps/core/services/balance_report.py`. The Report record is `RPT-BALANCE-CHECK` in
  `init-bundle.json` and `demo-bundle.json`.
- Each run is in the Log (purpose `report-use`: who, when in UTC, how many findings) and on the report's own
  record of use.
