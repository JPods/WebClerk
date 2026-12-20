# Copilot Instructions — WebClerk3 (wc3)

These instructions govern AI-assisted development in the **WebClerk3** Django backend.
Read them fully before generating or modifying any code.

---

## 1. Project Identity

| Key | Value |
|-----|-------|
| Alias | **wc3** |
| Stack | Django 5.2 · Python 3.13 · PostgreSQL · Redis · Celery |
| Frontend | React2025 (**r25**) — `frontend/`, beside `backend/` in this repository |
| Legacy | 4D Sources (**wc2**) + Vue 2020 — where the business rules came from; their code is not in this repository |
| Ports | wc3 → `localhost:8000`, r25 → `localhost:5173` |

---

## 2. Architecture at a Glance

### Composable Model Hierarchy

All models inherit from a layered mixin system in `common/models.py`:

```
BaseModel
├── CoreModel          (identity, timestamps, version, comments, config, status)
├── ActionsMixin       (next-step tracking)
├── MetadataMixin      (historized metadata, flags)
├── RefsMixin          (keywords, tags, links — refs.links for denorm snapshots)
├── KeywordsMixin      (async keyword extraction)
├── PrefsMixin         (user preferences)
├── HealthMixin        (data quality scores)
├── LifecycleMixin     (archive flag — reversible; there is no soft delete)
├── UniversalDictMixin (stable serialization)
└── AtomicJSONMixin    (partial JSON updates)
```

Transaction models extend `TransactionBaseModel` → `BaseModel` with totals, status, and flow fields.

### Delete

A record is deleted outright, through one door: `apps/core/services/delete.py`. The delete issues the Pendings
that account for the inventory and cash it held. A guard refuses a journalized or reconciled document.

### Unified API Gateway (wcapi)

