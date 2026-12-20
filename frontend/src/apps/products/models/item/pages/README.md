# Item page

The item page is `/item/:id`, drawn by `src/components/common/DbForm.tsx` like every other record. What it shows
comes from the item model's layout (`config.layout.form.default`); its panels (bill of materials, serials, cross
references, specifications, stock layers, counts) are in `src/components/common/panelRegistry.tsx`.

## The JSON fields

The backend model is `backend/apps/products/models/item.py`; the shapes are declared there and in
`item_pydantic.py` beside it. When this table and the code disagree, the code is right.

| Field | Keys |
|-------|------|
| `price` | `base`, `msrp`, `retail`, `wholesale`, `distributor`, `sample`, `qty_breaks`, `currency`, `history` |
| `cost` | `standard`, `last`, `avg`, `landed`, `currency`, `components`, `qty_breaks`, `history` |
| `quantity` | `on_hand`, `allocated`, `available`, `on_so`, `on_po`, `on_wo`, `on_qt`, `on_rc`, `on_in`, `min`, `max`, `rate_expected`, `rate_actual` |

`kind` is `physical`, `service` or `bundle`.

## Labels

Labels use the exact field names, in lower case: `name`, `sku`, `uom`. A key inside a JSON field has a leading
dot: `.base`, `.avg`.
