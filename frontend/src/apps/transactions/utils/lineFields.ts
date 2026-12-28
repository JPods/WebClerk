/**
 * lineFields — a document line's columns, in one table: the heading each one carries, where its value is
 * stored, and the line with it changed. The grid (useLineCard) and the form's `enter` (useRecordForm)
 * share it. A column is typed in when its row here has a `set`; no other list says so.
 */
import { dec } from '@/apps/transactions/services/dec';

type Line = any;

export interface LineColumn {
  /** The heading, where it is not the column's own name. */
  heading?: string;
  /** Where the value is stored on the line: how a field is named outside the grid (`data-field-path`
   *  on its cell, an exercise's point). A column without one has no one field. */
  path?: string;
  /** The line with this column's value changed. */
  set?: (line: Line, value: unknown) => Line;
  /** Why this value cannot stand on this line, in words for the person who typed it. */
  refuse?: (line: Line, value: unknown) => string | undefined;
}

const unitOf = (line: Line) => Number(line.price?.unit) || 0;

/** A rate typed: a preview for speed of view. The save recomputes every commission amount on the
 *  server from the rate (commission_compute.settle_line_commission, readme 111); the figures below
 *  mirror its formula, half-up, and are replaced by the server's. */
function withCommissionRate(line: Line, value: unknown): Line {
  const newRate = Number(value);
  const priceExt = line.totals?.amount ?? 0;
  const costExt = line.totals?.cost ?? 0;
  const existingComm = line.commission || {};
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
    ...line,
    commission: {
      ...existingComm,
      reps: [newRep, ...otherReps],
      ...(shared ? {} : { total: dec(amount).add(dec(otherTotal)).toNumber(), basis }),
    },
  };
}

export const LINE_COLUMNS: Record<string, LineColumn> = {
  image_ida: { heading: '' },
  item_code: {},
  qty: {
    path: 'quantity.active',
    set: (line, value) => {
      const newQty = Number(value);
      const remaining = line.quantity?.is_complete ? 0 : newQty;
      // A line made from a parent keeps its anchor (staged): what the parent had left when the
      // line was made. The person may change qty again and again; asked stays (Bill, 2026-11-24).
      const staged = line.parent_line_id ? line.quantity?.staged : newQty;
      return { ...line, quantity: { ...line.quantity, active: newQty, staged, remaining } };
    },
  },
  received: {
    path: 'quantity.active',
    set: (line, value) => {
      // Saving a receipt receives the goods (Bill, 2026-11-11, readme 108 R1): the number typed
      // is what is on the shelf at the save. A saved line keeps what its purchase asked.
      const got = Number(value);
      const staged = line.id ? line.quantity?.staged : got;
      return { ...line, quantity: { ...line.quantity, active: got, staged } };
    },
  },
  // The heading is the stored name, quantity.staged, so people learn the data (Bill, 2026-11-25).
  staged: { path: 'quantity.staged' },
  short: { heading: 'r_so' },
  remaining: { heading: 'remain', path: 'quantity.remaining' },
  is_complete: {
    heading: 'c', path: 'quantity.is_complete',
    set: (line, value) => {
      const complete = Boolean(value);
      const remaining = complete ? 0 : (line.quantity?.active ?? 0) - (line.quantity?.children_active?.sum ?? 0);
      return { ...line, quantity: { ...line.quantity, is_complete: complete, remaining } };
    },
  },
  description: { path: 'item.description', set: (line, value) => ({ ...line, item: { ...line.item, description: String(value) } }) },
  price_level: { heading: 'pl', path: 'price_level' },
  unit_price: { path: 'price.unit', set: (line, value) => ({ ...line, price: { ...line.price, unit: Number(value) } }) },
  discount_pct: {
    heading: '%', path: 'price.discount_percent',
    set: (line, value) => ({ ...line, price: { ...line.price, discount_percent: Number(value) } }),
    // The server refuses the same range in the same words (base_line_model.assert_discount_percent).
    refuse: (_line, value) => (Number(value) >= 0 && Number(value) <= 100 ? undefined
      : `A line's discount percent is from 0 to 100: ${Number(value)} was not saved. To raise the price, change unit_price.`),
  },
  // totals.discounted_unit is the server's figure, worked out from the unit price and the discount. One
  // that is typed is stored as the discount that gives it, to the two decimals the server keeps of a
  // percent. The larger of a line's percent and flat discount applies, so a flat one gives way.
  discounted_unit: {
    heading: 'disc price',
    set: (line, value) => ({ ...line, price: { ...line.price,
      discount_percent: dec(unitOf(line), -1).sub(dec(Number(value), -1)).mul(dec(100)).div(dec(unitOf(line), -1)).quantize(2).toNumber(),
      ...(line.price?.discount_amount ? { discount_amount: 0 } : {}) } }),
    refuse: (line, value) => (Number(value) >= 0 && unitOf(line) > 0 && Number(value) <= unitOf(line) ? undefined
      : `A discounted price is from 0 to the line's unit price (${unitOf(line)}). To charge more, change unit_price.`),
  },
  unit_cost: { path: 'cost.unit', set: (line, value) => ({ ...line, cost: { ...line.cost, unit: Number(value) } }) },
  amount: { path: 'totals.amount' },
  comm_rate: {
    heading: 'comm%', set: withCommissionRate,
    // The server refuses the same in the same words (commission_compute.NO_REP).
    refuse: (line, value) => (!Number(value) || line.commission?.reps?.[0]?.rep_id ? undefined
      : 'A commission is owed to a rep and this one names none. Set the rep on the document and use Populate Commission, or set comm% to 0.'),
  },
  comm_eff_rate: { heading: 'eff%' },
  comm_total: { heading: 'comm$' },
  landed: {},
  landed_unit: {},
  warehouse: { path: 'warehouse', set: (line, value) => ({ ...line, warehouse: Number(value) || null }) },
  lot: {},
  serial_batch: { heading: 'serial' },
  tax_rate: {
    heading: 'tax%', path: 'tax.sales_rate',
    set: (line, value) => ({ ...line, tax: { ...line.tax, sales_rate: Number(value), rate_source: 'line' } }),
  },
};

/** The column a line's stored field is typed in, on this kind of document; undefined when it is not typed. */
export const lineColumnFor = (modelName: string, path: string): string | undefined => {
  const column = Object.keys(LINE_COLUMNS).find((c) => LINE_COLUMNS[c].set && LINE_COLUMNS[c].path === path);
  return column === 'qty' && modelName === 'receipt' ? 'received' : column;
};

/** `lines[0].quantity.active` for a column of the first line; undefined for a column with no one field. */
export const lineFieldPath = (index: number, column: string): string | undefined =>
  LINE_COLUMNS[column]?.path && `lines[${index}].${LINE_COLUMNS[column].path}`;

/** A line with one column's value changed, as the grid changes it. A column that nobody types in has
 *  nowhere to put the value: that is a fault of the screen, and is said, never passed over. */
export function applyFieldUpdate(line: Line, column: string, value: unknown): Line {
  const set = LINE_COLUMNS[column]?.set;
  if (!set) throw new Error(`The line column "${column}" is not one a person types in (lineFields.LINE_COLUMNS): ${JSON.stringify(value)} was not kept.`);
  return set({ ...line, _dirty: true }, value);
}
