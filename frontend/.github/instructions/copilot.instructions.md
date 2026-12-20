# Copilot Instructions — React2025 (r25)

These instructions govern AI-assisted development in the **React2025** frontend.
Read them fully before generating or modifying any code.

---

## 1. Project Identity

| Key | Value |
|-----|-------|
| Alias | **r25** |
| Stack | React 19 · TypeScript · Vite · npm |
| Backend | WebClerk3 (**wc3**) — Django 5.2 on `localhost:8000`; `backend/`, beside `frontend/` in this repository |
| Legacy | 4D Sources (**wc2**) + Vue 2020 — where the business rules came from; their code is not in this repository |
| Ports | r25 → `localhost:5173`, wc3 → `localhost:8000` |

---

## 2. Architecture at a Glance

### Folder Structure

```
src/
├── api/               # Axios client, wcapi SDK, model name resolver
├── apps/              # Domain modules (common, communications, core, docs, orgs, products, support, transactions, utils)
├── components/        # Shared UI: common/ (DbForm and its parts), widgets/ (one per field type), cards/, form/, header/, print/, ui/
├── constants/         # App-wide constants
├── context/           # React context providers (windows, formatting, permissions, theme)
├── custom/            # A site's own pages and components; WebClerk updates never touch it
├── hooks/             # Shared hooks (useRecordForm, useDetailLayout, useDataBrowser ...)
├── icons/             # Icon components
├── layout/            # App shell, navigation, sidebar
├── pages/             # Route pages; admin/DataBrowser.tsx is every model's list
├── routes/            # Router.tsx, protectedRoutesConfig.tsx, recordRoutes.tsx
├── services/          # Shared services
├── store/             # Redux Toolkit store & slices
├── test/              # Test setup
├── type/              # Shared TypeScript type definitions
├── utils/             # General utility functions
└── validations/       # Zod schemas for the sign-in and contact forms
```

### The screens are data-driven

There is **no page file per model**. One form (`src/components/common/DbForm.tsx`) draws every record and one
browser (`src/pages/admin/DataBrowser.tsx`) draws every list. What they show comes from the model's definition: a
Setting with purpose `wc:model`, whose `config` holds the layout, the select lists and the defaults. To change a
screen, change the definition; do not add a Detail or List page.

### Key Libraries

| Purpose | Library |
|---------|---------|
| Record forms | `DbForm` + `useRecordForm` (no form library) |
| Sign-in and profile forms | `react-hook-form` + `@hookform/resolvers` + `zod` |
| Global state | `@reduxjs/toolkit` |
| HTTP | `axios` (via `src/api/axios.ts`) |
| Tables | `DataGrid` (`src/components/common/DataGrid.tsx`) and `DbColumns` |
| Icons | `react-icons/fa`, `lucide-react` |
| CSS | Tailwind utility classes |
| Testing | `vitest` + `jsdom` |

---

## 3. Unified API Gateway (wcapi)

All data operations route through wc3's **centralized wcapi endpoints** — never create per-model REST routes.

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/wcapi/<model>/` | GET | List records; a filter the server cannot apply is refused (400) |
| `/wcapi/<model>/<id>/` | GET | One record |
| `/wcapi/<model>/` | POST | Create |
| `/wcapi/<model>/<id>/` | PUT, PATCH | Update |
| `/wcapi/<model>/<id>/` | DELETE | Delete |
| `/wcapi/<model>/<id>/<command>/` | POST | Run a command, such as `to_invoice` |
| `/wcapi/_manage/` | POST | Administrative operations |

### SDK Functions (`src/api/wcapi.ts`)

All API files **must** import from `@/api/wcapi`:

```typescript
import { getRecords, getRecord, createRecord, saveRecord, deleteRecord } from '@/api/wcapi';
```

| SDK Function | Endpoint | Usage |
|-------------|----------|-------|
| `getRecords(model_name, params?)` | `GET /wcapi/<model>/` | List with pagination/filters |
| `getRecord(model_name, id)` | `GET /wcapi/<model>/<id>/` | Single record by ID |
| `createRecord(model_name, values)` | `POST /wcapi/<model>/`, then `PUT` | Create |
| `saveRecord(model_name, data)` | `PUT /wcapi/<model>/<id>/` | Update; `id` is required |
| `deleteRecord(model_name, id)` | `DELETE /wcapi/<model>/<id>/` | Delete |
| `getModelNames()` | `/wcapi/_model_list/` | Registry introspection |
| `getModelDetail(model_name)` | `/wcapi/_model_detail/` | Field metadata |

### Model Name Resolution

`resolveModelName()` in `src/api/modelNameResolver.ts` translates aliases to canonical names:

| Alias | Canonical |
|-------|-----------|
| `po` | `purchase` |
| `wo` | `workorder` |
| `bom` | `bill_of_material` |
| `product` | `item` |

RESTful path patterns (e.g. `transactions/order`) also resolve automatically.

### Calling the SDK

```typescript
import { getRecords, saveRecord } from '@/api/wcapi';

