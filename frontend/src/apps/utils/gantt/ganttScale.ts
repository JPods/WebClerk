/**
 * The Gantt's horizontal scale: how many pixels one day takes, and which header rows suit it.
 *
 * Each named scale has its own width per day, so Day, Week, Month and Quarter each show a
 * different span of time in the same window. "Scale to Fit" takes the width from the window:
 * the whole date range fills it, and the header rows are the ones that stay readable at
 * that width.
 */
import { format as dateFnsFormat } from "date-fns";
import type { GanttScaleConfig } from "./gantt.types";

export type ScalePresetKey = "day" | "week" | "month" | "quarter" | "fit" | "fit_both";
type NamedScale = Exclude<ScalePresetKey, "fit" | "fit_both">;

/** Pixels one day takes at each named scale. */
export const PX_PER_DAY: Record<NamedScale, number> = { day: 40, week: 20, month: 8, quarter: 3 };

/** The narrowest a day may be drawn; below this a bar is no longer a mark. */
export const MIN_PX_PER_DAY = 0.25;

export const scalePresets: Record<NamedScale, GanttScaleConfig[]> = {
  day: [
    { unit: "month", step: 1, format: (d: Date) => dateFnsFormat(d, "MMMM yyyy") },
    { unit: "day", step: 1, format: (d: Date) => dateFnsFormat(d, "EEE d") },
  ],
  week: [
    { unit: "month", step: 1, format: (d: Date) => dateFnsFormat(d, "MMMM yyyy") },
    { unit: "day", step: 1, format: (d: Date) => dateFnsFormat(d, "d") },
  ],
  month: [
    { unit: "month", step: 1, format: (d: Date) => dateFnsFormat(d, "MMMM yyyy") },
    { unit: "week", step: 1, format: (d: Date) => dateFnsFormat(d, "d") },
  ],
  quarter: [
    { unit: "year", step: 1, format: (d: Date) => dateFnsFormat(d, "yyyy") },
    { unit: "month", step: 1, format: (d: Date) => dateFnsFormat(d, "MMM") },
  ],
};

/** Below this even month names do not fit; the header is years over quarters. */
const yearsAndQuarters: GanttScaleConfig[] = [
  { unit: "year", step: 1, format: (d: Date) => dateFnsFormat(d, "yyyy") },
  { unit: "quarter", step: 1, format: (d: Date) => dateFnsFormat(d, "QQQ") },
];

export const scaleButtons: Array<{ id: ScalePresetKey; label: string }> = [
  { id: "day", label: "Day" },
  { id: "week", label: "Week" },
  { id: "month", label: "Month" },
  { id: "quarter", label: "Quarter" },
  { id: "fit", label: "Scale to Fit" },
  { id: "fit_both", label: "Fit Both Axes" },
];

/** A fit never squeezes the chart narrower than this, however far the words spill. */
export const FIT_MIN_WIDTH = 240;
/** How many times a fit is drawn again to take back room for words that spill past the end. */
export const FIT_MAX_ROUNDS = 4;

/** Both fits take the day's width from the window; "fit_both" takes the row's height too. */
export const isFit = (preset: ScalePresetKey): boolean => preset === "fit" || preset === "fit_both";

/** The thinnest a row may be drawn: still a line you can see and point at. */
export const MIN_ROW_HEIGHT = 2;
/** Below this a row has no room for words; the bar is drawn alone. */
export const ROW_TEXT_MIN_HEIGHT = 16;

/** The row height that makes `rows` fill `height` pixels, never taller than a normal row. */
export const fitRowHeight = (rows: number, height: number, normal: number): number => {
  if (!(rows > 0) || !(height > 0)) return normal;
  return Math.max(MIN_ROW_HEIGHT, Math.min(normal, Math.floor(height / rows)));
};

/** Where a bar sits in its row: normal rows keep a 2px gap above and below; thin rows use it all. */
export const barInRow = (rowHeight: number): { offset: number; height: number } =>
  rowHeight >= 10 ? { offset: 2, height: rowHeight - 4 } : { offset: 0, height: Math.max(1, rowHeight - 1) };

/** The width of one day that makes `totalDays` fill `width` pixels. */
export const fitPxPerDay = (totalDays: number, width: number): number => {
  if (!(totalDays > 0) || !(width > 0)) return PX_PER_DAY.month;
  return Math.max(MIN_PX_PER_DAY, width / totalDays);
};

/** The header rows that stay readable when a day is `pxPerDay` wide. */
export const scalesForWidth = (pxPerDay: number): GanttScaleConfig[] => {
  if (pxPerDay >= 30) return scalePresets.day;
  if (pxPerDay >= 14) return scalePresets.week;
  if (pxPerDay >= 4) return scalePresets.month;
  if (pxPerDay >= 0.9) return scalePresets.quarter;
  return yearsAndQuarters;
};

/** What the timeline is drawn with: the width of a day and its header rows. */
export const resolveScale = (
  preset: ScalePresetKey, totalDays: number, width: number, zoom = 1,
): { pxPerDay: number; scales: GanttScaleConfig[] } => {
  if (isFit(preset)) {
    const pxPerDay = fitPxPerDay(totalDays, width);
    return { pxPerDay, scales: scalesForWidth(pxPerDay) };
  }
  const named: NamedScale = preset in scalePresets ? (preset as NamedScale) : "month";
  return { pxPerDay: Math.max(MIN_PX_PER_DAY, PX_PER_DAY[named] * zoom), scales: scalePresets[named] };
};
