import { describe, expect, it } from "vitest";
import { modelsToOffer } from "./AppSidebar";

describe("the sidebar's model picker", () => {
  it("offers every model the server lists, after the ones it knows, once each", () => {
    const offered = modelsToOffer(["quote", "order"], ["order", "project", "Document", "bundle", "project"]);
    expect(offered).toEqual(["quote", "order", "bundle", "document", "project"]);
  });

  it("leaves a dashboard's name to the dashboards", () => {
    expect(modelsToOffer(["order"], ["gantt", "project"], ["gantt"])).toEqual(["order", "project"]);
  });

  it("keeps the models it knows when the server has not answered", () => {
    expect(modelsToOffer(["quote", "order"], [])).toEqual(["quote", "order"]);
  });
});
