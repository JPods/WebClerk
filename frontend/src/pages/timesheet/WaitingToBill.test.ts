import { describe, expect, it } from "vitest";
import { groupWaiting } from "./WaitingToBill";

describe("hours waiting to be billed", () => {
  it("totals by order, invoice, customer, then project, then neither", () => {
    const rows = groupWaiting([
      { hours: 1, amount: 0 },
      { hours: "2.00", amount: "240.00", project_id: 9 },
      { hours: 3, amount: 525, order_line: 7, project_id: 9 },
      { hours: 1, amount: 100, order_line: 8 },
      { hours: 2, amount: 200, invoice_id: 44 },
      { hours: 4, amount: 400, customer_id: 12, project_id: 9 },
    ], { 7: 195, 8: 195 });
    expect(rows).toEqual([
      { order: 195, invoice: null, customer: null, project: null, hours: 4, amount: 625 },
      { order: null, invoice: 44, customer: null, project: null, hours: 2, amount: 200 },
      { order: null, invoice: null, customer: 12, project: null, hours: 4, amount: 400 },
      { order: null, invoice: null, customer: null, project: 9, hours: 2, amount: 240 },
      { order: null, invoice: null, customer: null, project: null, hours: 1, amount: 0 },
    ]);
  });
});
