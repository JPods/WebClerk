import { describe, expect, it } from "vitest";
import {
  addDays, billedCells, cellFor, fullLine, isEmptyRow, linesOf, showHours, totals, typedInto, weekDays, weekQuery,
  weekStart, withRow, withStanding, withoutRow, rowKey, toggleKept, withBillable, withNote, type TimeSheet,
} from "./weekSheet";

const MONDAY = "2026-12-14";
const TODAY = "2026-12-16";                       // a Wednesday
const days = weekDays(MONDAY);
const task = fullLine({ order_line: 7, hours: [2, 3.5], planned: [null, 4, 4, null, 6] });
const pto = fullLine({ project_id: 9, hours: [8] });

describe("the week sheet", () => {
  it("runs Monday to Sunday, whatever day it is opened on", () => {
    expect(weekStart(TODAY)).toBe(MONDAY);
    expect(weekStart("2026-12-20")).toBe(MONDAY);
    expect(days).toEqual(["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-19", "2026-12-20"]);
    expect(addDays("2026-12-28", 7)).toBe("2027-01-04");
  });

  it("names a week by noon on its Monday and finds its sheet within a day either side", () => {
    const q = weekQuery(MONDAY);
    const hour = 3600000;
    expect(q.to - q.from).toBe(40 * hour);
    // 00:01 Monday in New York, read in any zone, lies inside; the weeks before and after do not
    const newYork = Date.UTC(2026, 11, 14, 5, 1);
    for (const offset of [-12, -7, 0, 5.5, 11]) {
      const noonThere = Date.UTC(2026, 11, 14, 12) - offset * hour;
      expect(newYork).toBeGreaterThanOrEqual(noonThere - 26 * hour);
      expect(newYork).toBeLessThanOrEqual(noonThere + 14 * hour);
      expect(newYork - 168 * hour).toBeLessThan(noonThere - 26 * hour);
      expect(newYork + 168 * hour).toBeGreaterThan(noonThere + 14 * hour);
    }
  });

  it("gives every line seven positions, whatever was stored", () => {
    const sheet = { id: 1, dt_begin: 0, config: { lines: [{ order_line: 7, hours: [1], planned: [], notes: [] }] } } as unknown as TimeSheet;
    const [line] = linesOf(sheet);
    expect(line.hours).toEqual([1, null, null, null, null, null, null]);
    expect([line.planned.length, line.notes.length, line.is_billable]).toEqual([7, 7, undefined]);   // billable unsaid: the server fills the item's usual
    expect(linesOf(null)).toEqual([]);
  });

  it("adds a row once, and takes one off", () => {
    const lines = withRow([task], { project_id: 9 });
    expect(lines.map((l) => l.order_line ?? `p${l.project_id}`)).toEqual([7, "p9"]);
    expect(withRow(lines, { order_line: 7 })).toBe(lines);
    expect(withoutRow(lines, 0).map((l) => l.project_id)).toEqual([9]);
    expect([isEmptyRow(lines[1]), isEmptyRow(task)]).toEqual([true, false]);
  });

  it("shows what was worked on a day behind, and the plan on a day to come", () => {
    expect(cellFor(task, 1, days[1], TODAY)).toEqual({ hours: 3.5, into: "hours", isGuess: false });
    expect(cellFor(task, 4, days[4], TODAY)).toEqual({ hours: 6, into: "planned", isGuess: false });
    expect(cellFor(task, 5, days[5], TODAY)).toEqual({ hours: 0, into: "planned", isGuess: false });
  });

  it("offers the plan as a guess on a day that has arrived with nothing entered", () => {
    const cell = cellFor(task, 2, days[2], TODAY);
    expect(cell).toEqual({ hours: 4, into: "hours", isGuess: true });
    const confirmed = typedInto([task], 0, 2, cell, "4")!;           // confirming writes it as worked
    expect(confirmed[0].hours[2]).toBe(4);
    expect(confirmed[0].planned[2]).toBe(4);
  });

  it("puts what is typed into the right array, and changes nothing otherwise", () => {
    const lines = [task, pto];
    const past = cellFor(task, 0, days[0], TODAY);
    expect(typedInto(lines, 0, 0, past, "2.5")![0].hours[0]).toBe(2.5);
    expect(typedInto(lines, 0, 0, past, "2")).toBeNull();            // the same value
    expect(typedInto(lines, 0, 0, past, "")![0].hours[0]).toBeNull();
    const future = cellFor(pto, 4, days[4], TODAY);
    const planned = typedInto(lines, 1, 4, future, "8")!;
    expect([planned[1].planned[4], planned[1].hours[4]]).toEqual([8, null]);
    expect(planned[0]).toBe(task);                                    // other rows untouched
    expect(typedInto(lines, 1, 4, future, "")).toBeNull();           // empty stays empty
    for (const bad of ["25", "-1", "abc"]) expect(typedInto(lines, 0, 0, past, bad)).toBeNull();
    expect(typedInto(lines, 0, 0, past, "5", true)).toBeNull();      // billed
  });

  it("adds up rows, days and the week from what the cells show", () => {
    const t = totals([task, pto], days, TODAY);
    expect(t.byRow).toEqual([15.5, 8]);                               // 2 + 3.5 + 4 (guess) + 6 (planned)
    expect(t.byDay).toEqual([10, 3.5, 4, 0, 6, 0, 0]);
    expect(t.week).toBe(23.5);
  });

  it("knows which cells an invoice has billed", () => {
    const begin = Date.UTC(2026, 11, 14, 5, 1);
    const sheet = { id: 1, dt_begin: begin } as TimeSheet;
    const billed = billedCells(sheet, [
      { dt_begin: begin, order_line: 7, project_id: 3, status: "billed" },
      { dt_begin: begin + 2 * 86400000 + 3600000, project_id: 9, status: "billed" },   // a clock change in the week
      { dt_begin: begin + 86400000, order_line: 7, status: "open" },
    ]);
    expect([...billed].sort()).toEqual(["line:7|0", "project:9|2"]);
  });

  it("writes hours as a person does", () => {
    expect([showHours(2), showHours(2.5), showHours(0)]).toEqual(["2", "2.5", ""]);
  });
});

