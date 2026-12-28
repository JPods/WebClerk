/**
 * My Week's arithmetic (Bill, 2026-12-21, revision 6).
 *
 * A time sheet is one record per person per week. Its `config.lines` are the lines: what the work
 * is (a time item, a project, an action), where its hours go (an order line, an invoice or a
 * customer, or nowhere yet), whether they are billed, and seven positions of hours planned. Hours
 * worked are time entries: a typed cell is one entry (source typed, `line_key` = the line's key),
 * and the clock keeps entries of its own (source clock), shown read-only beside the lines (Q478).
 *
 * The server reads the week (`time_sheet~week`): the days, each entry with its day, the clock rows,
 * the cells holding both typed and clock hours, and each invoice line's +/-. Nothing here works out
 * which day a moment falls on; the server says.
 *
 * A day to come shows its plan. Today and the days behind show what was worked, and where nothing
 * was entered yet the plan is shown as a guess (dashed) until the person confirms or changes it.
 */

export interface SheetLine {
  /** The server fills a new line's key. */
  key: string;
  item_id: number | null;
  project_id: number | null;
  action_id: number | null;
  order_line: number | null;
  invoice_id: number | null;
  customer_id: number | null;
  /** The person's choice. Left out of a new line: the server fills in the item's usual. */
  is_billable?: boolean;
  planned: (number | null)[];
  /** ★: the line starts each new week. */
  is_kept: boolean;
  /** What the line names that was deleted since, as the server found it (week read only). */
  gone?: string[];
}

export interface TimeSheet {
  id: number;
  contact?: number | null;
  dt_begin: number;
  status?: string | null;
  config?: { lines?: Partial<SheetLine>[] };
}

export interface WeekEntry {
  id: number;
  source: "typed" | "clock";
  day: number;
  line_key: string;
  hours: number;
  dt_begin: number;
  dt_end: number | null;
  action_id: number | null;
  action: string;
  order_line: number | null;
  invoice_id: number | null;
  customer_id: number | null;
  is_billable: boolean;
  is_dismissed: boolean;
  status: string;
  is_approved: boolean;
  is_billed: boolean;
  /** Applied to its order (My Week Apply, or the order's Add Time): locked here, changed on the order. */
  is_applied: boolean;
  invoice_line: number | null;
  is_running: boolean;
  notes: string;
  on_line: boolean;
}

export interface ClockRow { action_id: number; action: string; hours: number[]; entries: number[] }
export interface Both { day: string; typed: number; clock: number; line_keys: string[]; entries: number[]; action_id?: number; order_line?: number }
export interface InvoiceBalance {
  invoice_line: number; invoice_id: number; invoice: string; quantity: number; hours: number; difference: number;
  line_key: string; action_id: number | null; day: number;
}

export interface Week {
  id: number;
  contact: number;
  dt_begin: number;
  days: number[];
  lines: SheetLine[];
  entries: WeekEntry[];
  clock: ClockRow[];
  both: Both[];
  invoices: InvoiceBalance[];
}

export interface Cell {
  /** What the cell shows. */
  hours: number;
  /** Where a value typed here goes: an entry's hours, or the line's plan. */
  into: "hours" | "planned";
  /** True when the shown hours are a plan standing in for hours not yet entered. */
  isGuess: boolean;
  /** The typed entry the cell shows, when there is one. */
  entry: WeekEntry | null;
  /** On an invoice: the hours cannot change. */
  locked: boolean;
  /** Typed and not approved yet: waiting. */
  waiting: boolean;
}

export const DAYS = 7;
const HOUR = 3600000;
const pad = (n: number) => String(n).padStart(2, "0");

/** A local Date as its calendar day: for moving between weeks, not for placing entries. */
export const toDay = (d: Date): string => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

/** A calendar day as a local Date at noon (noon: adding days never crosses a clock change). */
export const fromDay = (day: string): Date => {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(y, m - 1, d, 12);
};

export const addDays = (day: string, n: number): string => {
  const d = fromDay(day);
  d.setDate(d.getDate() + n);
  return toDay(d);
};

/** The Monday of the week a day is in. */
export const weekStart = (day: string): string => addDays(day, -((fromDay(day).getDay() + 6) % 7));

/** The seven days of the week that starts on `monday`. */
export const weekDays = (monday: string): string[] => Array.from({ length: DAYS }, (_, i) => addDays(monday, i));

