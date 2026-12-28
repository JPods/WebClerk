/** L5-001: hours applied to an order left Waiting to bill the moment they were applied, though no invoice had them. */
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";

const { getRecords } = vi.hoisted(() => ({ getRecords: vi.fn() }));
vi.mock("@/api/wcapi", () => ({ getRecords, refusedFrom: (_e: unknown, message: string) => ({ message }) }));

import WaitingToBill from "./WaitingToBill";

it("shows applied hours under their order until To Invoice bills them", async () => {
  const held = [
    { hours: 5, amount: 500, order_line: 8, status: "applied" },
    { hours: 1, amount: 100, order_line: 8, status: "open" },
    { hours: 9, amount: 900, order_line: 8, status: "delete" },
  ];
  getRecords.mockImplementation(async (model: string, params: Record<string, any>) => {
    if (model === "time_entry") {
      const asked = String(params.status__in ?? params.status).split(",");
      return { results: held.filter((e) => asked.includes(e.status)) };
    }
    if (model === "order_line") return { results: [{ id: 8, order_id: 195 }] };
    return { results: model === "order" ? [{ id: 195, ida: "1005-so" }] : [] };
  });
  render(<MemoryRouter><WaitingToBill stamp={1} /></MemoryRouter>);
  expect(await screen.findByText(/applied: open the order: Workflow, To Invoice/)).toBeTruthy();
  expect(screen.getByText(/not applied yet: Apply on My Week/)).toBeTruthy();
  expect(screen.getAllByRole("link", { name: "1005-so" })).toHaveLength(2);
  const hours = screen.getAllByRole("row").map((r) => r.textContent);
  expect(hours[0]).toContain("5 h");
  expect(hours[1]).toContain("1 h");
});
