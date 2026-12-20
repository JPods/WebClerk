/**
 * The week sheet's arithmetic (Bill, 2026-12-14).
 *
 * A time sheet is one record per person per week. Its `config.lines` are the rows: one per
 * piece of work (an order's task line, or a project with no order), each holding seven
 * positions, Monday to Sunday, of hours worked (`hours`) and hours forecast (`planned`). No
 * cell carries a date: a day is its position in the week, so the columns are labelled from the
 * week itself and never shift with the reader's time zone.
 *
 * A day to come shows its plan. Today and the days behind show what was worked, and where
 * nothing was entered yet the plan is shown as a guess (dashed) until the person confirms or
 * changes it. Approval on the server turns hours worked into time entries.
 */

export interface SheetLine {
  order_line?: number | null;
  project_id?: number | null;
  action_id?: number | null;
  /** The time item: PTO, training, a billing rate. */
  item_id?: number | null;
  /** The person's choice. Left out of a new row: the server fills in the item's usual. */
  is_billable?: boolean;
  hours: (number | null)[];
  planned: (number | null)[];
  notes: string[];
}

export interface TimeSheet {
  id: number;
  contact?: number | null;
  dt_begin: number;
  status?: string | null;
  config?: { lines?: SheetLine[]; approval?: { by?: { id?: number; name?: string } | null; dt?: number | null; entries?: number } | null };
}

/** What a row is for. An order line wins; a project alone is time with no order; a time item
 * is a kind of time (PTO, training), alone or on a project. */
export interface WorkKey {
  order_line?: number | null;
  project_id?: number | null;
  item_id?: number | null;
}

export interface Cell {
  /** What the cell shows. */
  hours: number;
  /** Which array a value typed here goes to. */
  into: "hours" | "planned";
  /** True when the shown hours are a plan standing in for hours not yet entered. */
  isGuess: boolean;
}

export const DAYS = 7;
const HOUR = 3600000;
const pad = (n: number) => String(n).padStart(2, "0");

/** A local Date as its calendar day. */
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
 * How a week is named to the server and found again. The server keeps a sheet's `dt_begin` at
 * 00:01 Monday in the company's time; the reader may be in another zone. Noon on the reader's
 * Monday names the week, and a sheet for it lies within 26 hours before and 14 after: wide
 * enough for any pair of zones, far narrower than the week between one sheet and the next.
 */
export const weekQuery = (monday: string) => {
  const moment = fromDay(monday).getTime();
  return { moment, from: moment - 26 * HOUR, to: moment + 14 * HOUR };
};

export const rowKey = (w: WorkKey): string =>
  w.order_line ? `line:${w.order_line}`
    : w.item_id ? `item:${w.item_id}${w.project_id ? `|project:${w.project_id}` : ""}`
      : `project:${w.project_id ?? 0}`;

const blank = <T,>(v: T): T[] => Array.from({ length: DAYS }, () => v);
const week = <T,>(values: T[] | undefined, fill: T): T[] => [...(values || []), ...blank(fill)].slice(0, DAYS);

/** A line with all seven positions of each array, whatever the server sent. */
export const fullLine = (line: Partial<SheetLine> & WorkKey): SheetLine => ({
  order_line: line.order_line ?? null,
  project_id: line.project_id ?? null,
  action_id: line.action_id ?? null,
  item_id: line.item_id ?? null,
  is_billable: line.is_billable ?? undefined,
  hours: week(line.hours, null),
  planned: week(line.planned, null),
  notes: week(line.notes, ""),
});

export const linesOf = (sheet: TimeSheet | null | undefined): SheetLine[] => (sheet?.config?.lines || []).map(fullLine);

/** The lines with one more row, unless that work already has a row. */
export const withRow = (lines: SheetLine[], work: WorkKey): SheetLine[] =>
  lines.some((l) => rowKey(l) === rowKey(work)) ? lines
    : [...lines, fullLine(work.order_line ? { order_line: work.order_line } : { project_id: work.project_id, item_id: work.item_id })];

/** The work a row is for, as it is kept in the person's preferences (ui.timesheet.rows). */
export const workOf = (w: WorkKey): WorkKey =>
  w.order_line ? { order_line: w.order_line }
    : { ...(w.item_id ? { item_id: w.item_id } : {}), ...(w.project_id ? { project_id: w.project_id } : {}) };

