import { describe, expect, it } from "vitest";
import { groupWaiting } from "./WaitingToBill";

describe("hours waiting to be billed", () => {
  it("totals by order, then project, then neither, and leaves out sheets open again", () => {
    const rows = groupWaiting([
      { hours: 1, amount: 0 },
      { hours: "2.00", amount: "240.00", project_id: 9, time_sheet: 1 },
      { hours: 3, amount: 525, order_line: 7, project_id: 9, time_sheet: 1 },
      { hours: 1, amount: 100, order_line: 8, time_sheet: 1 },
      { hours: 5, amount: 500, order_line: 7, time_sheet: 2 },
    ], new Set([2]), { 7: 195, 8: 195 });
    expect(rows).toEqual([
      { order: 195, project: null, hours: 4, amount: 625 },
      { order: null, project: 9, hours: 2, amount: 240 },
      { order: null, project: null, hours: 1, amount: 0 },
    ]);
  });
});
