/**
 * usePrintLayout — the layout JSON that drives UniversalPrint rendering: a sensible default
 * per model, so Cmd+P works for any transaction model.
 */
import { useMemo } from 'react';
import { partyColumns, type PrintLayout, type PrintLayoutSection } from '@/components/print/printLayoutTypes';

// Cache layouts by model name to avoid re-fetching

/** Generate a sensible default print layout for a transaction model */
function defaultPrintLayout(model: string): PrintLayout {
  const isSell = ['order', 'invoice', 'quote'].includes(model);
  const isDocument = isSell || ['workorder', 'purchase', 'receipt'].includes(model);
  const title = model.charAt(0).toUpperCase() + model.slice(1).replace(/_/g, ' ');

  // What the record keeps its money in: a document its lines and totals, cash one amount, others none.
  const lines: PrintLayoutSection = {
    type: 'line_items',
    columns: [
      { field: 'item.ida_item', label: 'Item', align: 'left' },
      { field: 'item.description', label: 'Description', align: 'left', width: '40%' },
      { field: 'quantity.active', label: 'Qty', align: 'right' },
      { field: isSell ? 'price.unit' : 'cost.unit', label: isSell ? 'Unit Price' : 'Unit Cost', align: 'right', format: 'currency' },
      { field: 'totals.amount', label: 'amount', align: 'right', format: 'currency' },
    ],
    show_footer_totals: true,
  };
  const figures: PrintLayoutSection[] = isDocument ? [
    lines,
    {
      type: 'totals',
      rows: [
        { field: 'totals.amount', label: 'Subtotal', format: 'currency' },
        { field: 'totals.tax', label: 'Tax', format: 'currency' },
        { field: 'totals.shipping', label: 'Shipping', format: 'currency' },
        { field: 'totals.total', label: 'Total', format: 'currency', style: 'bold' },
      ],
      left_text: 'Thank you for your business.',
    },
    { type: 'conditions', source: 'conditions_description' },
  ] : model === 'cash' ? [
    { type: 'totals', rows: [{ field: 'amount', label: 'Amount', format: 'currency', bold: true }] },
  ] : model === 'requisition' ? [lines] : [];

  return {
    model,
    family: isSell ? 'sell' : 'exec',
    paper: 'letter',
    title,
    version: 0,
    sections: [
      { type: 'company_header', logo: true, show_address: true, show_contact: true },
      {
        type: 'address_blocks',
        columns: [
          ...partyColumns(model),
          {
            title: title + ' Info',
            fields: [
              { field: 'ida', label: `${title} #` },
              { field: 'status', label: 'Status' },
              { field: 'dt_created', label: 'Date', format: 'date' },
              ...(isDocument ? [{ field: 'terms', label: 'Terms' }, { field: 'price_level', label: 'Price Level' }] : []),
              ...(model === 'cash' ? [{ field: 'method', label: 'Method' }, { field: 'reference_number', label: 'Reference' }] : []),
            ],
          },
        ],
      },
      { type: 'comments', source: 'comments.public', label: 'Comments' },
      ...figures,
      {
        type: 'footer',
        fields: [
          { field: 'ida', label: `${title} #` },
          ...(isSell || ['workorder', 'cash'].includes(model) ? [{ field: 'customer', label: 'Customer #' }] : []),
          ...(['purchase', 'receipt'].includes(model) ? [{ field: 'vendor', label: 'Vendor #' }] : []),
        ],
      },
    ],
  };
}

/** The print layout for a model: its default. No wc:print_layout record ever existed, so
 *  the Setting read is gone (Setting audit S-7, 2026-10-28). */
export function usePrintLayout(modelName: string) {
  const layout = useMemo(() => (modelName ? defaultPrintLayout(modelName) : null), [modelName]);
  return { layout, loading: false };
}

/** Imperatively fetch a print layout (for non-hook contexts like ReportsDialog) */
export async function fetchPrintLayout(modelName: string): Promise<PrintLayout> {
  return defaultPrintLayout(modelName);
}
