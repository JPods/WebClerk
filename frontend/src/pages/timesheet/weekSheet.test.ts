import { describe, expect, it } from "vitest";
import { addDays, cellFor, changeFor, rowsFor, showHours, totals, weekDays, weekStart, type TimeEntry } from "./weekSheet";

const TODAY = "2026-12-16";                       // a Wednesday
const line = { order_line: 7, project_id: 3 };
const pto = { project_id: 9 };
const e = (id: number, day: string, hours: number, extra: Partial<TimeEntry> = {}): TimeEntry =>
  ({ id, work_date: day, hours, purpose: "actual", order_line: 7, project_id: 3, ...extra });

describe("the week sheet", () => {
  it("runs Monday to Sunday, whatever day it is opened on", () => {
    expect(weekStart(TODAY)).toBe("2026-12-14");
    expect(weekStart("2026-12-20")).toBe("2026-12-14");          // Sunday belongs to the week before it ends
    expect(weekDays("2026-12-14")).toEqual(["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-19", "2026-12-20"]);
    expect(addDays("2026-12-28", 7)).toBe("2027-01-04");
  });

  it("keeps rows where they are: pinned ones in the order pinned, then other work with hours", () => {
    const other = e(2, "2026-12-15", 8, { order_line: null, project_id: 9 });
    const rows = rowsFor([other, e(1, "2026-12-14", 2)], [{ order_line: 12 }, line]);
    expect(rows.map((r) => r.order_line ?? `p${r.project_id}`)).toEqual([12, 7, "p9"]);
    // the server answering in another order moves nothing
    expect(rowsFor([e(1, "2026-12-14", 2), other], [{ order_line: 12 }, line])).toEqual(rows);
    expect(rowsFor([other, e(1, "2026-12-14", 2)], []).map((r) => r.order_line ?? `p${r.project_id}`)).toEqual([7, "p9"]);
  });

  it("shows what was worked on a day behind, and the plan on a day to come", () => {
    const entries = [e(1, "2026-12-15", 3), e(2, "2026-12-15", 4, { purpose: "planned" }), e(3, "2026-12-18", 6, { purpose: "planned" })];
    expect(cellFor(entries, line, "2026-12-15", TODAY)).toMatchObject({ hours: 3, purpose: "actual", isGuess: false });
    expect(cellFor(entries, line, "2026-12-18", TODAY)).toMatchObject({ hours: 6, purpose: "planned", isGuess: false });
  });

  it("offers the plan as a guess on a day that has arrived with nothing entered", () => {
    const cell = cellFor([e(2, TODAY, 4, { purpose: "planned" })], line, TODAY, TODAY);
    expect(cell).toMatchObject({ hours: 4, isGuess: true, purpose: "actual" });
    expect(cell.entry).toBeUndefined();                             // confirming it makes the actual entry
    expect(changeFor(cell, line, TODAY, "4")).toEqual({ kind: "create", values: { work_date: TODAY, hours: 4, purpose: "actual", order_line: 7 } });
  });

  it("locks hours an invoice has billed", () => {
    const cell = cellFor([e(1, "2026-12-14", 2, { status: "billed" })], line, "2026-12-14", TODAY);
    expect(cell.locked).toBe(true);
    expect(changeFor(cell, line, "2026-12-14", "5")).toEqual({ kind: "none" });
  });

  it("turns what is typed into one change", () => {
    const empty = cellFor([], pto, "2026-12-17", TODAY);
    expect(changeFor(empty, pto, "2026-12-17", "8")).toEqual({ kind: "create", values: { work_date: "2026-12-17", hours: 8, purpose: "planned", project_id: 9 } });
    expect(changeFor(empty, pto, "2026-12-17", "")).toEqual({ kind: "none" });
    const filled = cellFor([e(1, "2026-12-14", 2)], line, "2026-12-14", TODAY);
    expect(changeFor(filled, line, "2026-12-14", "2.5")).toEqual({ kind: "update", id: 1, hours: 2.5 });
    expect(changeFor(filled, line, "2026-12-14", "2")).toEqual({ kind: "none" });
    expect(changeFor(filled, line, "2026-12-14", "")).toEqual({ kind: "delete", id: 1 });
    for (const bad of ["25", "-1", "abc"]) expect(changeFor(filled, line, "2026-12-14", bad)).toEqual({ kind: "none" });
  });

  it("adds up rows, days and the week from what the cells show", () => {
    const entries = [e(1, "2026-12-14", 2), e(2, "2026-12-15", 3.5), e(3, "2026-12-14", 8, { order_line: null, project_id: 9 }), e(4, "2026-12-18", 6, { purpose: "planned" })];
    const t = totals(entries, [line, pto], weekDays("2026-12-14"), TODAY);
    expect(t.byRow).toEqual([11.5, 8]);
    expect(t.byDay).toEqual([10, 3.5, 0, 0, 6, 0, 0]);
    expect(t.week).toBe(19.5);
  });

  it("writes hours as a person does", () => {
    expect([showHours(2), showHours(2.5), showHours(0)]).toEqual(["2", "2.5", ""]);
  });
});
