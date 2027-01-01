/**
 * clock.ts — the clock on actions, as the browser sees it (Bill, 2026-12-19, Q396; revision 6).
 *
 * The server keeps the time as time entries (source clock; backend apps/core/services/action_clock.py),
 * one per piece, with its destination from the action's bill-to. This sends the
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
import { getRecords, recordPath, refusedFrom } from "@/api/wcapi";

/** One piece of clock time: a time entry with source clock. */
export interface ClockPiece {
  id: number;
  contact_id: number;
  person?: string;
  dt_begin: number;
  /** Empty while the clock runs. */
  dt_end: number | null;
  percent_active: number | null;
  /** The server's figure: (end - begin) x percent active. */
  hours: number;
  notes: string;
  /** Counted nowhere. */
  is_dismissed: boolean;
  is_approved: boolean;
  /** On an invoice: locked. */
  is_billed: boolean;
  status?: string;
}
export interface RunningClock {
  action_id: number; ida?: string; action: string; id: number; dt_begin: number; notes: string; order: string; company: string;
}
export type ClockQuestion =
  | { kind: "running"; actionId: number; running: RunningClock[]; billable?: unknown }
  | { kind: "too_long"; actionId: number; id: number; dtIn: number; message: string };
export interface ClockState { read: boolean; running: RunningClock[]; question: ClockQuestion | null; message: string }

/** What the server's moment is ahead of this browser's, so an elapsed time reads true. */
let ahead = 0;
const NOTHING: ClockState = { read: false, running: [], question: null, message: "" };
let state: ClockState = NOTHING;
const watchers = new Set<() => void>();
const piecesWatchers = new Map<number, Set<(pieces: ClockPiece[] | null) => void>>();

const set = (next: Partial<ClockState>) => { state = { ...state, ...next }; watchers.forEach((w) => w()); };
const subscribe = (w: () => void) => { watchers.add(w); return () => { watchers.delete(w); }; };
export const clockState = () => state;
export const useClocks = (): ClockState => useSyncExternalStore(subscribe, clockState, clockState);
export const serverNow = () => Date.now() + ahead;

/** Hear an action's pieces when a command anywhere on the screen changes them; null: read them again. */
export const watchPieces = (actionId: number, heard: (pieces: ClockPiece[] | null) => void) => {
  const all = piecesWatchers.get(actionId) || new Set();
  all.add(heard); piecesWatchers.set(actionId, all);
  return () => { all.delete(heard); };
};
const tell = (actionId: number, pieces: ClockPiece[] | null) => piecesWatchers.get(actionId)?.forEach((w) => w(pieces));
/** A piece was changed outside a clock command (dismissed): every view of the action reads again. */
export const piecesChanged = (actionId: number) => tell(actionId, null);

/** An action's clock pieces, every person's, newest first. */
export async function readPieces(actionId: number): Promise<ClockPiece[]> {
  const res: any = await getRecords("time_entry", { action_id: actionId, source: "clock", ordering: "-dt_begin", limit: 500 },
    { cache: false } as any);
  return (Array.isArray(res?.results) ? res.results : []).map((e: any): ClockPiece => ({
    id: Number(e.id), contact_id: Number(e.contact_id ?? e.contact), dt_begin: Number(e.dt_begin),
    dt_end: e.dt_end == null ? null : Number(e.dt_end), percent_active: e.percent_active ?? null, hours: Number(e.hours || 0),
    notes: e.notes || "", is_dismissed: !!e.is_dismissed, is_approved: !!Number(e.dt_approved || 0),
    is_billed: !!(e.invoice_line_id ?? e.invoice_line), status: e.status,
  }));
}

/** The person has left: their clocks, and a question waiting for their answer, are not the next person's. */
export const forgetClocks = () => set(NOTHING);
export const clearMessage = () => set({ message: "" });
export const cancelQuestion = () => set({ question: null });

export async function readClocks(contactId: number): Promise<void> {
  try {
    const result = (await apiClient.post(`${recordPath("contact", contactId)}clocks/`, {})).data?.data?.result;
    if (result?.now) ahead = result.now - Date.now();
    set({ read: true, running: result?.running || [] });
  } catch (err) {
    // clock_not_yours: the signed-in person was not settled yet (a stale stored user at first load);
    // the read runs again when the person is known, so nothing is said (watched pass fix, Bill 2026-12-23).
    const refused = refusedFrom(err, "Could not read your running clocks.");
    set(refused.code === "clock_not_yours" ? { read: true } : { read: true, message: refused.message });
  }
}

export type ClockVerb = "clock_in" | "clock_out" | "clock_change" | "clock_remove";

/** Send a clock command. False when it was not done; the reason is in `message` or `question`. */
export async function clock(verb: ClockVerb, actionId: number, body: Record<string, unknown> = {}): Promise<boolean> {
  try {
    const result = (await apiClient.post(`${recordPath("action", actionId)}${verb}/`, body)).data?.data?.result;
    set({ running: result?.running || [], question: null, message: "" });
    if (Array.isArray(result?.entries)) tell(actionId, result.entries);
    for (const other of result?.stopped || []) tell(other.action_id, null);
    return true;
  } catch (err: any) {
    // the server's sentence alone: its details (ids, moments) are for this code
    const refusal = refusedFrom(err, "The time was not saved.");
    const said = err?.response?.data?.message || refusal.message;
    const details = (refusal.details || {}) as any;
    if (refusal.code === "clock_running") {
      set({ running: details.running || state.running, message: "",
        question: { kind: "running", actionId, running: details.running || [], billable: body.billable } });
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
export const resetClocks = () => { ahead = 0; state = { read: false, running: [], question: null, message: "" }; watchers.clear(); piecesWatchers.clear(); };