/**
 * How a week is named to the server and found again, whatever zone the reader is in. The server
 * keeps a sheet's `dt_begin` at 00:01 Monday in the company's time. Noon UTC on the calendar Monday
 * falls in that company week in every zone (UTC-12 to UTC+14), so it names the week; the reader's
 * own noon did not, from 13 hours ahead of the company (L5-006). The sheet lies between 26 hours
 * before it and 1 after.
 */
export const weekQuery = (monday: string) => {
  const [y, m, d] = monday.split("-").map(Number);
  const moment = Date.UTC(y, m - 1, d, 12);
  return { moment, from: moment - 26 * HOUR, to: moment + HOUR };
};

const week = <T,>(values: T[] | undefined, fill: T): T[] =>
  [...(values || []), ...Array.from({ length: DAYS }, () => fill)].slice(0, DAYS);

/** A line with every field, whatever the server sent. */
export const fullLine = (line: Partial<SheetLine>): SheetLine => ({
  key: line.key || "",
  item_id: line.item_id ?? null,
  project_id: line.project_id ?? null,
  action_id: line.action_id ?? null,
  order_line: line.order_line ?? null,
  invoice_id: line.invoice_id ?? null,
  customer_id: line.customer_id ?? null,
  is_billable: line.is_billable ?? undefined,
  planned: week(line.planned, null),
  is_kept: !!line.is_kept,
});

export const linesOf = (sheet: TimeSheet | null | undefined): SheetLine[] => (sheet?.config?.lines || []).map(fullLine);

/** The lines a new week starts with, as the server makes them: the kept ones, or with none kept,
 *  all of them, with nothing planned. Shown until the week's sheet exists. */
export const carried = (last: SheetLine[]): SheetLine[] => {
  const kept = last.filter((l) => l.is_kept);
  return (kept.length ? kept : last).map((l) => ({ ...l, planned: week([], null) }));
};

/** The typed entries of a line, by day. */
export const typedOf = (entries: WeekEntry[], key: string): (WeekEntry | null)[] => {
  const out: (WeekEntry | null)[] = week([], null);
  for (const e of entries) if (e.source === "typed" && e.line_key === key && e.day >= 0 && e.day < DAYS) out[e.day] = e;
  return out;
};

/** Hours that count: not dismissed, not flagged for deletion. */
export const counts = (e: WeekEntry): boolean => !e.is_dismissed && e.status !== "delete";

/** What one cell shows. `day` and `today` are calendar days, only to say past from future. */
export const cellFor = (line: SheetLine, entry: WeekEntry | null, index: number, day: string, today: string): Cell => {
  const planned = line.planned[index];
  const locked = !!entry?.is_billed || !!entry?.is_applied;
  const waiting = !!entry && !entry.is_approved && counts(entry);
  if (day > today && !entry) return { hours: planned || 0, into: "planned", isGuess: false, entry, locked, waiting };
  if (entry) return { hours: counts(entry) ? entry.hours : 0, into: "hours", isGuess: false, entry, locked, waiting };
  return { hours: planned || 0, into: "hours", isGuess: !!planned, entry, locked, waiting };
};

/** A typed value as hours: a number 0 to 24 to the hundredth, empty as 0; null when it is not hours. */
export const hoursTyped = (typed: string): number | null => {
  const text = typed.trim();
  if (text === "") return 0;
  const value = Math.round(parseFloat(text) * 100) / 100;
  return Number.isFinite(value) && value >= 0 && value <= 24 ? value : null;
};

/** What typing into a cell does: nothing, a new entry, an entry's hours, or the line's plan. Emptying
 *  a cell sets its hours to 0: an employee cannot delete an entry, and 0 hours bill nothing. */
export type Typed =
  | { kind: "none" }
  | { kind: "make"; hours: number }
  | { kind: "change"; entry: WeekEntry; hours: number }
  | { kind: "plan"; planned: (number | null)[] };

export const typedInto = (line: SheetLine, index: number, cell: Cell, typed: string): Typed => {
  if (cell.locked) return { kind: "none" };
  const value = hoursTyped(typed);
  if (value === null) return { kind: "none" };
  if (cell.into === "planned") {
    const now = line.planned[index] ?? null;
    const next = typed.trim() === "" ? null : value;
    return next === now ? { kind: "none" } : { kind: "plan", planned: line.planned.map((h, i) => (i === index ? next : h)) };
  }
  if (cell.entry) return cell.entry.hours === value ? { kind: "none" } : { kind: "change", entry: cell.entry, hours: value };
  // Confirming a guess makes an entry of the planned hours, though the number is the same.
  if (value === 0 && !cell.isGuess) return { kind: "none" };
  return { kind: "make", hours: value };
};

