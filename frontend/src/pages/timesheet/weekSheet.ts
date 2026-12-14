/**
 * The week sheet's arithmetic: which days a week holds, which entry a cell shows, and the totals.
 *
 * A row is a piece of work (an order's task line, or a project with no order); a column is a
 * calendar day; a cell is one time_entry. A day is a calendar date ("2026-12-14"), never a
 * moment, so a sheet reads the same in every time zone.
 *
 * Hours already worked are `actual`; hours forecast are `planned`. A day to come shows its plan.
 * Today and the days behind show what was worked, and where nothing was entered yet the plan is
 * shown as a guess (dashed) until the person confirms or changes it.
 */

export type Purpose = "actual" | "planned";

export interface TimeEntry {
  id: number;
  contact?: number | null;
  work_date: string;            // YYYY-MM-DD
  hours: number | string;
  purpose?: Purpose | null;
  order_line?: number | null;
  project_id?: number | null;
  action_id?: number | null;
  status?: string | null;
  notes?: string;
  rate?: number | string;
}

/** What a row is for. An order line wins; a project alone is time with no order. */
export interface WorkKey {
  order_line?: number | null;
  project_id?: number | null;
}

export interface Cell {
  /** What the cell shows. */
  hours: number;
  /** The entry typing in this cell changes, if there is one. */
  entry?: TimeEntry;
  /** The purpose a value typed here is saved with. */
  purpose: Purpose;
  /** True when the shown hours are a plan standing in for hours not yet entered. */
  isGuess: boolean;
  /** Billed hours are locked. */
  locked: boolean;
}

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
export const weekStart = (day: string): string => {
  const weekday = fromDay(day).getDay();          // 0 Sunday … 6 Saturday
  return addDays(day, -((weekday + 6) % 7));
};

/** The seven days of the week that starts on `monday`. */
export const weekDays = (monday: string): string[] => Array.from({ length: 7 }, (_, i) => addDays(monday, i));

export const rowKey = (w: WorkKey): string => (w.order_line ? `line:${w.order_line}` : `project:${w.project_id ?? 0}`);

export const workOf = (e: TimeEntry): WorkKey =>
  e.order_line ? { order_line: Number(e.order_line), project_id: e.project_id ?? null } : { project_id: e.project_id ?? null };

const num = (v: unknown): number => {
  const n = typeof v === "number" ? v : parseFloat(String(v ?? ""));
  return Number.isFinite(n) ? n : 0;
};

/**
 * The rows a sheet shows, in an order that does not move while a person types: the pinned rows
 * as they were pinned, then any other work with hours this week, ordered by what it is.
 */
export const rowsFor = (entries: TimeEntry[], pinned: WorkKey[]): WorkKey[] => {
  const seen = new Map<string, WorkKey>();
  const add = (w: WorkKey) => {
    if (!w.order_line && !w.project_id) return;
    if (!seen.has(rowKey(w))) seen.set(rowKey(w), w);
  };
  pinned.forEach(add);
  entries.map(workOf).sort((x, y) => rowKey(x).localeCompare(rowKey(y), undefined, { numeric: true })).forEach(add);
  return [...seen.values()];
};

/** What one cell shows, given today's calendar day. */
export const cellFor = (entries: TimeEntry[], row: WorkKey, day: string, today: string): Cell => {
  const here = entries.filter((e) => e.work_date === day && rowKey(workOf(e)) === rowKey(row));
  const actual = here.find((e) => (e.purpose ?? "actual") === "actual");
  const planned = here.find((e) => e.purpose === "planned");
  if (day > today) {
    return { hours: num(planned?.hours), entry: planned, purpose: "planned", isGuess: false, locked: false };
  }
  if (actual) {
    return { hours: num(actual.hours), entry: actual, purpose: "actual", isGuess: false, locked: actual.status === "billed" };
  }
  return { hours: num(planned?.hours), entry: undefined, purpose: "actual", isGuess: num(planned?.hours) > 0, locked: false };
};

/** What typing a value into a cell asks the server to do. */
export type CellChange =
  | { kind: "none" }
  | { kind: "create"; values: { work_date: string; hours: number; purpose: Purpose } & WorkKey }
  | { kind: "update"; id: number; hours: number }
  | { kind: "delete"; id: number };

export const changeFor = (cell: Cell, row: WorkKey, day: string, typed: string): CellChange => {
  const text = typed.trim();
  const hours = text === "" ? 0 : parseFloat(text);
  if (!Number.isFinite(hours) || hours < 0 || hours > 24 || cell.locked) return { kind: "none" };
  const rounded = Math.round(hours * 100) / 100;
  if (cell.entry) {
    if (rounded === num(cell.entry.hours)) return { kind: "none" };
    return rounded === 0 ? { kind: "delete", id: cell.entry.id } : { kind: "update", id: cell.entry.id, hours: rounded };
  }
  if (rounded === 0) return { kind: "none" };       // nothing entered, nothing to clear
  const work: WorkKey = row.order_line ? { order_line: row.order_line } : { project_id: row.project_id };
  return { kind: "create", values: { work_date: day, hours: rounded, purpose: cell.purpose, ...work } };
};

/** Hours a row, a day, or the week adds up to: what each cell shows, guesses included. */
export const totals = (entries: TimeEntry[], rows: WorkKey[], days: string[], today: string) => {
  const byRow = rows.map((r) => days.reduce((sum, d) => sum + cellFor(entries, r, d, today).hours, 0));
  const byDay = days.map((d) => rows.reduce((sum, r) => sum + cellFor(entries, r, d, today).hours, 0));
  const round = (n: number) => Math.round(n * 100) / 100;
  return { byRow: byRow.map(round), byDay: byDay.map(round), week: round(byDay.reduce((a, b) => a + b, 0)) };
};

/** Hours as a person writes them: 2, 2.5, 0.25; nothing for zero. */
export const showHours = (h: number): string => (h ? String(Math.round(h * 100) / 100) : "");
