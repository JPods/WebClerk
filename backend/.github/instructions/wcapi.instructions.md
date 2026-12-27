# WCAPI Instructions — Transaction Save & Pending System

These instructions supplement `copilot.instructions.md` with details specific
to the WCAPI save endpoints, the transfer pipeline, and the Pending inventory
system.

---

## One Save Path

| Endpoint | View | Service | Purpose |
|----------|------|---------|---------|
| `POST /wcapi/<model>/`, `PUT\|PATCH /wcapi/<model>/<id>/` | `ModelChannelView` in `apps/core/views/channel_view.py` | `save_record()` in `apps/core/services/save.py`; lines in `save_line_processing.py`; document hooks in `apps/transactions/behaviours.py` | Every save, a document with its lines included. |

---

## Universal Remaining Formula

All quantity updates across the codebase use the **same** formula:

```
remaining = active − Σ(child lines' active)
```

When a line has no children, `remaining = active`. When a line is marked complete, `remaining = 0`.

**Field roles**:

| Field | Meaning | Who sets it |
|-------|---------|-------------|
| `staged` | Quantity received from parent (frozen after creation) | Transfer code |
| `active` | The user's working quantity — **never modified by the system** | User / R25 |
| `remaining` | Quantity still available for child transfers | Computed from the saved child lines by `apps/transactions/services/line_parent.py` |

The sum is read from the child lines each time; it is not stored on the parent line.

### Effective Transfer Quantity (Critical)

Transfer validation (`check_transfer` in `apps/transactions/behaviours.py`, the documents'
`before_save`) reads `quantity.active` only — `staged` is a creation snapshot and
`placed`/`actioned` are retired.

Why:
- `active` is the user's current edited value and is authoritative for pending math.
- `staged` is the transferred snapshot from the source line.

Example:
- Source order line transferred with `staged=7`
- User edits invoice line to `active=4` before save
- The line's Pending uses 4 (not 7) for `on_in` and `on_hand`, and the order line releases 4 from `on_so`.

---

## Conversion

One path makes a document from another: `POST /wcapi/<source>/<id>/to_<target>/`, run by
`convert_record()` in `apps/transactions/services/convert/convert.py`. It builds the target from the
source's lines and saves it once through `save_record()`.

A child line names its parent line in `refs.source` (`order_line_id`, `quote_line_id`,
`purchase_line_id`). `line_parent.py` recomputes the parent line's `remaining` each time a child line is
saved or deleted, so an edit to a child's `active` needs no separate step. Only quote→order,
quote→invoice, order→invoice and purchase→receipt consume the source; any other conversion is history.

### Line Number Assignment

`line_number` is a scalar `IntegerField` on every line (via `BaseLineCore`).
`line_increment` is a counter on every transaction header (via `TransactionBaseModel`, default `10`).

In the door's line engine (`apps/core/services/save_line_processing.py`):

1. Before the line loop, read the header's `line_increment`
2. Give each **new line** with no `line_number` the next value, and add 10
3. After all lines, save the next value back to the header's `line_increment`

The backend `BaseLineCore.save()` also auto-assigns `line_number` from `parent.line_increment` when `line_number == 0` (fallback for non-transaction-save paths).

R25 uses `lineKey(line, idx)` → `line.id ?? line.line_number ?? idx` for stable line identity in state handlers.

### Pending Data Structure

Each line's save or delete calls `post_line_change()` in `apps/transactions/services/line_door.py`. It
works out what the line holds in each bucket after the save, less what it held before, and writes one
Pending when that difference is not zero:

```python
{
    "purpose": "inventory-line-add",     # written for adds, changes and deletes alike
    "model_name": "item",
    "record_id": 243,                    # the item
    "changes": {"item_id": 243, "reason": "...",
                "on_in": 3.0, "on_hand": -3.0},      # buckets; a stock layer when one is made
    "config": {"line_model": "...", "line_id": 8, "source_type": "invoice", "source_id": 38,
               "line_quantity": {"before": 0, "after": 3}},
}
```

| Line | Holds |
|------|-------|
| Quote, order, purchase, workorder | `on_qt` / `on_so` / `on_po` / `on_wo` = the line's `remaining` (a quote's is weighted) |
| Invoice | `on_in` +`active`, `on_hand` −`active` |
| Receipt | `on_rc` +`active`, `on_hand` +`active` |

This holds for every line type. A save that names its fields and leaves out quantity and item moves nothing.

### Duplicate Prevention

The line door is the only writer, and it writes a difference. Saving a line again with nothing changed
writes no Pending, so no flag or duplicate check is needed.

### Transfer Flow (Order → Invoice)

1. R25 calls `POST /wcapi/order/<id>/to_invoice/`.
2. The server saves the invoice with its lines. Each invoice line writes its Pending: `on_in` up, `on_hand` down.
3. Each order line's `remaining` falls, and the order line writes its own Pending: `on_so` down.
   Its status becomes "transferred" when its children consume all of it.

The order is not deactivated.

### Security level

A new line takes its document's `security_level`. When the document's level changes, its lines follow; a line
set stricter than its document keeps its own level. `manage.py lines_take_document_level` lists older lines
still at 0, and writes only with `--apply`.

---

## Dispatch & Processing

A Pending tries to apply itself when it is created (`Pending.try_apply`). When the item is locked it stays open.

After a save with lines commits, `dispatch_pending_processing()` in `apps/products/dispatch_pending.py` runs once:

1. Checks for a live Celery worker (cached 60s in Redis)
2. If alive → `apply_async()` with 2s countdown
3. If no worker → processes inline synchronously

Celery Beat also kicks the processor every 30s as a safety net.

The processor is `process_line_item_pending()` in `apps/transactions/services/inventory_pending_process.py`.

---

## Label Policy (Copilot + Alice)

For debugging consistency in all generated/admin UI outputs:

- Use exact schema names and exact case for all scalar labels.
- For object/JSON-derived labels, use the exact key name with a leading dot (`.on_hand`).
- Do not capitalize, title-case, prettify, or humanize labels.
- Apply this rule everywhere (list headers, detail labels, exports, and generated config).

## Readme Action Header Policy (Copilot + Alice)

When creating or updating operational readmes/playbooks in this domain, include this block at the top (right under the title):

```text
Action:
Function:
Frequency:
Process:
```

Keep each value short and execution-oriented.

- `Function:` should name the concrete callable when one exists, such as a function, service method, management command, task, endpoint, or script.
- If no single callable exists, `Function:` should name the owning subsystem or process owner.

---

## Pending as Compensating Transactions (Cross-Domain)

The inventory pending pattern above is one instance of a broader architectural
pattern: **Pending as compensating transactions**. The same `Pending` model is
used for ledger sync (`purpose='ledger-sync'`) and will be adopted for other
domains where record contention or transient failures can cause data drift.

Key rules for all Pending domains:
- Happy path creates AND processes the Pending in the same request cycle
- Failure leaves `dt_processed=0` for Celery to retry. `ledger-sync` is the exception: it is written
  processed, in one transaction with the ledger it records, and a failure refuses the save
- Processors must be idempotent (running twice = same result)
- Stamp the source record with sync metadata when possible (e.g. `invoice.metadata.ledger.dt_sync`)
- Never delete processed Pendings — they serve as audit trail

See `architecture/pending-architecture.md` in the published readmes for the full pattern.
