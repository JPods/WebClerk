/* LastChecked: 2026-12-26 | WhereUsed: PackingPage | WhoCreated: Claude */
/** The open box's arithmetic. The server decides what may be packed (fulfillment_pack.py); this
 *  only keeps the box being filled until it is closed. */

export interface PackLine {
  line_id: number; line_number: number; item_id: number | null; item_ida: string; item_name: string;
  ordered: number; packed: number; left: number; weight_each: number | null; carton: number;
}
export interface BoxItem { line_id: number; description: string; quantity: number }
export interface Box {
  id: string; type: string; tracking: string; weight: number; goods_weight: number;
  weighed: boolean; weight_confirmed: boolean; items: BoxItem[];
}
export interface Shipment { invoice_id: number; invoice_ida: string; packages: Box[]; carrier: string; service: string; dt_shipped: number | null }
export interface Packing { order_id: number; lines: PackLine[]; shipments: Shipment[]; found: number | null; checked: Box[] }

const tidy = (n: number) => Math.round(n * 1e6) / 1e6;

/** A box as order~pack takes it. */
export type SentBox = { items?: { line_id: number; quantity: number }[]; cartons?: { item_id: number | null; quantity: number } } & Record<string, unknown>;

/** The lines with what closed boxes hold taken off what is left. */
export const leftAfter = (lines: PackLine[], boxes: Box[]): PackLine[] => lines.map((line) => ({
  ...line,
  left: Math.max(0, tidy(line.left - boxes.flatMap((b) => b.items).filter((i) => i.line_id === line.line_id).reduce((sum, i) => sum + i.quantity, 0))),
}));

/** What is in the box being filled: {line id: quantity}. */
export type OpenBox = Record<number, number>;

/** "12 ABC" is twelve of ABC. Null when there is no quantity in front. The whole text is tried as a
 *  code first, since an item number may itself hold a space ("12 GAUGE"). */
export function quantityInFront(text: string): { quantity: number; code: string } | null {
  const m = /^(\d+(?:\.\d+)?)\s+(\S.*)$/.exec(text.trim());
  return m && Number(m[1]) > 0 ? { quantity: Number(m[1]), code: m[2].trim() } : null;
}

export const leftNow = (line: PackLine, box: OpenBox): number => Math.max(0, tidy(line.left - (box[line.line_id] || 0)));

/** The line a scan goes to: the one found, or the item's next line once that one is full in this box. */
export function lineFor(lines: PackLine[], found: number, box: OpenBox): PackLine | undefined {
  const first = lines.find((l) => l.line_id === found);
  if (!first || leftNow(first, box) > 0 || first.item_id == null) return first;
  return lines.find((l) => l.item_id === first.item_id && leftNow(l, box) > 0) || first;
}

/** The box with this much more of a line, or why it does not go in. */
export function putIn(box: OpenBox, line: PackLine, quantity: number): { box: OpenBox; refused?: string } {
  const left = leftNow(line, box);
  if (!(quantity > 0)) return { box, refused: 'Enter a quantity above zero.' };
  if (quantity > left + 1e-6) {
    return { box, refused: left ? `${line.item_ida}: only ${left} left to pack.` : `${line.item_ida} is fully packed. Put it back.` };
  }
  return { box: { ...box, [line.line_id]: tidy((box[line.line_id] || 0) + quantity) } };
}

export function takeOut(box: OpenBox, lineId: number): OpenBox {
  const { [lineId]: _gone, ...rest } = box;
  return rest;
}

export const itemsOf = (box: OpenBox) =>
  Object.entries(box).map(([line_id, quantity]) => ({ line_id: Number(line_id), quantity }));

/** The goods' weight in pounds; null when a line in the box has none, and then nothing is checked. */
export function goodsWeight(box: OpenBox, lines: PackLine[]): number | null {
  let sum = 0;
  for (const { line_id, quantity } of itemsOf(box)) {
    const each = lines.find((l) => l.line_id === line_id)?.weight_each;
    if (!each) return null;
    sum += each * quantity;
  }
  return Math.round(sum * 1000) / 1000;
}
