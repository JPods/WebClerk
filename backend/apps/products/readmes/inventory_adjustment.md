# Inventory adjustment
**Built:** 2026-12-29 (Q847)

Use this when what is on the shelf, or what it is worth, is not what WebClerk says. You list the items, say what each should be and why, see the dollars by account, and complete it.

Start one from **Inventory Adjustment** in the side menu: it makes the adjustment and opens it at its own address, `/workorder/<id>`. (If you took it off your menu, put it back with the menu's picker, under Dashboards.) Or add a workorder and choose **Make it an inventory adjustment**. The older quantity-only page, Adjust Inventory, is gone.

It is a workorder of kind `count` with `restate` lines. Nothing moves until it is completed.

## One line

| `adjustment` | what it says |
|---|---|
| `on_hand`, `cost` | What the item has now. The server fills these; what you send is ignored. |
| `new_quantity` | What it should have. Or use `change` (such as -3). Not both. |
| `new_cost` | What one of them should cost. |
| `reason` | Why. |
| `account` | The account that takes the difference. |

Blank is not zero: a blank leaves the item as it is. `config.adjustment` on the workorder gives the `reason` and `account` for lines that have none. With no account anywhere, the difference goes to shrinkage. An item is on one line only.

An account must be active in the chart. Inventory, receivable, payable, cash and tax accounts are refused: records of their own keep their balances.

## What it does to the dollars

An item with 10 on hand at 4.00:

| change | inventory | the line's account |
|---|---|---|
| quantity to 7 | credit 12.00 (3 × 4) | debit 12.00 |
| cost to 5 | debit 10.00 (10 × 1) | credit 10.00 |
| quantity to 12 and cost to 5 | debit 20.00 (12 × 5 − 10 × 4) | credit 20.00 |

Stock taken out leaves the layers by the item's costing method (average takes the oldest first), at the cost of those layers. A new cost is the cost of everything left, under every method. Stock that came on a receipt keeps its lot, its serial batch and its receipt when its cost changes.

If on hand is below zero, what comes in fills the shortage first, as a receipt does. An adjustment cannot leave less than zero.

## Preview, then complete

- `POST /wcapi/workorder/<id>/adjustment_preview/` returns `accounts` (debit and credit by account), `lines`, what is still `missing`, and a `stamp`. It writes nothing.
- `POST /wcapi/workorder/<id>/complete/` with `{"stamp": "..."}` does exactly that. If the stock, a cost or a line changed since, it refuses and nothing is done: preview again.

Any role that may complete a workorder may change quantities. If that role is not accounting or admin, the stock moves and the entry waits for accounting to journalize it. A line with a new cost is completed by accounting or an admin.

To correct a completed adjustment, make another one.

## From a spreadsheet

1. On the item list, select the items and run the report **Inventory Adjustment List**. It asks whether to list each item's parts (BOM) beneath it, one level.
2. Fill in the blank columns.
3. Have the file made into a bundle outside WebClerk, which reads no spreadsheet. Keep only the rows you filled in.
4. Import the bundle (preview, two approvals, import). The adjustment arrives **open**. Preview and complete it as above.

The bundle holds one record for the adjustment:

```json
{"records": [{
  "model_name": "workorder",
  "uuid": "5b0f8f0e-3a43-4d0c-9d55-0d6b1f5f7a01",
  "kind": "count",
  "config": {"adjustment": {"reason": "Year-end count", "account": "5300-scrap_shrinkage"}},
  "lines": [
    {"uuid": "5b0f8f0e-3a43-4d0c-9d55-0d6b1f5f7a02", "line_type": "restate",
     "_points_to": {"item": "<the item's uuid, from the file>"},
     "adjustment": {"new_quantity": 7}},
    {"uuid": "5b0f8f0e-3a43-4d0c-9d55-0d6b1f5f7a03", "line_type": "restate",
     "_points_to": {"item": "<another item's uuid>"},
     "adjustment": {"new_cost": 5, "reason": "New price from the vendor", "account": "5310-inventory_cost_variance"}}
  ]}]}
```

A line's `adjustment` holds what the table above lists: `new_quantity` or `change` (not both), `new_cost`, `reason`, `account`.

Every uuid of the record and its lines is a new one you make. A record sent again with the same uuids changes the adjustment while it is still open (planned, and not yet completed); it does not add a second one. Once the adjustment is held, locked, completed, closed, canceled or journalized, the record is refused and the status it has stays: send it with new uuids to make another adjustment. A workorder of any other kind or with any other line type is refused.