const round = (n: number) => Math.round(n * 100) / 100;

/** Hours each line, each day and the week add up to: what each typed cell shows, guesses included,
 *  then the clock rows beside them. */
export const totals = (lines: SheetLine[], entries: WeekEntry[], clock: ClockRow[], days: string[], today: string) => {
  const shown = lines.map((l) => { const typed = typedOf(entries, l.key); return days.map((d, i) => cellFor(l, typed[i], i, d, today).hours); });
  const byRow = shown.map((r) => round(r.reduce((a, b) => a + b, 0)));
  const clockByRow = clock.map((c) => round(c.hours.reduce((a, b) => a + b, 0)));
  const byDay = days.map((_, i) => round(shown.reduce((sum, r) => sum + r[i], 0) + clock.reduce((sum, c) => sum + (c.hours[i] || 0), 0)));
  return { byRow, clockByRow, byDay, week: round(byDay.reduce((a, b) => a + b, 0)) };
};

/** Typed entries whose line is no longer on the sheet: shown, so no hours are hidden. */
export const strays = (entries: WeekEntry[]): WeekEntry[] => entries.filter((e) => e.source === "typed" && !e.on_line);

/** The +/- of the invoice lines whose newest hours are on this line (or this clock row). */
export const balanceOf = (invoices: InvoiceBalance[], where: { key?: string; action_id?: number }): InvoiceBalance[] =>
  invoices.filter((b) => (where.key ? b.line_key === where.key : !b.line_key && b.action_id === where.action_id));

/** Entries of the week not yet approved, running clocks left out. */
export const waitingCount = (entries: WeekEntry[]): number =>
  entries.filter((e) => !e.is_approved && !e.is_billed && !e.is_running && counts(e)).length;

// ── a line's destination ──────────────────────────────────────────────────

export type DestinationTyped =
  | { kind: "none" }
  | { kind: "order"; ida: string }
  | { kind: "invoice"; ida: string }
  | { kind: "customer"; text: string };

/** What a person types in a destination box: `1005-so` (an order), `1097-inv` (an invoice), or a
 *  customer's ida or name. Empty: nowhere yet. A person never names an order's line: the hours go to
 *  the order's line of their item (Q529), so a typed `.2` is read as the order. */
export const parseDestination = (typed: string): DestinationTyped => {
  const text = typed.trim();
  if (!text) return { kind: "none" };
  const order = /^(.+-so)(?:\.(\d+))?$/i.exec(text);
  if (order) return { kind: "order", ida: order[1] };
  if (/-inv$/i.test(text)) return { kind: "invoice", ida: text };
  return { kind: "customer", text };
};

export interface Destination { order_line: number | null; invoice_id: number | null; customer_id: number | null }

export const NOWHERE: Destination = { order_line: null, invoice_id: null, customer_id: null };

export const destinationOf = (line: SheetLine): Destination =>
  ({ order_line: line.order_line, invoice_id: line.invoice_id, customer_id: line.customer_id });

/** The lines with one line changed. */
export const withLine = (lines: SheetLine[], key: string, change: Partial<SheetLine>): SheetLine[] =>
  lines.map((l) => (l.key === key ? { ...l, ...change } : l));

/** The lines with one more: new work, or a clone of a line to send its hours somewhere else
 *  (the server gives it a key). */
export const withNewLine = (lines: SheetLine[], line: Partial<SheetLine>): SheetLine[] =>
  [...lines, fullLine({ ...line, key: "", planned: [], is_kept: false })];

export const withoutLine = (lines: SheetLine[], key: string): SheetLine[] => lines.filter((l) => l.key !== key);

/** True when a line holds nothing this week, so taking it off loses nothing. */
export const isEmptyLine = (line: SheetLine, entries: WeekEntry[]): boolean =>
  line.planned.every((h) => !h) && !entries.some((e) => e.source === "typed" && e.line_key === line.key);

/** Hours as a person writes them: 2, 2.5, 0.25; nothing for zero. */
export const showHours = (h: number): string => (h ? String(Math.round(h * 100) / 100) : "");

/** +1.5 or -0.25; nothing for zero. */
export const showDifference = (d: number): string => (!d ? "" : d > 0 ? `+${showHours(d)}` : `-${showHours(-d)}`);