/** The kept rows with this work added, or taken off when it is there. */
export const toggleKept = (kept: WorkKey[], work: WorkKey): WorkKey[] =>
  kept.some((k) => rowKey(k) === rowKey(work)) ? kept.filter((k) => rowKey(k) !== rowKey(work)) : [...kept, workOf(work)];

/** The lines with one row marked billable or not. */
export const withBillable = (lines: SheetLine[], row: number, is_billable: boolean): SheetLine[] =>
  lines.map((l, i) => (i === row ? { ...l, is_billable } : l));

/** The lines with a note on one day of a row; null when it says the same. */
export const withNote = (lines: SheetLine[], row: number, index: number, note: string): SheetLine[] | null =>
  (lines[row]?.notes[index] || "") === note ? null
    : lines.map((l, i) => (i === row ? { ...l, notes: l.notes.map((n, d) => (d === index ? note : n)) } : l));

/** The lines, then an empty row for each standing piece of work the sheet does not hold yet:
 * the rows the person keeps every week. A standing row is only shown;
 * it joins the sheet when hours are typed into it. */
export const withStanding = (lines: SheetLine[], standing: WorkKey[]): SheetLine[] =>
  standing.reduce((all, work) => withRow(all, work), lines);

export const withoutRow = (lines: SheetLine[], index: number): SheetLine[] => lines.filter((_, i) => i !== index);

/** True when a row holds no hours at all, so taking it off loses nothing. */
export const isEmptyRow = (line: SheetLine): boolean =>
  [...line.hours, ...line.planned].every((h) => !h) && line.notes.every((n) => !n);

/** What one cell shows. `day` and `today` are calendar days. */
export const cellFor = (line: SheetLine, index: number, day: string, today: string): Cell => {
  const worked = line.hours[index];
  const planned = line.planned[index];
  if (day > today) return { hours: planned || 0, into: "planned", isGuess: false };
  if (worked !== null && worked !== undefined) return { hours: worked, into: "hours", isGuess: false };
  return { hours: planned || 0, into: "hours", isGuess: !!planned };
};

/**
 * The lines after a value is typed into a cell, or null when nothing changes (the same value,
 * something that is not hours, a locked cell). Clearing a cell empties it: null, not 0.
 */
export const typedInto = (lines: SheetLine[], row: number, index: number, cell: Cell, typed: string,
                          locked = false): SheetLine[] | null => {
  if (locked) return null;
  const text = typed.trim();
  const value = text === "" ? null : Math.round(parseFloat(text) * 100) / 100;
  if (value !== null && (!Number.isFinite(value) || value < 0 || value > 24)) return null;
  const line = lines[row];
  if (!line) return null;
  const now = line[cell.into][index] ?? null;
  // Confirming a guess writes the planned hours as hours worked, though the number is the same.
  if (value === now && !(cell.isGuess && value !== null)) return null;
  if (value === null && now === null) return null;
  const next = { ...line, [cell.into]: line[cell.into].map((h, i) => (i === index ? value : h)) };
  return lines.map((l, i) => (i === row ? next : l));
};

/** Hours a row, a day, or the week adds up to: what each cell shows, guesses included. */
export const totals = (lines: SheetLine[], days: string[], today: string) => {
  const shown = lines.map((l) => days.map((d, i) => cellFor(l, i, d, today).hours));
  const round = (n: number) => Math.round(n * 100) / 100;
  const byRow = shown.map((r) => round(r.reduce((a, b) => a + b, 0)));
  const byDay = days.map((_, i) => round(shown.reduce((sum, r) => sum + r[i], 0)));
  return { byRow, byDay, week: round(byDay.reduce((a, b) => a + b, 0)) };
};

/** Which cells an invoice has billed: `rowKey|index`, from the sheet's billed entries. */
export const billedCells = (sheet: TimeSheet | null, entries: (WorkKey & { dt_begin: number; item?: number | null; status?: string | null })[]): Set<string> => {
  const out = new Set<string>();
  if (!sheet) return out;
  for (const e of entries) {
    if (e.status !== "billed") continue;
    const index = Math.round((Number(e.dt_begin) - Number(sheet.dt_begin)) / (24 * HOUR));
    if (index >= 0 && index < DAYS) out.add(`${rowKey({ ...e, item_id: e.item_id ?? e.item })}|${index}`);
  }
  return out;
};

/** Hours as a person writes them: 2, 2.5, 0.25; nothing for zero. */
export const showHours = (h: number): string => (h ? String(Math.round(h * 100) / 100) : "");