All CRUD routes through one channel — do **not** create per-model REST views:

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/wcapi/<model>/` | GET | List records; filters go flat in the query string, and one the server cannot apply is refused (400) |
| `/wcapi/<model>/<id>/` | GET | One record |
| `/wcapi/<model>/` | POST | Create |
| `/wcapi/<model>/<id>/` | PUT, PATCH | Update |
| `/wcapi/<model>/<id>/` | DELETE | Delete |
| `/wcapi/<model>/<id>/<command>/` | POST | Run a command, such as `to_invoice` |
| `/wcapi/_manage/` | POST | Administrative operations |

Models must be registered in `apps/core/constants/model_registry.py` to be accessible.

### Folder Structure

```
apps/
├── accounts/        # GL, ledgers, currencies, tax, terms, audits
├── ai_assistant/    # Alice: notes, search feedback, the document index
├── communications/  # email, phone, address, domain + verification
├── conversion/      # bringing data in from other systems
├── core/            # contact, action, setting, report, pending; the wcapi channel and the save and delete doors
├── docs/            # documents, tags, questions and answers
├── jpods/           # JPods trip prices, stations and invoices
├── orgs/            # OrgBase (customer, vendor, manufacturer, rep, employee)
├── products/        # item, catalog, inventory, warehouse, bill of material
├── support/         # campaigns
├── sync/            # connections, bundles, external integrations
├── transactions/    # quote, order, invoice, purchase, receipt, requisition, workorder, cash + lines
└── webserving/      # a local business directory with its own database; no WC3 base models
```

Business logic lives in each app's `services/` package. Shared logic goes in `common/`.

---

## 3. Naming Conventions (STRICT)

### Model Names vs Table Keys

| Context | Convention | Example |
|---------|-----------|---------|
| API requests (`model_name`) | **singular** snake_case | `invoice`, `order_line` |
| Registry table keys / collections | **plural** snake_case ending in 's' | `invoices`, `order_lines` |
| Python class | PascalCase singular | `Invoice`, `OrderLine` |
| Related data buckets in responses | **plural** under `data.related` | `data.related.invoice_lines` |

### Canonical Renames (ENFORCED)

Legacy names are **banned** in new code. `backend/tools/check_renamed_models.sh` looks for them; run it by hand:

| Banned Legacy Name | Canonical Name |
|-------------------|---------------|
| `sales_order` / `SalesOrder` | `order` / `Order` |
| `sales_order_line` / `SalesOrderLine` | `order_line` / `OrderLine` |
| `purchase_order` / `PurchaseOrder` | `purchase` / `Purchase` |
| `purchase_order_line` / `PurchaseOrderLine` | `purchase_line` / `PurchaseLine` |
| `location` (as model name) | `address` / `Address` |

Legitimate uses of "location" (warehouse position, DRF param, display fields) are not affected.

### General Casing

- Python: `snake_case` for variables, functions, fields; `PascalCase` for classes
- TypeScript / React: `camelCase` for variables / functions; `PascalCase` for components / types
- Values join words with a hyphen (`in-progress`); names join them with an underscore (`order_line`)
- Date/time fields: prefix `dt_` (e.g., `dt_created`, `dt_modified`)
- FK columns: `{model_name}_id` format in database/API (e.g., `invoice_id`, `org_id`)

### Label Rendering Policy (STRICT)

- For admin, list, detail, and table labels: use the **exact schema field name and exact case**.
- Never title-case, capitalize, prettify, humanize, or auto-transform schema labels.
- Scalar fields must render as exact schema names (example: `dt_modified`, `invoice_id`).
- Object/JSON-derived keys must render with a leading dot and exact key name (example: `.on_hand`, `.margin_pc`).

### ForeignKey Naming — `_id_id` Prevention (CRITICAL)

Django auto-appends `_id` to the Python field name to create the DB column.
If you name a field `invoice_id = models.ForeignKey(...)`, the DB column becomes `invoice_id_id`.

| Python field name | DB column (auto) | Correct? |
|-------------------|-------------------|----------|
| `invoice` | `invoice_id` | **YES** |
| `org` | `org_id` | **YES** |
| `invoice_id` | `invoice_id_id` | **NO — BANNED** |

**Rules:**
- Name FK fields **without** the `_id` suffix: `invoice`, `term`, `org`, `gl_account`
- Django auto-creates `invoice_id` as the raw-ID accessor and DB column
- Use `db_column='invoice_id'` only when renaming an existing column (it's redundant but safe for documentation)
- In queryset filters: `Ledger.objects.filter(invoice_id=val)` is correct — this references the DB column, not the field name
- In constructors: `Ledger(invoice=obj)` (object) or `Ledger(invoice_id=pk)` (raw ID) — both correct

---

## 4. API Response Envelope (MANDATORY)

Every JSON response **must** use this envelope. Never return bare data.

```jsonc
{
  "status": "success" | "fail" | "error",  // from the HTTP code
  "code": 200,                             // mirrors the HTTP status
  "message": "",                           // human-readable, may be empty
  "data": { ... } | [ ... ] | null,        // payload; a list's rows are data.results, with data.total
  "error": null | {
    "code": "machine_code",                // stable snake_case identifier
    "details": { ... } | null
  }
}
```

Key rules:
- HTTP 2xx → `status: "success"`, `error: null`
- Paging lives under `data` (`results`, `total`, `limit`, `offset`); there is no `meta`
- HTTP 4xx → `status: "fail"` for client/validation errors (never "error")
- HTTP 5xx → `status: "error"`
- Version conflicts → HTTP 412, `error.code: "version_conflict"`
- Related/nested data → always under `data.related`

Use `common/api_responses.api_response()` to construct responses.

---

## 5. JSONB Fields & Deep Merge

Models have JSONB columns for schema-less extension: `metadata`, `refs`, `prefs`, `comments`, `config`, `actions`.

- **Deep merge on save** — do not overwrite entire JSONB; use `AtomicJSONMixin` helpers (`atomic_json_set`, `atomic_list_append`)
- **Size limits** (bytes, in `common/models.py`) — metadata 128000, prefs 96000, refs 64000, config 64000, actions 32000; one save may send 15000 for one field, so send the change, not the record
- **Relationships** → store in `refs.links`, by model: `{"related_model": [{"id": 1, ...}, ...]}`
- **Denormalization** — `refs.links` entries are hydrated to dicts on save. The fields copied are the linked model's `DENORM_FIELDS`, or `common/denorm_registry.py` for a model that has none; never hard-code field lists elsewhere

---

## 6. Transaction System

### Document Types

| Type | Direction | Lines Model | Flow |
|------|-----------|------------|------|
| Quote | Sell | `QuoteLine` | quote → order |
| Order | Sell | `OrderLine` | order → invoice |
| Invoice | Sell | `InvoiceLine` | terminal |
| Purchase | Buy | `PurchaseLine` | purchase → receipt |
| Work Order | Exec | `WorkOrderLine` | standalone |
| Requisition | Internal | `RequisitionLine` | requisition → purchase (its lines are refused for now; the server says so) |

### Calculation Authority

- **Backend is authoritative** for all saved totals
- Frontend shows optimistic estimates; syncs on save
- Line changes trigger header recalc atomically
- Rounding: 2-decimal precision for currency, percentage fields

### Key Data Structures

Lines carry `quantity`, `price`, `cost`, `tax` as JSONB dicts with sub-fields (`unit`, `extended`, `discount_percent`, etc.).
Headers carry `totals` and `finance` JSONB dicts aggregated from lines.

### Line Identity — `line_number` / `line_increment`

- **`line_number`** — `IntegerField(default=0, db_index=True)` on `BaseLineCore`. A stable, non-PK line identifier assigned in increments of 10.
- **`line_increment`** — `IntegerField(default=10)` on `TransactionBaseModel`. Tracks the next value to assign.

Auto-assignment (two paths):
1. **`apps/core/services/save_line_processing.py`** — reads `header.line_increment` before the line loop; assigns to new lines with `line_number == 0`; persists the bumped counter after the loop.
2. **`BaseLineCore.save()`** fallback — if `line_number == 0` on save, reads `parent.line_increment`, assigns, bumps, and saves the parent.

R25 uses `lineKey(line, idx)` → `line.id ?? line.line_number ?? idx` for stable React state identity: an id is unique, and two lines can share a line number.

---

## 7. Testing Requirements

### Running Tests

```bash
pytest -q                        # full suite
pytest -q -m fast                # fast subset
pytest -x                        # stop on first failure
pytest -k "test_name"            # single test by name
pytest -q -m "integration"       # integration tests
```

### Environment

- Tests run on Postgres, in their own test database (`WC_TEST_DB_NAME`); `USE_SQLITE_TEST=1` runs them on SQLite
- Settings module: `DJANGO_SETTINGS_MODULE=webclerk3_api.settings`

### Test Conventions

- Place test files under `tests/` prefixed with `test_`
- Favor focused unit tests; integration tests only when necessary
- Always assert the response envelope contract
- Use optimistic concurrency pattern: fetch → note version → update with `If-Match` → expect 412 if stale
- Markers are declared in `pytest.ini` (`smoke`, `envelope`, `schema`, `wcapi`, `domain`, `integration`, `slow`, `hooks`, `fast`, `unit`, `bill_of_material`); an undeclared one is an error
- Coverage threshold: ≥40% (`--cov-fail-under=40`)
- **Always add/adjust tests alongside code changes** before pushing

---

## 8. Code Generation Rules

When generating or modifying code, follow these rules:

### Do

- Route all data operations through wcapi endpoints — never create per-model REST views
- Use `model_name` (singular) in API calls, never table names or plurals
- Check `model_registry.py` before referencing a model — it must be registered
- Use the composable mixin system — inherit from `BaseModel` or `TransactionBaseModel`
- Place business logic in `apps/{app}/services/`; shared logic in `common/`
- Use Celery for async side-effects (keyword refresh, email sends, sync)
- Use `refs.links` for cross-model relationships
- Get denorm field lists from `get_denorm_fields()` in `common/denorm_registry.py` — never hard-code
- Delete through the delete door (`apps/core/services/delete.py`); `is_archived` is how a record is set aside
- Store all times in UTC, as epoch milliseconds in `dt_*` fields
- Return all API responses through the standard envelope
- Use `select_related` / `prefetch_related` for query optimization
- Always paginate list endpoints with `limit`/`offset`
- Include version bumps on save (optimistic concurrency)

### Don't

- Don't duplicate the `/wcapi` prefix (check `VITE_API_URL` in r25)
- Don't use legacy model names (`sales_order`, `purchase_order`, `location` as model)
- Don't store large documents in the database — save file paths instead
- Don't overwrite entire JSONB fields — use deep merge / atomic operations
- Don't bypass `model.save()` for bulk updates without scheduling a backfill
- Don't add top-level keys outside the response envelope
- Don't use UUIDs except for sync records between databases
- Don't return HTML from API endpoints (JSON only, except explicitly whitelisted pages)
- Don't create sandbox experiments without a dated cleanup note

---

## 9. Save Hooks & Transaction Save Flow

### Save Hooks

Pre/post save logic a user adds lives on a `Report` record in `config.hooks`, run by
`apps/core/services/report_hooks.py`. Its `point` names the model and the moment: `<model>~save_pre` (before the
save, may stop it) or `<model>~save_post` (after). A hook is data — rules, not code.

This allows customization without code deployment. Check existing hooks before adding inline logic.

### One Save Path

Every save — a plain record or a document with its lines — is the REST channel:
`POST /wcapi/<model>/` creates, `PUT|PATCH /wcapi/<model>/<id>/` updates. Both end in the
door, `apps/core/services/save.py` `save_record()`:

```
authorize → assign → code before → user before → persist
  → lines (apps/core/services/save_line_processing.py — each line's door writes its Pending)
  → flush (the document's totals, and an invoice's ledger, once)
  → code after → user after
```

A document's own work is its code hooks (`apps/transactions/behaviours.py`): the
transfer-quantity and stock checks run in `before_save`; erosion detection in
`after_save`. `/wcapi/transaction/save/` and `save_transaction_with_lines()` were deleted
2026-09-24 (plan: Allie `readmes/assessments/2026-09-24-one-route-per-verb.md`).

### Pending Record Rules (Inventory)

- **One writer** — each line's save or delete calls `post_line_change()` in `apps/transactions/services/line_door.py`, for every line type
- **It writes a difference** — what the line holds after the save less what it held before; no difference, no Pending
- **Backend is authoritative** — quantity buckets are derived server-side, not from front-end data
- **Single dispatch** — one `dispatch_pending_processing()` call after the save commits, not per-line
- A Pending applies itself to `Item.quantity` when created; Celery applies those that found the item locked
- For transfers (e.g. order→invoice), the invoice line's Pending carries `on_in` and `on_hand`, and the order line's own Pending releases `on_so` as its `remaining` falls

### Line Security Level

A new line takes its document's `security_level`, and lines follow when the document's level changes. A line set stricter keeps its own level.

### Pending as Compensating Transactions (ARCHITECTURAL PATTERN)

The `Pending` model is used as a **compensating transaction mechanism** across the system — not just for inventory. When immediate consistency is blocked by record contention, user locks, or transient failures, a Pending record captures the intended operation as a command object that Celery retries until convergence.

**Core principle**: In the happy path the Pending is created AND marked processed in the same request cycle. It only becomes a retry command on failure. Either way it persists as an audit trail.

**When to use Pending**:
- Hot row contention (many writers to same record)
- Record locked by a user in read-write mode
- Cross-record consistency (two+ records must stay in sync)
- Transient failures (network blips, database timeouts)

**Design rules for new Pending domains**:
1. Define a `PURPOSE_*` constant for the purpose string
2. Create the Pending with full context in `changes` and `config` (command, not message)
3. Attempt immediate execution; mark processed on success
4. On failure, leave unprocessed for Celery to retry
5. Write an idempotent processor (running twice = same result)
6. When possible, stamp the source record with sync metadata so readers can detect drift without querying the Pending table
7. Never delete processed Pendings — they're lightweight audit records
8. One Pending per event, not per retry attempt

**Active domains**:

| Purpose | Domain | Processor |
|---------|--------|-----------|
| `inventory-line-add` | Item quantity — a line added, changed or deleted | `inventory_pending_process.py` |
| `inventory-qty-change` | Item quantity — a rebuild of the commitment buckets | `inventory_pending_process.py` |
| `ledger-sync` | Invoice ↔ Ledger ↔ Org balance | `ledger_sync_processor.py` |

**Long-tail risk detection**: Unprocessed Pendings older than a threshold are signals. Query `Pending.objects.filter(dt_processed=0, dt_created__lt=threshold)` to surface stuck operations, contention hotspots, and systemic issues.

**Deep-dive**: `architecture/pending-architecture.md` in the published readmes

### Ledger Sync Pipeline

When an invoice's total, terms or customer changes, its ledger is rebuilt once, with a `ledger-sync` Pending and a stamp on `invoice.metadata.ledger`. An invoice with a zero total and no money applied has no ledger row:

```
Invoice ledger rebuild
    │
    ├── Create/replace Ledger records from payment terms
    ├── Stamp invoice.metadata.ledger (entries + dt_sync=0)
    ├── Create Pending (purpose='ledger-sync')
    ├── Attempt update_org_balances(org)
    │       │
    │       ├── Success → stamp dt_sync=now, mark Pending processed
    │       └── Failure → both stay unprocessed for Celery
    │
    └── On any other exception → create retry Pending with reason
```

**Self-diagnosing metadata** (`invoice.metadata.ledger`):
- `dt_sync > 0` → fully synced, no action needed
- `dt_sync = 0` → ledger records written but org balance unconfirmed
- Key absent → ledger write itself may have failed

**Files**: `ledger_balance.py` (creation), `ledger_sync_processor.py` (retry), `apps/transactions/services/pricing/totals_compute.py` and `apps/transactions/signals.py` (callers)

---

## 10. Key File Locations

| Purpose | Path |
|---------|------|
| Base models & mixins | `common/models.py` |
| Denorm field registry | `common/denorm_registry.py` |
| API response helper | `common/api_responses.py` |
| Envelope middleware | `common/middleware/envelope.py` |
| Exception handlers | `common/exception_handlers.py` |
| Model registry | `apps/core/constants/model_registry.py` |
| WCAPI views | `apps/core/views/channel_view.py`, `apps/core/views/wcapi.py` |
| Save door | `apps/core/services/save.py`, lines in `save_line_processing.py` |
| Line door (inventory Pendings) | `apps/transactions/services/line_door.py` |
| Parent line quantities | `apps/transactions/services/line_parent.py` |
| Conversion | `apps/transactions/services/convert/convert.py` |
| Line item service | `apps/transactions/services/line_manage.py` |
| Aging rule | `apps/accounts/services/aging.py` |
| Pending dispatch helper | `apps/products/dispatch_pending.py` |
| Ledger sync processor | `apps/accounts/services/ledger_sync_processor.py` |
| Ledger balance + on_invoice_save | `apps/accounts/services/ledger_balance.py` |
| Line signals | `apps/transactions/signals.py` |
| URL routing | `webclerk3_api/urls.py` |
| Settings | `webclerk3_api/settings.py` |
| Tests | `tests/` (root) and `apps/*/tests/` |
| Readmes | `settings.DOCS_DIR` — the webclerk-site repository's `docs/` (published at webclerk.com/readmes) |
| AI document index | `DocChunk` rows in the database (rebuild with `index_docs --reset`) |

---

## 11. Documentation Practice

- The readmes are not in this repository. They are in the webclerk-site repository's `docs/` (`settings.DOCS_DIR`), published at webclerk.com/readmes; update them there when an architecture decision changes
- Machine-readable model data: `architecture/model-registry.json` and `architecture/model-fields.json` in that folder

### Readme Action Header Policy (Copilot + Alice)

For any new or substantially updated readme/playbook/runbook, place this block at the very top of the document (immediately under the title):

```text
Action:
Function:
Frequency:
Process:
```

Rules:
- Keep values concise and operational (what to do, why it exists, how often, and how to run it).
- `Function:` should name the concrete function, command, service, management command, task, or entry point when one exists.
- If there is no single callable, `Function:` should name the owning subsystem/service responsibility.
- This applies to docs authored by Copilot and to Alice-generated or Alice-maintained operational docs.
- If a readme lacks this header during an update, add it as part of the same change.

---

## 12. Where things are

Folders outside the backend are named once, in `settings.py`: `FRONTEND_DIR` (the React app, `../frontend`) and `DOCS_DIR` (the published readmes, the webclerk-site repository's `docs/`). Code reads those names; it never spells a path to another folder (`tests/test_locations.py`).

## 13. Instruction Files

These instructions have one copy, this file. Edit it here and commit it. The frontend's is
`frontend/.github/instructions/copilot.instructions.md`; a rule both sides follow is changed in both.

---

## 14. Session Context

When starting a coding session, establish:

1. **Which app/model?** (e.g., `transactions/invoice`, `products/item`)
2. **What task?** (new feature, bug fix, refactor, test)
3. **Which layer?** (model, service, view, serializer, test)

This helps scope changes correctly and avoid unintended side-effects across the modular architecture.

---

## 15. AI Agent Roles

| Agent | Identity | Role |
|-------|----------|------|
| **Copilot** | GitHub Copilot (primary) | Inline code generation, edits, terminal commands, orchestration |
| **Alice** | Subagent (research & multi-step) | Deep codebase search, complex analysis, autonomous multi-file research |

Alice is invoked via the subagent tool for tasks requiring broad codebase exploration
or multi-step research. She returns a single report. Use her when:
- Searching for a pattern across many files
- Auditing naming conventions, FK usage, or field consistency
- Investigating bugs that span multiple services
- Gathering context before a complex refactor

---

## 16. Legacy Reference Strategy

Two older systems are where many business rules came from: **wc2** (4D) and **vue2020** (Vue 2). Their code is not
in this repository. When a feature needs parity:

1. **Ask the user** before investing time in ambiguous or complex legacy areas — there is signal and noise
2. Extract the *business intent*, not the implementation — don't port 4D patterns into Python/Django
3. **Record valuable findings** in `legacy/` of the published readmes; its `00-legacy-reference-strategy.md` has the ground rules
4. Mark uncertain items with `⚠️ UNVERIFIED` so the user can confirm
