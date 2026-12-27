/**
 * lineFields — a document line's fields: where each grid column's value is stored, and the line
 * with one column changed. The grid (useLineCard) and the form's `enter` (useRecordForm) share it.
 */
import { dec } from '@/apps/transactions/services/dec';

/** Where a column's value is stored on the line: how a field is named outside the grid
 *  (`data-field-path` on its cell, an exercise's point). Columns with no entry have no one field. */
export const LINE_FIELD_PATHS: Record<string, string> = {
  qty: 'quantity.active', received: 'quantity.active', staged: 'quantity.staged', remaining: 'quantity.remaining',
  is_complete: 'quantity.is_complete', description: 'item.description', price_level: 'price_level',
  unit_price: 'price.unit', discount_pct: 'price.discount_percent', unit_cost: 'cost.unit',
  warehouse: 'warehouse', tax_rate: 'tax.sales_rate', amount: 'totals.amount',
};

/** The columns a person types in (applyFieldUpdate). */
const TYPED_COLUMNS = ['qty', 'is_complete', 'description', 'unit_price', 'discount_pct', 'unit_cost', 'warehouse', 'tax_rate'];

/** The column a line's stored field is typed in, on this kind of document; undefined when it is not typed. */
export const lineColumnFor = (modelName: string, path: string): string | undefined => {
  const column = TYPED_COLUMNS.find((c) => LINE_FIELD_PATHS[c] === path);
  return column === 'qty' && modelName === 'receipt' ? 'received' : column;
};

/** `lines[0].quantity.active` for a column of the first line; undefined for a column with no one field. */
export const lineFieldPath = (index: number, column: string): string | undefined =>
  LINE_FIELD_PATHS[column] && `lines[${index}].${LINE_FIELD_PATHS[column]}`;

/** A line with one column's value changed, as the grid changes it. */
export function applyFieldUpdate(line: any, field: string, value: unknown): any {
  const updated = { ...line, _dirty: true };
  switch (field) {
    case "qty": {
      const newQty = Number(value);
      const isComplete = updated.quantity?.is_complete;
      const remaining = isComplete ? 0 : newQty;
      // A line made from a parent keeps its anchor (staged): what the parent had left when the
      // line was made. The person may change qty again and again; asked stays (Bill, 2026-11-24).
      const staged = updated.parent_line_id ? updated.quantity?.staged : newQty;
      return { ...updated, quantity: { ...updated.quantity, active: newQty, staged, remaining } };
    }
    case "received": {
      // Saving a receipt receives the goods (Bill, 2026-11-11, readme 108 R1): the number typed
      // is what is on the shelf at the save. A saved line keeps what its purchase asked.
      const got = Number(value);
      const staged = updated.id ? updated.quantity?.staged : got;
      return { ...updated, quantity: { ...updated.quantity, active: got, staged } };
    }
    case "description":
      return { ...updated, item: { ...updated.item, description: String(value) } };
    case "unit_price": {
      return { ...updated, price: { ...updated.price, unit: Number(value) } };
    }
    case "discount_pct": {
      return { ...updated, price: { ...updated.price, discount_percent: Number(value) } };
    }
    case "is_complete": {
      const complete = Boolean(value);
      const newQuantity = { ...updated.quantity, is_complete: complete };
      if (complete) { newQuantity.remaining = 0; } else {
        const active = newQuantity.active ?? 0;
        const childrenSum = newQuantity.children_active?.sum ?? 0;
        newQuantity.remaining = active - childrenSum;
      }
      return { ...updated, quantity: newQuantity };
    }
    case "warehouse":
      return { ...updated, warehouse: Number(value) || null };
    case "unit_cost": {
      return { ...updated, cost: { ...updated.cost, unit: Number(value) } };
    }
    case "tax_rate": {
      const newRate = Number(value);
      return { ...updated, tax: { ...updated.tax, sales_rate: newRate, rate_source: 'line' } };
    }
    case "comm_rate": {
      // A preview for speed of view. The save recomputes every commission amount on the
      // server from the rate (commission_compute.settle_line_commission, readme 111); the
      // figures below mirror its formula, half-up, and are replaced by the server's.
      const newRate = Number(value);
      const priceExt = updated.totals?.amount ?? 0;
      const costExt = updated.totals?.cost ?? 0;
      const existingComm = updated.commission || {};
      const existingReps = existingComm.reps || [];
      // Another rep shares this line and this reader is not shown it: the server sent no basis or total,
      // which are that rep's too, so neither is sent back.
      const shared = existingReps.length > 0 && !existingComm.basis;
      const basis = existingComm.basis || existingReps[0]?.basis || 'revenue';
      const levelFactor = existingReps[0]?.level_factor ?? 1.0;
      const splitPct = existingReps[0]?.split_pct ?? 100;
      const baseAmount = basis === 'margin' ? (priceExt - costExt) : priceExt;
      const amount = dec(baseAmount, -1).mul(dec(newRate, -1)).div(dec(100)).mul(dec(levelFactor, -1))
        .mul(dec(splitPct, -1)).div(dec(100)).quantize(2).toNumber();
      const effRate = dec(newRate, -1).mul(dec(levelFactor, -1)).mul(dec(splitPct, -1)).div(dec(100)).quantize(4).toNumber();
      const newRep = {
        ...(existingReps[0] || {}),
        rate_pct: newRate,
        level_factor: levelFactor,
        split_pct: splitPct,
        effective_rate: effRate,
        amount,
        override: true,
        override_reason: 'manual',
      };
      const otherReps = existingReps.slice(1);
      const otherTotal = otherReps.reduce((s: number, r: any) => s + (r.amount ?? 0), 0);
      return {
        ...updated,
        commission: {
          ...existingComm,
          reps: [newRep, ...otherReps],
          ...(shared ? {} : { total: dec(amount).add(dec(otherTotal)).toNumber(), basis }),
        },
      };
    }
    default:
      return updated;
  }
}