const orders = await getRecords('order', { limit: 50, offset: 0 });
await saveRecord('order', { id: 42, status: 'released' });
```

A file per model that only wraps these calls is not needed.

---

## 4. API Response Envelope (MANDATORY)

Every wc3 JSON response uses this envelope. Frontend code **must** expect it.

```typescript
interface ApiEnvelope<T = any> {
  status: string;      // 'success' | 'fail' | 'error'
  code: number;        // mirrors the HTTP status
  message: string;
  data: T;
  error?: any | null;  // { code, details }
}
```

Key rules:
- HTTP 2xx → `status: "success"`, payload in `data`; a list's rows are `data.results`, with `data.total`
- HTTP 4xx → `status: "fail"` (client/validation errors)
- HTTP 5xx → `status: "error"`
- Version conflicts → HTTP 412, `error.code: "version_conflict"`
- Related/nested data → always under `data.related` (plural keys)

---

## 5. Naming Conventions (STRICT)

### Model Names

| Context | Convention | Example |
|---------|-----------|---------|
| API `model_name` param | **singular** snake_case | `invoice`, `order_line` |
| Collections / related data keys | **plural** snake_case | `invoices`, `order_lines` |
| TypeScript interface | PascalCase singular | `Invoice`, `OrderLine` |
| React component and its file | PascalCase `.tsx` | `DbForm.tsx`, `LinkedRecordsPanel.tsx` |
| Service file | camelCase `.ts` | `cashApi.ts` |
| API function | camelCase | `getRecords`, `saveRecord` |
| CSS classes | Tailwind utilities | `className="flex items-center gap-2"` |

### Canonical Renames (ENFORCED)

Legacy names are **banned** in all new code:

| Banned Legacy Name | Canonical Name |
|-------------------|---------------|
| `sales_order` / `SalesOrder` | `order` / `Order` |
| `sales_order_line` / `SalesOrderLine` | `order_line` / `OrderLine` |
| `purchase_order` / `PurchaseOrder` | `purchase` / `Purchase` |
| `purchase_order_line` / `PurchaseOrderLine` | `purchase_line` / `PurchaseLine` |
| `location` (as model name) | `address` / `Address` |

### Deprecated Field Names

| Deprecated | Canonical |
|-----------|-----------|
| `dt_end` | `dt_completed` |
| `dt_updated` | `dt_modified` |
| `duration` | removed — compute from dates |

### General Casing

- Variables / functions: `camelCase`
- Components / types / interfaces: `PascalCase`
- Constants: `UPPER_SNAKE_CASE`
- Date/time fields from backend: `dt_` prefix (e.g. `dt_created`, `dt_modified`)
- FK fields from backend: `{model_name}_id` column format (e.g., `invoice_id`, `org_id`)

> **Django FK naming (wc3 backend rule):** The Django Python field is named
> **without** `_id` (e.g., `invoice = ForeignKey(...)`).
> Django auto-appends `_id` for the DB column (`invoice_id`).
> Naming a field with the `_id` would double it in the column — **this is banned**.
> The frontend always sees `{model_name}_id` in API payloads (the column name).

### Label Rendering Policy (STRICT)

- For admin, list, detail, and table labels: use the **exact schema field name and exact case**.
- Never title-case, capitalize, prettify, humanize, or auto-transform schema labels.
- Scalar fields must render as exact schema names (example: `dt_modified`, `invoice_id`).
- Object/JSON-derived keys must render with a leading dot and exact key name (example: `.on_hand`, `.margin_pc`).

---

## 6. Authentication & HTTP Client

### Token Flow

- **Access tokens: memory-only** — never stored in localStorage (XSS protection)
- **Refresh tokens: httpOnly cookies** — set by wc3 server
- On page reload, `bootstrapAuth()` acquires a fresh token from `/wcapi/token_refresh/`
- 401 responses trigger automatic token refresh with request queuing

### Axios Clients (`src/api/axios.ts`)

| Client | Purpose | Auth |
|--------|---------|------|
| `apiClient` | All protected API calls | Bearer token auto-injected |
| `authClient` | Token refresh only | `withCredentials: true` (cookies) |
| `notionClient` | Notion integration | Separate auth |

### Caching Rules

**`WCAPI = Database = NEVER HTTP-CACHED`**

- All `/wcapi/*` calls pass `{ cache: false }` — the axios wrapper enforces this
- Non-wcapi calls use session cache (`sessionStorage`, key prefix `wc_cache_v2:`)
- If you need to cache wcapi data, store it in JavaScript state (Redux, component state, context)
- Cache is cleared on logout via `clearTokens()` → `clearResponseCache()`

---

## 7. Environment Variables

All frontend env vars use `VITE_` prefix (Vite requirement).

| Variable | Example | Notes |
|----------|---------|-------|
| `VITE_API_URL` | `http://localhost:8000` | **Must NOT include `/wcapi`** — SDK appends it |
| `VITE_DATA_SET_KIND` | `live` | live, demo, training or dev (must match the backend's DATA_SET_KIND) |
| `VITE_DATA_SET_NAME` | `Development Server` | Display name |
| `VITE_DEBUG_BADGES` | `true` | Shows component-name badges |

---

## 8. Record Page Pattern

A record opens at `/{model}/:id`.

| Piece | File |
|-------|------|
| The list of record pages | `src/routes/recordRoutes.tsx` (`TRANSACTION_MODELS`, `DETAIL_MODELS`), read by the router and by the windows |
| The form | `src/components/common/DbForm.tsx` |
| The record, its edit copy and the save | `src/hooks/useRecordForm.ts` |
| The layout | `src/hooks/useDetailLayout.ts`, from `config.layout.form.default` of the model's `wc:model` Setting |
| The toolbar | `src/components/common/DetailToolbar.tsx` |
| One field | `src/apps/transactions/components/detail/FieldRow.tsx`, with the widgets in `src/components/widgets/` |
| The panels | `src/components/common/panelRegistry.tsx` |

- A record opens for reading; Edit starts the edit. A person whose preference `prefs.layout.detail.auto_edit` is true starts in edit.
- Whether a record may be edited comes from the layout's `edit_rules` and the journal, not from the page.
- To give a model a record page: add it to `recordRoutes.tsx` and give its definition a layout.
- To add a panel: register it in `panelRegistry.tsx` and name it in the layout.

---

## 9. Field Options, Defaults and Formats

The server's `wc:model` Setting is the source of truth. The frontend keeps no copy of its own.

| What | Where in the Setting | Read by | Edited in |
|------|----------------------|---------|-----------|
| Select lists (the label is shown, the value stored: `labelOfValue`, `ValueLabel`) | `config.selectlists.<field>` | `src/utils/fieldBehaviorsOf.ts`, `src/hooks/useModelBehaviors.ts` | `src/pages/admin/SelectListEditor.tsx` |
| Defaults | `config.defaults` | the server, on create | `src/pages/admin/DefaultsConsole.tsx` |
| Number and date formats | `config.defaults.formatting` | `src/utils/formatting.ts`, `src/utils/fieldFormatters.ts` | `src/pages/admin/DefaultsConsole.tsx` |

Never hard-code a list of options, a default or a format in a component. An empty date is shown empty, never as now.

---

## 10. State Management

| Data | Tool |
|------|------|
| Sign-in, company, config, loading, toasts | Redux Toolkit slices in `src/store/slices/` |
| A record being edited | `useRecordForm` |
| A list | `src/hooks/useDataBrowser.ts` |
| Sign-in and profile forms | `react-hook-form` + `zod`, schemas in `src/validations/` |
| Component-local state | `useState` |

Use the typed `useAppSelector` / `useAppDispatch` hooks from `src/store/hooks.ts`.

---

## 11. Transaction System (Frontend)

### Document Types

| Type | Direction | Lines Model | Flow |
|------|-----------|------------|------|
| Quote | Sell | `QuoteLine` | quote → order |
| Order | Sell | `OrderLine` | order → invoice |
| Invoice | Sell | `InvoiceLine` | terminal |
| Purchase | Buy | `PurchaseLine` | purchase → receipt |
| Work Order | Exec | `WorkOrderLine` | standalone |
| Requisition | Internal | `RequisitionLine` | requisition → purchase (its lines are refused for now; the server says so) |

### Calculation Rules

- **Backend is authoritative** for all saved totals
- Frontend shows **optimistic estimates** for real-time UX; syncs on save
- Rounding: use `dec()` in `src/apps/transactions/services/dec.ts` (2-decimal for currency); a float `Math.round` does not match the server
- Sales documents: `price` fields are primary
- Purchase documents: `cost` fields are primary

### Dirty Tracking on Save

Lines carry a `_dirty` flag:
- `_dirty: true` + no `id` → **create** new line
- `_dirty: true` + `id` → **update** existing line
- `_dirty: false` → **skip** (the server leaves the line as it is)
- `_delete: true` + `id` → **delete** the line

The server refuses a line key it does not know, and a stale line `version` (412).

### Item ID Immutability

`item_id` cannot change on existing lines. UI must prevent it; backend validates as backstop.

### Line Identity — `line_number` System

**Stable keys for React state handlers.** Every line carries a scalar `line_number` (auto-assigned by the backend in increments of 10). R25 uses two helpers from `@/apps/transactions/utils/lineHelpers.ts`:

| Helper | Returns | Purpose |
|--------|---------|--------|
| `lineKey(line, idx)` | `line.id ?? line.line_number ?? idx` | Stable identity for delete / update / duplicate handlers |
| `getNextLineNumber(lines)` | the highest `line_number` + 10 | Assign `line_number` to client-side new/duplicated lines |

**Rules:**
- Every handler that changes, deletes or duplicates a line **must** use `lineKey(l, i)` for identity: an id is unique, and two lines can share a line number.
- New lines added client-side get `line_number: getNextLineNumber(lines)` immediately.
- Transfer pre-population assigns sequential `line_number` values (10, 20, 30…).
- The backend persists `line_number` and returns it in the save response.

### One Save Path

| Action | Endpoint | SDK Function |
|--------|----------|-------------|
| Save a document with its lines | `PUT /wcapi/<model>/<id>/`, lines in `lines` | `saveTransactionWithLines(modelName, payload)` |
| Convert a document | `POST /wcapi/<source>/<id>/to_<target>/` | the Workflow list |

A receipt saves the same way as the other documents.

### Transfer Flow (Order → Invoice)

1. R25 posts the command `to_invoice` on the order.
2. The server builds and saves the invoice with its lines, and names each source line in `refs.source.order_line_id`.
3. Each invoice line writes its own Pending (`on_in`, `on_hand`). The order line's `remaining` falls, and it writes a separate Pending (`on_so`).

The order is not deactivated.

> **Backend is authoritative for pending creation.** Do not send pending-related fields from the frontend.

---

## 12. JSONB Fields & refs.links

Backend models carry JSONB columns: `metadata`, `refs`, `prefs`, `comments`, `config`, `actions`.

### `refs.links` — Related Record Source of Truth

`refs.links` stores **denormalized snapshots** of related entities as arrays (or a single dict for 1:1 org roles). This is the **authoritative source** for which records belong to a parent.

```jsonc
{
  "refs": {
    "links": {
      "customer": { "id": 42, "company": "Acme Corp", ... },       // 1:1 dict
      "contact":  [{ "id": 6, "display_name": "Jane", ... }, ...], // 1:N array
      "action":   [{ "id": 101, "ida": "101", "name": "Follow up" }, ...],
      "document": [{ "id": 55, "name": "PO.pdf" }, ...],
      "email":    [{ "id": 12, "email": "billing@acme.com" }, ...]
    }
  }
}
```

### Golden Rule: Panels Read from `refs.links`

Use `LinkedRecordsPanel` (`src/apps/common/components/panels/LinkedRecordsPanel.tsx`). It reads the ids in
`refs.links.<model>`, fetches those records, and adds or removes links. Do not write a second version of it, and do
not fill a panel by querying a foreign key.

The exception is a record whose own field names the parent, such as a serial's `item_id`: there the field is the
link, the parent stores nothing, and the panel is given `byField`.

### Communication Records

On Contact/Org pages, emails, phones, addresses, domains come from `refs.links` — **never query communication models separately**. Only fetch a full record when the user clicks Edit.

> **Deep dive:** `architecture/refs-pattern.md` in the published readmes · Backend field lists: `backend/common/denorm_registry.py`

---

## 13. Testing Requirements

### Running Tests

```bash
npm test               # Run vitest (watch mode)
npm run test:run       # Single run
npm run test:coverage  # With coverage
npm run typecheck      # TypeScript
```

### Configuration

- Framework: **Vitest** with `jsdom` environment
- Setup file: `src/test/setup.ts`
- `globals: true` — no need to import `describe`, `it`, `expect`

### Conventions

- Place test files adjacent to source: `<Component>.test.tsx` or under `__tests__/`
- Use React Testing Library for component tests
- Mock wcapi SDK calls, not axios directly
- Assert that components handle the API envelope correctly
- Always add/adjust tests alongside code changes

---

## 14. Code Generation Rules

### Do

- Import all data operations from `@/api/wcapi` — never call axios directly for CRUD
- Use `model_name` (singular snake_case) in all API calls
- Use `resolveModelName()` for any user-facing or URL-sourced model name
- Change a screen by changing the model's definition, not by adding a page
- Use Tailwind utilities for styling
- Type all props and state — no `any` except when wrapping untyped third-party code
- Use path aliases (`@/api/...`, `@/components/...`) — never relative `../../..` beyond two levels
- Handle loading, error, and empty states in every data-fetching component
- Use `refs.links` as the source of truth for related records in panels — never query by FK alone, except through `byField`
- Paginate all list endpoints with `limit`/`offset`
- Include version in save payloads (optimistic concurrency)

### Don't

- Don't duplicate the `/wcapi` prefix — `VITE_API_URL` must NOT include it
- Don't use legacy model names (`sales_order`, `purchase_order`, `location` as model)
- Don't HTTP-cache wcapi calls — they are live database operations
- Don't store access tokens in localStorage or sessionStorage
- Don't bypass the `ApiEnvelope` type — always unwrap `res.data.data`
- Don't query communication models separately on Contact/Org pages — use `refs.links`
- Don't fill panels (Actions, Contacts, Documents) with blanket FK queries — read IDs from `refs.links` first
- Don't create per-model REST endpoints — all CRUD goes through wcapi
- Don't use `class` components — functional components with hooks only
- Don't use deprecated field names (`dt_end`, `dt_updated`, `duration`)
- Don't hard-code field lists for denormalized data — they come from the backend
- Don't create sandbox experiments without a dated cleanup note

---

## 14a. File Organization Discipline (ENFORCED)

Every `.tsx` and `.ts` file has **one correct home**. Duplicates, re-export shims, and orphaned files are banned.

### Canonical Locations

| Scope | Path | What lives here |
|-------|------|----------------|
| Shared UI | `src/components/` | The record form and its parts, widgets, dialogs, form inputs, header |
| Cross-app components | `src/apps/common/components/` | CollapsiblePanel, JsonFieldEditor, dialogs |
| Cross-app panels | `src/apps/common/components/panels/` | LinkedRecordsPanel, ContactPanel, CommentsPanel, FinancialsPanel |
| Transaction-only components | `src/apps/transactions/components/` | The form's parts in `detail/`, line panels in `panels/` |
| Org-only components | `src/apps/orgs/components/` | OrgFinancialsPanel |
| A model's own services and types | `src/apps/{app}/models/{model}/` | Only what no shared file covers |

### Where-Does-It-Live Decision Test

1. **Used by more than one app?** → `common/components/panels/` (panel) or `common/components/` (non-panel)
2. **Transaction-only?** → `transactions/components/`
3. **One model only?** → first ask whether its definition can say it; if not, `models/{model}/`
4. **Pure UI primitive?** → `src/components/ui/` or `src/components/form/`

### Rules

1. **No re-export shims.** Never create a file that only re-exports from another location. Import from the canonical path directly.
2. **No dated backup files.** Don't save a copy with a date in its name — use git history instead.
3. **No duplicate names across directories.** If two files export the same component name, one is wrong.
4. **No orphaned components.** Every component must be imported by at least one active file. A component consumed only by other orphans is itself orphaned.
5. **Dead code is deleted.** Git keeps it.
6. **No barrel indirection for shims.** Barrel files (`index.ts`) re-export real, co-located source files. Never create a barrel entry that proxies to another directory.

### Audit Checklist (Alice)

When reviewing PRs or auditing the codebase:
- **Search for duplicate component names** across `src/components/`, `src/apps/common/components/`, and `src/apps/*/components/`
- **Check that every .tsx/.ts exports something that is imported** by at least one active file
- **Flag files stored outside their canonical scope** (e.g., a panel living in `src/components/` instead of `common/components/panels/`)
- **Flag re-export shims** — any file whose only purpose is `export { default } from "somewhere/else"`
- **Flag dated backup files** (pattern: `*_MM-DD-YYYY.*` or `* copy.*`)
- **Report findings** categorized as: DUPLICATE, ORPHAN, MISPLACED, SHIM, BACKUP

---

## 15. Development-Mode UI Rules

During active development, every layout that displays or edits a record **must show the record's primary key (ID)** so developers can immediately tell whether a record has been persisted.

A new panel is wrapped in `withDevIdentifier`
(`src/components/common/DevIdentifier.tsx`), which adds the component-name badge shown when `VITE_DEBUG_BADGES` is on.

---

## 16. Key File Locations

| Purpose | Path |
|---------|------|
| Axios client & interceptors | `src/api/axios.ts` |
| WCAPI SDK | `src/api/wcapi.ts` |
| Model name resolver | `src/api/modelNameResolver.ts` |
| Auth hook | `src/hooks/useAuth.ts` |
| Redux store | `src/store/` |
| Route definitions | `src/routes/` |
| Shared components | `src/components/` |
| App shell / layout | `src/layout/` |
| Line identity helpers | `src/apps/transactions/utils/lineHelpers.ts` |
| Transaction types | `src/apps/transactions/types/transactionTypes.ts` |
| Test setup | `src/test/setup.ts` |
| Vitest config | `vitest.config.ts` |
| Vite config | `vite.config.ts` |
| TypeScript config | `tsconfig.app.json` |
| Record pages | `src/routes/recordRoutes.tsx`, `src/components/common/DbForm.tsx` |
| Lists | `src/pages/admin/DataBrowser.tsx` |
| Readmes | the webclerk-site repository's `docs/`, published at webclerk.com/readmes |

---

## 17. Display Related — Opening Related Records in Windows

When a component needs to open a related model's detail page (e.g. opening an Item from a transaction line, or a Contact from an order), **always** use the WindowManager pattern — never `window.open()`.

### The Three Pieces

| Piece | File | Purpose |
|-------|------|---------|
| Route map | `src/apps/common/components/panels/getModelDetailPath.ts` | Maps `(model, id)` → detail route path |
| Window title | `getModelWindowTitle(model, id, ida?, name?)` | Builds human-readable window title |
| WindowManager | `src/context/WindowManagerContext.tsx` | `ensureWindow(path, title, opts)` opens inside the app shell |
| Config | `src/routes/protectedRoutesConfig.tsx` | `resolveWindowElement(path)` resolves path → React element |

### Canonical Pattern

```tsx
import { getModelDetailPath, getModelWindowTitle, getModelWindowPreset } from '@/apps/common/components/panels/getModelDetailPath';
import { useWindowManager } from '@/context/WindowManagerContext';

