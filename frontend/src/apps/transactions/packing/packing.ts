/* LastChecked: 2026-12-26 | WhereUsed: PackingPage | WhoCreated: Claude */
/** The open box's arithmetic. The server decides what may be packed (fulfillment_pack.py); this
 *  only keeps the box being filled until it is kept as a Package. */

export interface PackLine {
  line_id: number; line_number: number; item_id: number | null; item_ida: string; item_name: string;
  ordered: number; packed: number; left: number; weight_each: number | null; carton: number;
}
export interface PackageItem { line_id: number; ida: string; description: string; quantity: number }
/** A Package record as the bench reads it (transactions/models/package.py). */
export interface Package {
  id: number; ida: string; kind: string; status: string; invoice_id: number; carrier: string; service: string; tracking: string;
  dt_packed: number; dt_shipped: number; dt_delivered: number; contents: { items: PackageItem[] };
  measure: { weight: number; goods_weight: number; tare?: number; weighed?: boolean; weight_confirmed: boolean; confirmed_by?: string; dt_confirmed?: number }; insurance?: { insured: boolean; insured_value: number };
}
export interface Packing { order_id: number; lines: PackLine[]; packages: Package[]; invoices: { id: number; ida: string }[]; found: number | null }

const tidy = (n: number) => Math.round(n * 1e6) / 1e6;

/** A package as order~pack takes it: a new one, or an open one by its id. */
export type SentPackage = { package_id?: number; items?: { line_id: number; quantity: number }[]; cartons?: { item_id: number | null; quantity: number } } & Record<string, unknown>;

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
  const rest = { ...box };
  delete rest[lineId];
  return rest;
}

export const itemsOf = (box: OpenBox) =>
  Object.entries(box).map(([line_id, quantity]) => ({ line_id: Number(line_id), quantity }));

/** The items in the box with no unit weight. With one of these the server checks no weight. */
export const unweighed = (box: OpenBox, lines: PackLine[]): string[] =>
  lines.filter((l) => box[l.line_id] && !l.weight_each).map((l) => l.item_ida);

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
