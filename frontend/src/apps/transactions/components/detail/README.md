# Transaction Detail Components

Single-purpose components that compose to render any transaction document
(order, invoice, quote, purchase, requisition, receipt, workorder).

## Architecture

```
src/components/common/DbForm.tsx   <- the form that puts these together
src/hooks/useRecordForm.ts         <- the record, its edit copy and the save
src/hooks/useDetailLayout.ts       <- the layout, from the model's definition

detail/
  HeaderRenderer.tsx            <- the header cards
  FieldRow.tsx                  <- one field: label + input/select/display
  CustomerSearch.tsx            <- useCustomerSearch hook: the customer or vendor
  ShipToSearch.tsx              <- ship to any contact or customer
  PartyContacts.tsx             <- the party's own contacts, one click away
  LineCardRenderer.tsx          <- DataGrid for line items + footer totals
  LineSerialsDialog.tsx         <- the serial numbers of a line
  PanelSectionRenderer.tsx      <- one collapsible panel
  JsonSectionRenderer.tsx       <- the record's JSON objects
  TransactionFlowIndicator.tsx  <- the chain: quote, order, invoice, cash
  RelatedTransactionsPanel.tsx  <- the documents around this one
  DesignMode.tsx                <- arrange the header cards
  TransactionPrint.tsx          <- standalone HTML print window builder
```

## The Rule

Each component does one thing. If it does two things, the second becomes its own file.

**How to check:** Can you describe what this component does in one sentence without "and"?
- FieldRow renders a label and its value. (OK - label + value is one concept)
- HeaderRenderer renders customer data AND manages search state. (WRONG - extract search)

## How Models Inherit

The components do not know which document they draw. The layout, kept in the model's definition
(`config.layout.form.default` on its `wc:model` Setting), tells them what to render: columns, fields, field types,
help text. Select lists are in the same record, under `config.selectlists`.

The same FieldRow renders a field of an order and a field of a purchase. The same LineCardRenderer shows the
price columns on a sales document and the cost columns on a purchase. The line card's `family` in the layout
controls this.

## Label Conventions

| Style | Meaning | Color (light) | Color (dark) |
|-------|---------|---------------|-------------|
| Blue | Select list (click opens dropdown) | #1e40af | #60a5fa |
| Green | Action (click triggers operation) | #166534 | #4ade80 |
| Bold | Searchable field | default + weight:700 | same |
| Italic | Read-only / calculated by system | #94a3b8 | #64748b |
| Normal | Editable text input | #64748b | #94a3b8 |

Underline on hover for all clickable labels. Shift+hover shows help tooltip.

## Print

`TransactionPrint.tsx` exports `openPrintWindow(data, companyInfo, _logos, documentText, modelName, layout, fmt)`;
`renderPrintHtml` builds the page.
Opens a new browser window with standalone HTML - no React, no app chrome.
Company header, three-column layout, line items, totals, conditions, terms.
The browser print dialog opens automatically.

## Alice's Role

Alice watches for:
- Components that grow beyond their single purpose (function bloat)
- Duplicate logic across components (extract to shared utility)
- Layout JSON fields that aren't documented in the schema map
- Search patterns that indicate missing keywords
