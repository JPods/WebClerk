# Transactions App

> Core transaction management module for CommerceExpert - handles all business documents including orders, invoices, quotes, purchases, work orders, and requisitions.

---

## 📁 Directory Structure

```
transactions/
├── components/           # AddCashDialog, ShoppingCart, SpreedlyCardForm, TransactionItemSearch
│   ├── detail/           # The parts of a document's form (see its README)
│   ├── panels/           # Line panels: inventory, margin, commission, landed cost, contacts, spec
│   └── print/            # Print styles
├── hooks/                # useCashApplication
├── models/cash/          # Cash service and types
├── pages/                # ApplyCash, WorkOrderWindow
├── services/             # Line lists, line pricing, the preview of the totals
├── types/                # transactionTypes.ts
└── utils/                # Line identity, the document a conversion made
```

Every document opens on one form, `src/components/common/DbForm.tsx`, at `/{model}/:id`. What it shows comes from
the model's layout (`config.layout.form.default`), so there is no page file per document type.

---

## 🏗️ Architecture

### Transaction Hierarchy

```
┌─────────────────────────────────────────────────────────────────┐
│                    TransactionBaseModel (wc3)                   │
├─────────────────────────────────────────────────────────────────┤
│  SALES SIDE              │  EXECUTION SIDE                      │
│  ─────────────           │  ───────────────                     │
│  • Quote              │  • Purchase Order                    │
│  • Sales Order           │  • Work Order                        │
│  • Invoice               │  • Requisition                       │
│                          │  • Receipt                           │
└─────────────────────────────────────────────────────────────────┘
```

### Sales vs Execution Transactions

| Aspect          | Sales (Order, Invoice, Quote) | Execution (Purchase, WorkOrder) |
| --------------- | -------------------------------- | ------------------------------- |
| Primary Value   | `price.unit`                     | `cost.unit`                     |
| Customer/Vendor | Customer linked                  | Vendor linked                   |
| Flow Direction  | Outbound                         | Inbound                         |

---

## 📦 Types

`types/transactionTypes.ts` holds the shapes the screens read: the document, its lines, totals, finance, links and
comments. The backend's models decide what a document has; when the two disagree, the backend is right.

---

## ⚙️ Services

### `lineItemService.ts`

Which lines of a document are live, removed or saved: `getActiveLines`, `getRemovedLines`, `isPersistedLine`.
It computes no money.

### `totalsCompute.ts`

The browser's preview of the server's totals: extended amounts, discounts, tax and margin. The server's figures
are the ones saved.

---

## 🔄 API Integration

Uses the **wcapi SDK** for all backend communication — never per-model REST routes:

```typescript
import { getRecord, saveRecord, saveTransactionWithLines, deleteRecord } from '@/api/wcapi';

// Unified wcapi endpoints (all transactions route through these)
GET    /wcapi/<model>/<id>/                       // Fetch
POST   /wcapi/<model>/  ·  PUT /wcapi/<model>/<id>/   // Create / update (a document's lines ride in `lines`)
DELETE /wcapi/<model>/<id>/                        // Delete
```

> A receipt saves the same way as the other documents.

---

## 🎯 Usage Examples

### Using Line Item Service

```tsx
import { getActiveLines, getRemovedLines } from "../services/lineItemService";

const live = getActiveLines(lines);       // still on the document
const removed = getRemovedLines(lines);   // deleted by the next save
```

---

## 🔗 Backend Reference

Corresponds to wc3 `apps/transactions/`:

- `models/base_transaction_model.py` - TransactionBaseModel
- `models/base_line_model.py` - BaseLineCore, which every line model extends
- Common mixins in `common/models.py`
