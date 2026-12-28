import { describe, expect, it } from "vitest";
import {
  addDays, balanceOf, carried, cellFor, fullLine, hoursTyped, isEmptyLine, linesOf, parseDestination, showDifference,
  showHours, strays, totals, typedInto, typedOf, waitingCount, weekDays, weekQuery, weekStart, withLine, withNewLine,
  withoutLine, type TimeSheet, type WeekEntry,
} from "./weekSheet";

const MONDAY = "2026-12-14";
const TODAY = "2026-12-16";                       // a Wednesday
const days = weekDays(MONDAY);
const task = fullLine({ key: "a", order_line: 7, planned: [null, 4, 4, null, 6] });
const pto = fullLine({ key: "b", project_id: 9 });

const entry = (part: Partial<WeekEntry>): WeekEntry => ({
  id: 1, source: "typed", day: 0, line_key: "a", hours: 2, dt_begin: 0, dt_end: null, action_id: null, action: "",
  order_line: 7, invoice_id: null, customer_id: null, is_billable: true, is_dismissed: false, status: "open",
  is_approved: false, is_billed: false, is_applied: false, invoice_line: null, is_running: false, notes: "", on_line: true, ...part,
});

describe("the week sheet", () => {
  it("runs Monday to Sunday, whatever day it is opened on", () => {
    expect(weekStart(TODAY)).toBe(MONDAY);
    expect(weekStart("2026-12-20")).toBe(MONDAY);
    expect(days).toEqual(["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-19", "2026-12-20"]);
    expect(addDays("2026-12-28", 7)).toBe("2027-01-04");
  });

  it("names the same week to the server whatever zone the reader is in, for a company in any zone", () => {
    const hour = 3600000;
    const q = weekQuery(MONDAY);
    expect(q.moment).toBe(Date.UTC(2026, 11, 14, 12));     // not the reader's own noon (L5-006)
    for (const company of [-12, -5, 0, 5.5, 13, 14]) {
      const begins = Date.UTC(2026, 11, 14, 0, 1) - company * hour;      // 00:01 Monday there
      expect(q.moment).toBeGreaterThanOrEqual(begins - 60000);          // midnight: already that Monday
      expect(q.moment).toBeLessThan(begins + 168 * hour);
      expect(begins).toBeGreaterThanOrEqual(q.from);
      expect(begins).toBeLessThanOrEqual(q.to);
      expect(begins - 168 * hour).toBeLessThan(q.from);
      expect(begins + 168 * hour).toBeGreaterThan(q.to);
    }
  });

  it("gives every line seven planned positions and every field, whatever was stored", () => {
    const sheet = { id: 1, dt_begin: 0, config: { lines: [{ key: "k", item_id: 3, planned: [1] }] } } as TimeSheet;
    const [line] = linesOf(sheet);
    expect(line.planned).toEqual([1, null, null, null, null, null, null]);
    expect([line.order_line, line.invoice_id, line.customer_id, line.is_kept, line.is_billable]).toEqual([null, null, null, false, undefined]);
  });

  it("starts a new week with the kept lines, or with none kept, all of them, nothing planned", () => {
    expect(carried([{ ...task, is_kept: true }, pto]).map((l) => l.key)).toEqual(["a"]);
    const all = carried([task, pto]);
    expect(all.map((l) => l.key)).toEqual(["a", "b"]);
    expect(all[0].planned.every((h) => h === null)).toBe(true);
  });

  it("places each typed entry on its line and day, as the server said", () => {
    const typed = typedOf([entry({ day: 1 }), entry({ id: 2, day: 3, line_key: "b" }), entry({ id: 3, source: "clock", day: 2 })], "a");
    expect(typed.map((e) => e?.id ?? null)).toEqual([null, 1, null, null, null, null, null]);
  });

  it("shows the plan ahead, the hours behind, and the plan as a guess where nothing was entered", () => {
    const worked = entry({ day: 1, hours: 3.5 });
    expect(cellFor(task, null, 4, days[4], TODAY)).toMatchObject({ hours: 6, into: "planned", isGuess: false });
    expect(cellFor(task, worked, 1, days[1], TODAY)).toMatchObject({ hours: 3.5, into: "hours", isGuess: false, waiting: true });
    expect(cellFor(task, null, 2, days[2], TODAY)).toMatchObject({ hours: 4, into: "hours", isGuess: true });
    expect(cellFor(task, null, 0, days[0], TODAY)).toMatchObject({ hours: 0, isGuess: false });
    expect(cellFor(task, entry({ is_billed: true, is_approved: true }), 0, days[0], TODAY)).toMatchObject({ locked: true, waiting: false });
    expect(cellFor(task, entry({ is_dismissed: true }), 0, days[0], TODAY)).toMatchObject({ hours: 0, waiting: false });
  });

  it("reads typed hours, empty as 0", () => {
    expect([hoursTyped(""), hoursTyped("2.555"), hoursTyped("25"), hoursTyped("x"), hoursTyped("-1")]).toEqual([0, 2.56, null, null, null]);
  });

  it("turns typing into a new entry, a changed entry, a plan, or nothing", () => {
    const at = (i: number, e: WeekEntry | null = null) => cellFor(task, e, i, days[i], TODAY);
    expect(typedInto(task, 0, at(0), "2")).toEqual({ kind: "make", hours: 2 });
    expect(typedInto(task, 0, at(0), "")).toEqual({ kind: "none" });
    expect(typedInto(task, 2, at(2), "4")).toEqual({ kind: "make", hours: 4 });          // confirming a guess
    const worked = entry({ day: 1, hours: 3 });
    expect(typedInto(task, 1, at(1, worked), "3")).toEqual({ kind: "none" });
    expect(typedInto(task, 1, at(1, worked), "")).toEqual({ kind: "change", entry: worked, hours: 0 });   // emptied: 0 hours
    expect(typedInto(task, 4, at(4), "8")).toEqual({ kind: "plan", planned: [null, 4, 4, null, 8, null, null] });
    expect(typedInto(task, 4, at(4), "")).toEqual({ kind: "plan", planned: [null, 4, 4, null, null, null, null] });
    expect(typedInto(task, 0, cellFor(task, entry({ is_billed: true }), 0, days[0], TODAY), "9")).toEqual({ kind: "none" });
    expect(typedInto(task, 0, at(0), "abc")).toEqual({ kind: "none" });
  });

  it("adds up lines, days and the week, clock rows included", () => {
    const entries = [entry({ day: 0, hours: 2 }), entry({ id: 2, day: 1, hours: 3.5 }), entry({ id: 3, day: 0, line_key: "b", hours: 8 })];
    const clock = [{ action_id: 5, action: "Survey", hours: [1, 0, 0.5, 0, 0, 0, 0], entries: [9] }];
    const t = totals([task, pto], entries, clock, days, TODAY);
    expect(t.byRow).toEqual([2 + 3.5 + 4 + 6, 8]);   // Tuesday worked, Wednesday a guess, Friday the plan
    expect(t.clockByRow).toEqual([1.5]);
    expect(t.byDay.slice(0, 3)).toEqual([11, 3.5, 4.5]);
    expect(t.week).toBe(25);
  });

  it("finds entries on a line no longer there, and counts those waiting approval", () => {
    const entries = [entry({}), entry({ id: 2, on_line: false }), entry({ id: 3, is_approved: true }),
      entry({ id: 4, source: "clock", is_running: true }), entry({ id: 5, status: "delete" })];
    expect(strays(entries).map((e) => e.id)).toEqual([2]);
    expect(waitingCount(entries)).toBe(2);
  });

  it("reads a destination as an order, an invoice or a customer, never an order's line (Q529)", () => {
    expect(parseDestination(" ")).toEqual({ kind: "none" });
    expect(parseDestination("1005-so")).toEqual({ kind: "order", ida: "1005-so" });
    expect(parseDestination("1005-SO.2")).toEqual({ kind: "order", ida: "1005-SO" });
    expect(parseDestination("1097-inv")).toEqual({ kind: "invoice", ida: "1097-inv" });
    expect(parseDestination("Acme")).toEqual({ kind: "customer", text: "Acme" });
  });

  it("changes, clones and takes off lines", () => {
    expect(withLine([task, pto], "b", { is_kept: true })[1].is_kept).toBe(true);
    const cloned = withNewLine([task], { ...task, order_line: null });
    expect(cloned).toHaveLength(2);
    expect(cloned[1]).toMatchObject({ key: "", order_line: null, is_kept: false });
    expect(cloned[1].planned.every((h) => h === null)).toBe(true);
    expect(withoutLine([task, pto], "a")).toEqual([pto]);
    expect(isEmptyLine(pto, [])).toBe(true);
    expect(isEmptyLine(pto, [entry({ line_key: "b" })])).toBe(false);
    expect(isEmptyLine(task, [])).toBe(false);
  });

  it("finds a line's invoice balances and writes them signed", () => {
    const b = [{ invoice_line: 1, invoice_id: 2, invoice: "1097-inv", quantity: 4, hours: 3, difference: 1, line_key: "a", action_id: null, day: 0 },
      { invoice_line: 3, invoice_id: 2, invoice: "1097-inv", quantity: 1, hours: 1.25, difference: -0.25, line_key: "", action_id: 5, day: 0 }];
    expect(balanceOf(b, { key: "a" }).map((x) => x.invoice_line)).toEqual([1]);
    expect(balanceOf(b, { action_id: 5 }).map((x) => x.invoice_line)).toEqual([3]);
    expect([showDifference(1), showDifference(-0.25), showDifference(0)]).toEqual(["+1", "-0.25", ""]);
    expect([showHours(0), showHours(2.5)]).toEqual(["", "2.5"]);
  });
});