const windowManager = useWindowManager();

const handleOpenRelated = (model: string, id: number, ida?: string) => {
  const path = getModelDetailPath(model, id);
  const title = getModelWindowTitle(model, id, ida);
  windowManager.ensureWindow(path, title, getModelWindowPreset(model));
};
```

Or use the all-in-one helper:

```tsx
import { getModelWindowArgs } from '@/apps/common/components/panels/getModelDetailPath';

const win = getModelWindowArgs("item", 42, "ABC-123");
windowManager.ensureWindow(win.path, win.title, win.options);
```

### Window Size Presets

`WINDOW_PRESETS` in `getModelDetailPath.ts` provides four named presets:

| Preset | Size | Use |
|--------|------|-----|
| `DETAIL` | 980 × 640 | Single record (item, order, customer) |
| `LIST` | 1200 × 720 | Table/collection views |
| `COMPACT` | 720 × 500 | Quick lookups (serial, phone, email) |
| `FULL` | maximized | Dashboard views |

`getModelWindowPreset(model)` returns the correct preset for a model (falls back to `DETAIL`).
Override at the callsite when needed: `{ ...WINDOW_PRESETS.DETAIL, width: 1100 }`.

### Multi-Window / Multi-Monitor

Multiple floating windows are central to the enterprise UX. Power users open several records side-by-side across monitors. Key rules:
- **Open, don't navigate** — always open a new window; never replace the current view
- **`ensureWindow` de-dupes** — same path twice activates the existing window
- **Use presets** — consistent sizing via `WINDOW_PRESETS`; let users freely resize and arrange

### Rules

1. **Never use `window.open()`** for SPA routes — it spawns a new browser window with the full app shell (sidebar + chrome), wasting resources and breaking UX.
2. **A record page is listed once, in `recordRoutes.tsx`** — the router and the windows both read it. Any other page needs both `Router.tsx` and `protectedRoutesConfig.tsx`; the WindowManager finds its content with `resolveWindowElement(path)`.
3. **Every record path is `/{model}/{id}`** — `getModelDetailPath` builds it; never write it by hand.
4. **Use numeric IDs in paths** — detail routes use `:id` (numeric), not item codes or slugs.
5. **Pass `ida` for better window titles** — `getModelWindowTitle("item", 42, "ABC-123")` → `"Item ABC-123"` instead of `"Item #42"`.

### Checklist for Adding a New "Open Related" Button

- [ ] The model is in `src/routes/recordRoutes.tsx`
- [ ] The path and title come from `getModelWindowArgs` or `getModelDetailPath`
- [ ] Component uses `useWindowManager()` + `ensureWindow()` — not `window.open()`

> **Deep dive:** `display-related.md` in the published readmes

---

## 18. Documentation Practice

- The readmes are in the webclerk-site repository's `docs/`, published at webclerk.com/readmes; update them there when an architecture decision changes

---

## 19. Legacy Reference Strategy

Two older systems are where many business rules came from: **wc2** (4D) and **vue2020** (Vue 2). Their code is not
in this repository. When a feature needs parity:

1. **Ask the user** before investing time in ambiguous or complex legacy areas — there is signal and noise
2. Extract the *business intent*, not the implementation — don't port 4D patterns into Python/React
3. **Record valuable findings** in `legacy/` of the published readmes; its `00-legacy-reference-strategy.md` has the ground rules
4. Mark uncertain items with `⚠️ UNVERIFIED` so the user can confirm

---

## 20. Instruction Files

These instructions have one copy, this file. Edit it here and commit it. The backend's is
`backend/.github/instructions/copilot.instructions.md`; a rule both sides follow is changed in both.

---

## 21. Session Context

When starting a coding session, establish:

1. **Which app/model?** (e.g., `transactions/order`, `products/item`)
2. **What task?** (new feature, bug fix, refactor, test)
3. **Which layer?** (the model's definition, shared component, hook, service, test)

This helps scope changes correctly within the domain-driven folder structure.

---

## 22. AI Agent Roles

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
