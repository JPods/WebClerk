import { describe, expect, it } from "vitest";
import { PX_PER_DAY, barInRow, fitPxPerDay, fitRowHeight, resolveScale, scaleButtons, scalesForWidth } from "./ganttScale";

describe("the Gantt's horizontal scale", () => {
  it("draws a day narrower at each wider scale, so changing the scale changes the chart", () => {
    const widths = (["day", "week", "month", "quarter"] as const).map((k) => resolveScale(k, 300, 1200).pxPerDay);
    expect(widths).toEqual([PX_PER_DAY.day, PX_PER_DAY.week, PX_PER_DAY.month, PX_PER_DAY.quarter]);
    expect([...widths].sort((a, b) => b - a)).toEqual(widths);
    expect(new Set(widths).size).toBe(4);
  });

  it("offers Scale to Fit", () => {
    expect(scaleButtons.map((b) => b.label)).toContain("Scale to Fit");
  });

  it("fits the whole range to the window", () => {
    const { pxPerDay } = resolveScale("fit", 324, 1296);
    expect(pxPerDay * 324).toBeCloseTo(1296);
    expect(fitPxPerDay(10, 1000)).toBe(100);
  });

  it("never draws a day at nothing, and survives a window not measured yet", () => {
    expect(fitPxPerDay(100000, 800)).toBeGreaterThan(0);
    expect(fitPxPerDay(300, 0)).toBe(PX_PER_DAY.month);
    expect(fitPxPerDay(0, 800)).toBe(PX_PER_DAY.month);
  });

  it("picks header rows that suit the fitted width", () => {
    expect(scalesForWidth(40)[1].unit).toBe("day");
    expect(scalesForWidth(8)[1].unit).toBe("week");
    expect(scalesForWidth(2)[1].unit).toBe("month");
    expect(scalesForWidth(0.4)[1].unit).toBe("quarter");
  });

  it("applies the window zoom to a named scale only", () => {
    expect(resolveScale("month", 300, 1200, 2).pxPerDay).toBe(PX_PER_DAY.month * 2);
    expect(resolveScale("fit", 300, 1200, 2).pxPerDay).toBe(4);
  });

  it("reads a scale it does not know as Month", () => {
    expect(resolveScale("year" as never, 300, 1200).pxPerDay).toBe(PX_PER_DAY.month);
  });

  it("offers a fit of both axes, which fits the width as Scale to Fit does", () => {
    expect(scaleButtons.map((b) => b.id)).toContain("fit_both");
    expect(resolveScale("fit_both", 324, 1296).pxPerDay).toBeCloseTo(4);
  });

  it("thins the rows until every task shows, and never fattens them", () => {
    expect(fitRowHeight(192, 576, 38)).toBe(3);
    expect(192 * fitRowHeight(192, 576, 38)).toBeLessThanOrEqual(576);
    expect(fitRowHeight(5, 600, 38)).toBe(38);
    expect(fitRowHeight(5000, 600, 38)).toBe(2);
    expect(fitRowHeight(10, 0, 38)).toBe(38);
  });

  it("keeps a bar visible in the thinnest row", () => {
    expect(barInRow(38)).toEqual({ offset: 2, height: 34 });
    expect(barInRow(3)).toEqual({ offset: 0, height: 2 });
    expect(barInRow(2).height).toBeGreaterThan(0);
  });
});
