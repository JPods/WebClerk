import { beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";

const { post, get } = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }));
vi.mock("@/api/axios", () => ({ default: { post, get, put: vi.fn(), delete: vi.fn() } }));

import { completeWorkorder, expandWorkorder, getInventoryLayers } from "../workorderApi";

/** L4a-045: the stock pages reach the server by wcapi.ts alone. */
describe("the stock pages' calls", () => {
  beforeEach(() => { post.mockReset(); get.mockReset(); });

  it("run a work order's commands on its record and give back what the command answered", async () => {
    post.mockResolvedValue({ data: { data: { result: { lines_created: 2 } } } });
    expect(await expandWorkorder(7, 9, 1)).toEqual({ lines_created: 2 });
    expect(post).toHaveBeenCalledWith("/wcapi/workorder/7/expand/", { line_id: 9, depth: 1 });
    await completeWorkorder(7);
    expect(post).toHaveBeenLastCalledWith("/wcapi/workorder/7/complete/", {});
  });

  it("read an item's layers", async () => {
    get.mockResolvedValue({ data: { data: [{ layer_id: 1 }] } });
    expect(await getInventoryLayers({ item_id: 3 })).toEqual([{ layer_id: 1 }]);
    expect(get).toHaveBeenCalledWith("/wcapi/products/inventory/layers/", { params: { item_id: 3 } });
  });

  it("have no axios of their own", () => {
    for (const file of ["src/api/workorderApi.ts", "src/pages/admin/InventoryDashboard.tsx",
                        "src/apps/products/pages/CycleCountMobile.tsx"]) {
      expect(readFileSync(file, "utf8")).not.toMatch(/apiClient|axios/);
    }
  });
});
