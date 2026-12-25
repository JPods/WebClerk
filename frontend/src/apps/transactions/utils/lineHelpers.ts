/* LastChecked: 2026-03-14 | WhereUsed: TODO(wc3-schema-audit) | WhoCreated: Unknown */
/**
 * Line identity helpers for transaction line management.
 *
 * line_number is the stable, user-visible sequence number for a line.
 * It is auto-assigned by the backend (from parent.line_increment) on first
 * save, but the frontend must assign a temporary value for unsaved lines
 * so that delete / update / duplicate handlers can uniquely identify a line
 * before the first round-trip.
 */

import type { TransactionLine } from "../types/transactionTypes";

/** Default gap between line numbers (matches backend default). */
const LINE_INCREMENT = 10;

/**
 * Return the stable identity key for a line.
 *
 * Priority: id  →  line_number  →  array index.
 * Database id is unique; line_number can duplicate (e.g., two lines with line_number=10).
 */
export function lineKey(line: TransactionLine, idx: number): number {
  return line.id ?? line.line_number ?? idx;
}

/**
 * Compute the next line_number to assign to a newly created line.
 *
 * Takes the max existing line_number across all lines and adds 10.
 * If no lines exist yet, returns 10 (first line).
 */
export function getNextLineNumber(lines: TransactionLine[]): number {
  const max = Math.max(0, ...lines.map((l) => l.line_number ?? 0));
  return max + LINE_INCREMENT;
}

export interface NewLineOptions {
  /** Quote, order and invoice lines carry a price and a cost; every other line a cost alone. */
  sellSide: boolean;
  lines: TransactionLine[];
  item: { item_id: number; ida_item: string; description: string; unit_measure: string };
  quantity: number;
  unitPrice: number;
  /** Absent when the login may not see the cost: the line then sends none and the server fills it. */
  unitCost?: number;
  priceLevel: string;
  /** The item's standing line comment. */
  comment?: string;
  /** A receipt line: where its goods land (otherLinesWarehouse), or null for the person to pick. */
  warehouseId?: number | null;
}

/** The warehouse a line names: the server sends its id as `warehouse`, and a save may name it
 *  `warehouse_id` (the maker of a receipt's lines from a purchase does). */
export function lineWarehouseId(line: any): number | null {
  return Number(line?.warehouse ?? line?.warehouse_id) || null;
}

/** The warehouse a line added by hand to a receipt starts with: its other lines', when they name one.
 *  None, or more than one: the person picks (Bill, 2026-12-20, Q413); the save refuses a line
 *  without one. A removed line does not count. */
export function otherLinesWarehouse(lines: TransactionLine[]): number | null {
  const named = new Set((lines as any[]).filter((l) => !l?._removed).map(lineWarehouseId).filter(Boolean));
  return named.size === 1 ? ([...named][0] as number) : null;
}

/**
 * A line added on screen, unsaved. It holds only fields its document's lines have: a field they
 * lack is refused, and the whole save with it (2026-12-19).
 */
export function newLine({ sellSide, lines, item, quantity, unitPrice, unitCost, priceLevel, comment, warehouseId }: NewLineOptions): any {
  return {
    id: -Date.now(),
    line_number: getNextLineNumber(lines),
    price_level: priceLevel,
    status: '',
    is_active: true,
    item,
    quantity: { active: quantity, remaining: quantity, staged: quantity },
    ...(sellSide ? { price: { unit: unitPrice, discount_percent: 0 } } : {}),
    ...(unitCost === undefined ? {} : { cost: { unit: unitCost } }),
    ...(warehouseId ? { warehouse: warehouseId } : {}),
    // comments.<channel> is a list of messages.
    ...(comment ? { comments: { process: [{ mgs: comment }] } } : {}),
    _dirty: true,
  };
}
