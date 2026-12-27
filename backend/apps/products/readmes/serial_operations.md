# Serial Number Tracking — Operations Guide
**Built:** 2026-07-04 | **Source:** WC2 Srl_* mining (21 files) | **WC2 had no API — built first in WC3**

---

## Overview

Serial numbers track individual units through their lifecycle: received from a vendor, issued to a customer, returned, serviced, scrapped. Every state change is appended to the serial's own `config.actions` (SerialLog was removed 2026-10-28; the serial carries its history). Warranty is calculated at issue time. Related records (Q&A, documents, actions) link via refs.

---

## Data Model

```
Serial
  ├── item FK              → which product this unit is
  ├── serial_ida           → the serial number
  ├── model_ida            → model number
  ├── status               → available | issued | pending-sale | referenced | returned | scrapped | in-service
  ├── warranty             → JSON: {days, dt_start, dt_end, started_by, shelf_life}
  ├── config               → JSON: {cost, dt_received, dt_issued, price, discount}
  ├── site                 → JSON: location/warehouse info
  ├── qr_code              → scannable code
  ├── refs.links           → customer, invoice, order: [link_entry] (2026-11-29); vendor_id, po_id still plain keys from receive (moves with the serial-on-receipt work)
  └── inventory_layer FK   → cost layer this unit came from

config.actions[] (one entry per event, Serial.log_action)
  ├── serial FK
  ├── action               → 'received', 'issued', 'returned', 'referenced', 'status_change:X→Y'
  ├── dt                   → epoch ms
  └── config               → JSON context: {vendor_id, invoice_id, reason, ...}
```

---

## Status Lifecycle

```
         receive_serial()
              │
              ▼
        ┌─────────────┐
        │  available   │
        └──────┬──────┘
               │
     ┌─────────┼─────────┐
     │         │         │
serial~issue│  reference_existing()
     │         │         │
     ▼         │         ▼
┌─────────┐    │   ┌────────────┐
│  issued  │   │   │ referenced │
└────┬────┘    │   └────────────┘
 serial~return  │
     ▼         │
  returned     │
               │
        change_status()
               │
               ▼
     ┌─────────────────┐
     │ scrapped/in-service │
     └─────────────────┘
```

---

## API Endpoints

All require a sign-in token. A serial is read and changed through the channel, like every record;
three older routes remain under `/wcapi/products/`. The routes for receive, reference, search,
warranty, issue and return under `/wcapi/products/` were removed on 2026-12-25: nothing called them.