describe("standing rows", () => {
  it("shows an empty row for each time item and master project the sheet does not hold", () => {
    const sheet = [fullLine({ item_id: 5, hours: [8] }), fullLine({ order_line: 340 })];
    const shown = withStanding(sheet, [{ item_id: 5 }, { item_id: 6 }, { project_id: 60 }]);
    expect(shown.map(rowKey)).toEqual(["item:5", "line:340", "item:6", "project:60"]);
    expect(shown[0].hours[0]).toBe(8);                 // the sheet's own row is kept as it is
    expect(shown.slice(2).every(isEmptyRow)).toBe(true);
    expect(rowKey({ item_id: 5, project_id: 60 })).toBe("item:5|project:60");
  });

  it("keeps a row every week as the work it is for, and stops when asked again", () => {
    const kept = toggleKept([], { ...task, item_id: 3 });
    expect(kept).toEqual([{ order_line: 7 }]);
    const more = toggleKept(kept, { item_id: 3, project_id: 9 });
    expect(more).toEqual([{ order_line: 7 }, { item_id: 3, project_id: 9 }]);
    expect(toggleKept(more, { order_line: 7 })).toEqual([{ item_id: 3, project_id: 9 }]);
    expect(withStanding([task], more).map(rowKey)).toEqual(["line:7", "item:3|project:9"]);
  });

  it("holds the person's choice of billable and a note for a day", () => {
    expect(withBillable([task, pto], 1, false).map((l) => l.is_billable)).toEqual([undefined, false]);
    const noted = withNote([task, pto], 1, 2, "Dentist")!;
    expect(noted[1].notes[2]).toBe("Dentist");
    expect(withNote(noted, 1, 2, "Dentist")).toBeNull();
    // a row with a note is not empty, so it is not offered for removal
    expect(isEmptyRow(withNote([fullLine({ item_id: 3 })], 0, 0, "x")![0])).toBe(false);
  });

  it("locks the billed day of a time item on a project", () => {
    const sheet = { id: 1, dt_begin: 0 } as TimeSheet;
    expect([...billedCells(sheet, [{ dt_begin: 24 * 3600000, item: 3, project_id: 9, status: "billed" }])]).toEqual(["item:3|project:9|1"]);
  });
});
