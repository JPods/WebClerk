/**
 * clock.ts — the clock on actions, as the browser sees it (Bill, 2026-12-19, Q396).
 *
 * The server keeps the time (backend apps/core/services/action_clock.py); this sends the
 * commands and holds one list of the signed-in person's running clocks, which every clock
 * button, the floating window and the /clock page share. It is read once and after each
 * command, never polled.
 *
 * Two answers need a person: another clock is running (stop it, keep both), and a clock left on
 * for more than a day (when did the work stop?). They are held in `question`, which
 * RunningClocks shows as a dialog wherever the person is.
 */
import { useSyncExternalStore } from "react";
import apiClient from "@/api/axios";
import { recordPath, refusedFrom } from "@/api/wcapi";

export interface TimeSpan {
  id: string;
  who?: number | null;
  dt_in?: number | null;
  dt_out?: number | null;
  elapsed_ms?: number | null;
  percent_active?: number;
  reason?: string;
  notes?: string;
  tags?: string[];
  issue?: string | null;
  /** Set when the span is accounted for on a week sheet: its times are then fixed. */
  linked?: { time_sheet?: number; dismissed?: boolean } | null;
}
export interface ActionTimes { entries: TimeSpan[]; total_elapsed_ms?: number | null; total_active_ms?: number | null }
export interface RunningClock {
  action_id: number; ida?: string; action: string; id: string; dt_in: number; reason: string; order: string; company: string;
}
export type ClockQuestion =
  | { kind: "running"; actionId: number; running: RunningClock[] }
  | { kind: "too_long"; actionId: number; id: string; dtIn: number; message: string };
export interface ClockState { read: boolean; running: RunningClock[]; question: ClockQuestion | null; message: string }

/** What the server's moment is ahead of this browser's, so an elapsed time reads true. */
let ahead = 0;
let state: ClockState = { read: false, running: [], question: null, message: "" };
const watchers = new Set<() => void>();
const timesWatchers = new Map<number, Set<(times: ActionTimes) => void>>();

const set = (next: Partial<ClockState>) => { state = { ...state, ...next }; watchers.forEach((w) => w()); };
const subscribe = (w: () => void) => { watchers.add(w); return () => { watchers.delete(w); }; };
export const clockState = () => state;
export const useClocks = (): ClockState => useSyncExternalStore(subscribe, clockState, clockState);
export const serverNow = () => Date.now() + ahead;

/** Hear an action's spans when a command anywhere on the screen changes them. */
export const watchTimes = (actionId: number, heard: (times: ActionTimes) => void) => {
  const all = timesWatchers.get(actionId) || new Set();
  all.add(heard); timesWatchers.set(actionId, all);
  return () => { all.delete(heard); };
};
const tell = (actionId: number, times: ActionTimes) => timesWatchers.get(actionId)?.forEach((w) => w(times));

export const clearMessage = () => set({ message: "" });
export const cancelQuestion = () => set({ question: null });

export async function readClocks(contactId: number): Promise<void> {
  try {
    const result = (await apiClient.post(`${recordPath("contact", contactId)}clocks/`, {})).data?.data?.result;
    if (result?.now) ahead = result.now - Date.now();
    set({ read: true, running: result?.running || [] });
  } catch (err) {
    set({ read: true, message: refusedFrom(err, "Could not read your running clocks.").message });
  }
}

export type ClockVerb = "clock_in" | "clock_out" | "clock_change" | "clock_remove";

/** Send a clock command. False when it was not done; the reason is in `message` or `question`. */
export async function clock(verb: ClockVerb, actionId: number, body: Record<string, unknown> = {}): Promise<boolean> {
  try {
    const result = (await apiClient.post(`${recordPath("action", actionId)}${verb}/`, body)).data?.data?.result;
    set({ running: result?.running || [], question: null, message: "" });
    if (result?.times) tell(actionId, result.times);
    for (const other of result?.stopped || []) tell(other.action_id, other.times);
    return true;
  } catch (err: any) {
    // the server's sentence alone: its details (ids, moments) are for this code
    const refusal = refusedFrom(err, "The time was not saved.");
    const said = err?.response?.data?.message || refusal.message;
    const details = (refusal.details || {}) as any;
    if (refusal.code === "clock_running") {
      set({ running: details.running || state.running, message: "",
        question: { kind: "running", actionId, running: details.running || [] } });
    } else if (refusal.code === "clock_too_long" && details.id && verb !== "clock_change") {
      set({ message: "", question: { kind: "too_long", actionId: details.action_id, id: details.id, dtIn: details.dt_in,
        message: said } });
    } else {
      set({ question: null, message: said });
    }
    return false;
  }
}

const pad = (n: number) => String(n).padStart(2, "0");

/** 45s, 12m, 3h 05m. */
export const showElapsed = (ms: number): string => {
  const sec = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
  return h ? `${h}h ${pad(m)}m` : m ? `${m}m` : `${sec}s`;
};

/** A moment as a datetime-local field shows it, in the reader's time. */
export const toLocalInput = (ms: number): string => {
  const d = new Date(ms);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
};

/** For tests: forget everything. */
export const resetClocks = () => { ahead = 0; state = { read: false, running: [], question: null, message: "" }; watchers.clear(); timesWatchers.clear(); };