| Method | Path | What It Does |
|--------|------|---|
| GET | `/wcapi/serial/`, `/wcapi/serial/{id}/` | List, search and read serials (the role's rows and fields) |
| POST | `/wcapi/serial/{id}/issue/` | Issue to a sale → status=issued, warranty starts (`serial~issue`) |
| POST | `/wcapi/serial/{id}/return/` | Return from a sale → status=returned (`serial~return`) |
| POST | `/wcapi/serial/{id}/stock/`, `/assign/`, `/claim/`, `/service/`, `/resolve/` | The other serial commands (`services/serial/`) |
| POST | `/wcapi/_manage/` action `create_serial_on_receive` | Receive a unit on a purchase → status=available |
| GET | `/wcapi/products/items/{id}/serials/` | List serials for an item (optional `?status=available`) |
| GET | `/wcapi/products/serials/{id}/history/` | The serial's config.actions, oldest first |
| POST | `/wcapi/products/serials/{id}/status/` | Generic status change with reason |

---

## Core Operations

### Receive on PO
```python
serial = receive_serial(
    item_id=250, serial_number='WIL-2026-0001',
    vendor_id=42, po_id=100, model_number='A1010',
    cost=Decimal('4.80'), warranty_days=365
)
# → status='available', refs.links.vendor_id=42, refs.links.po_id=100
# → config.actions: action='received', doc_type='purchase', doc_id=po_id, org_id=vendor_id, cost
```

### Issue to Sale — serial~issue
```python
POST /wcapi/serial/<id>/issue/  {customer_id: 55, invoice_id: 200, invoice_line_id?, warranty_months?: 12}
# → status='issued' (Serial.issue_on_invoice)
# → warranty dt_start / dt_end from warranty.days
# → refs.links.customer = [link_entry(customer)], refs.links.invoice = [link_entry(invoice)]
# → config.actions: 'Issued in invoice'
```

### Return from Sale — serial~return
```python
POST /wcapi/serial/<id>/return/  {reason?: 'Defective', warehouse_id?}
# → status='returned' (Serial.return_from_customer): waiting for inspection before it is sold again
#   (what makes it available again is Bill's to rule, 2026-11-29)
# → config.actions: 'Returned from customer', with what it waits for
```python
serial = reference_existing(
    item_id=250, serial_number='CUST-SN-999',
    customer_id=55, document_type='workorder', document_id=300,
    remaining_warranty_days=90
)
# → status='referenced', warranty starts with 90 days remaining
# → config.actions: action='referenced', doc_type, doc_id, org_id=customer_id
```

### Search
```python
# By serial number
results = search_by_serial_number('WIL-2026')

# All serials currently with a customer
results = search_by_customer(customer_id=55)

# All serials from a vendor
results = search_by_vendor(vendor_id=42)
```

### Warranty Monitoring
```python
# Expiring within 30 days
expiring = warranty_due(days_ahead=30)

# Already expired but still issued
expired = warranty_expired()
```

---

## DataBrowser Integration

### Spawn Links
When viewing a Serial in DataBrowser, the spawn bar shows:

```
Related: [History ↗] [Q&A ↗] [Documents ↗] [Actions ↗] [Customer ↗] [Vendor ↗]
```

Each button opens a new DataBrowser window filtered to related records:
- **History** → this serial's config.actions
- **Q&A** → QuestionAnswer linked via refs.links
- **Documents** → Document linked via refs.links
- **Actions** → Action linked via refs.links
- **Customer** → Contact who currently owns this serial
- **Vendor** → Contact who supplied this serial

### Item → Serials
When viewing an Item, spawn links include `[Serials ↗]` — opens all serials for that item.

---

## Warranty Model

Warranty is tracked at the serial level, not the item level:

| Field | When Set | Value |
|---|---|---|
| `warranty.days` | At receive (from item default or manual) | e.g., 365 |
| `warranty.shelf_life` | At issue (sale to customer) | `{days, dt_start, dt_end}`: the time the customer has to place the unit |
| `warranty.dt_start` | At issue; again at `serial~assign` in time | the end of the shelf life; the placement |
| `warranty.dt_end` | With `dt_start` | dt_start + (days × 86400000) |

Every date is UTC epoch ms (Bill, 2026-12-26). A save or a file that sends text, or seconds, is refused with what to
send. A day with no time is entered as 23:59 local time on that day.

On return: active dates cleared, `days` preserved. On re-issue: dates recalculated fresh.

For `reference_existing` (customer-owned units entering for service): warranty starts immediately with `remaining_warranty_days` as the window.

---

## Relationship Linkage (refs.links)

All relationships stored in `refs.links` — same pattern as everywhere in WC3:

```json
{
  "links": {
    "vendor_id": 42,
    "po_id": 100,
    "po_line_id": 201,
    "customer_id": 55,
    "invoice_id": 200,
    "invoice_line_id": 301,
    "order_id": 150
  }
}
```

Queryable via Django JSON lookups: `Serial.objects.filter(refs__links__customer__contains=[{'id': 55}])` (refs.links.<bucket> = [link_entry], 2026-11-29)

---

## What WC2 Had vs WC3

| WC2 | WC3 |
|---|---|
| 21 Srl_* methods, no API | 12 services + 9 API endpoints |
| Implicit cash-to-invoice via overloaded invoiceNum field | Explicit refs.links with named FKs |
| invoiceNum used as workflow sentinel (-3, -5) | Clean status field with named states |
| Floor-plan financing fields | Not ported (niche dealer feature) |
| WCapi_SerialNum = empty stub | Full REST API built first in WC3 |

---

## Files

| File | Purpose |
|------|---------|
| `apps/products/models/serial.py` | Serial model (log_action writes config.actions) |
| `apps/products/services/serial/` | Lifecycle operations |
| `apps/products/views/serial_views.py` | 9 API endpoints |
| `apps/products/urls.py` | URL routing |
