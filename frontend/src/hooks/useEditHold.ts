/**
 * useEditHold — one person edits a record at a time (Bill, 2026-11-02). Opening a record takes its
 * hold (POST /wcapi/<model>/<id>/hold/); working in it extends the hold (at most once a minute);
 * leaving it gives it back: closing it, going to another page while it has nothing unsaved (its window
 * stays open behind), or leaving the page itself (the address bar, a reload, the tab closed). If someone else holds it, `heldBy` says who and until when — the form
 * shows the notice and stays read-only — and the hook asks again every 30 seconds, so the record
 * opens when they leave it or their hold runs out. The server refuses their save anyway (423);
 * this is the notice. Service: backend/apps/core/services/edit_hold.py.
 *
 * LastChecked: 2026-11-26 | WhereUsed: DbForm | WhoCreated: Bill+Claude
 */
import { useCallback, useEffect, useRef, useState } from "react";
import apiClient from "@/api/axios";

export interface HeldBy { name: string; until: string }

// holder is null when the caller may not read the holder's contact (a rep, a portal person).
interface HoldAnswer { mine: boolean; holder: { contact_id: number; name?: string } | null; until: string; minutes: number }

const ASK_AGAIN_MS = 30_000;
const EXTEND_EVERY_MS = 60_000;
const SIGN_OUT_WAITS_MS = 3_000;

// Each open form's way to give its holds back, for sign-out.
const openForms = new Set<() => Promise<unknown>>();

/** Gives back every hold this page has. Sign-out waits for it (api/auth.ts): after the sign-out the server refuses the
 *  release (401), and the record stayed held about 14 minutes (live test 2026-12-31). A release that fails or takes
 *  too long does not keep the person signed in: that hold runs out by its time. */
export async function giveBackHolds(): Promise<void> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  await Promise.race([
    Promise.allSettled([...openForms].map((giveBack) => giveBack())),
    new Promise((resolve) => { timer = setTimeout(resolve, SIGN_OUT_WAITS_MS); }),
  ]);
  clearTimeout(timer);
}

/** `present`: the person is in the record (its window is in front, or it has edits not yet saved). While they are
 *  not, the hold is given back, and it is taken again when they return. */
export function useEditHold(modelName: string | undefined, recordId: number | string | undefined | null, present = true) {
  const [heldBy, setHeldBy] = useState<HeldBy | null>(null);
  const lastTaken = useRef(0);
  const target = modelName && recordId && present ? `/wcapi/${modelName}/${recordId}` : null;

  // The records whose hold the server gave this person, and the asking still on its way. Only a hold that was
  // taken is given back: a record someone else holds, or one this role only reads (the hold is refused, 403),
  // has nothing to release, and the release was refused in turn (browser walk 2026-12-30, defect 26).
  const mine = useRef(new Set<string>());
  const asking = useRef(new Map<string, Promise<void>>());

  const take = useCallback(async () => {
    if (!target) return;
    const ask = (async () => {
      try {
        const res = await apiClient.post(`${target}/hold/`, {});
        const hold: HoldAnswer | undefined = res.data?.data?.result;
        if (!hold) return;
        if (hold.mine) mine.current.add(target); else mine.current.delete(target);
        lastTaken.current = hold.mine ? Date.now() : 0;
        setHeldBy(hold.mine ? null : { name: hold.holder?.name || 'someone in the company', until: hold.until });
      } catch {
        // No hold service, or no right to edit: the form's own rules and the server's save decide.
        mine.current.delete(target);
        setHeldBy(null);
      }
    })();
    asking.current.set(target, ask);
    await ask;
    if (asking.current.get(target) === ask) asking.current.delete(target);
  }, [target]);

  // An asking still on its way is waited for: its hold, if given, is given back; if refused, nothing is sent.
  const giveBack = useCallback(async (record: string) => {
    await asking.current.get(record);
    if (mine.current.delete(record)) await apiClient.post(`${record}/release/`, {}).catch(() => undefined);
  }, []);

  useEffect(() => {
    const all = () => Promise.all([...new Set([...mine.current, ...asking.current.keys()])].map(giveBack));
    openForms.add(all);
    return () => { openForms.delete(all); };
  }, [giveBack]);

  // One hold per mount. StrictMode (development) mounts, unmounts and remounts every effect; sent
  // straight, that is hold, release, hold, and the server's threads may run the release last and
  // drop the hold the form believes it has. So the release waits one tick, and a remount for the
  // same record cancels it and keeps the hold already taken. Moving to another record takes the new
  // hold first; the old one is given back after.
  // One waiting release per record, so one record's timer never clears another's. Coming back to a
  // record whose release is waiting cancels it; it is taken again unless it is still the last one
  // taken (taking another record of the model moved the hold away on the server).
  const held = useRef<string | null>(null);
  const pendingRelease = useRef(new Map<string, ReturnType<typeof setTimeout>>());

  useEffect(() => {
    if (!target) return;
    const waiting = pendingRelease.current.get(target);
    if (waiting !== undefined) {
      clearTimeout(waiting);
      pendingRelease.current.delete(target);
    }
    if (waiting === undefined || held.current !== target) {
      held.current = target;
      take();
    }
    return () => {
      const timer = setTimeout(() => {
        if (pendingRelease.current.get(target) === timer) pendingRelease.current.delete(target);
        if (held.current === target) held.current = null;
        void giveBack(target);
      }, 0);
      pendingRelease.current.set(target, timer);
    };
  }, [target, take, giveBack]);

  // The page itself is left: the address bar, a reload, the tab or the browser closed. No cleanup above runs then,
  // so the release is sent as the page goes, marked to outlive it (keepalive). A browser that is killed sends
  // nothing, and the hold runs out by its time. A page put aside whole and brought back (the Back button) takes
  // its hold again.
  useEffect(() => {
    if (!target) return;
    const leave = () => {
      if (held.current !== target || !mine.current.has(target)) return;
      apiClient.post(`${target}/release/`, {}, { adapter: 'fetch', fetchOptions: { keepalive: true } }).catch(() => undefined);
    };
    const back = (e: PageTransitionEvent) => { if (e.persisted) take(); };
    window.addEventListener('pagehide', leave);
    window.addEventListener('pageshow', back);
    return () => {
      window.removeEventListener('pagehide', leave);
      window.removeEventListener('pageshow', back);
    };
  }, [target, take]);

  // Someone else has it: ask again until it opens.
  useEffect(() => {
    if (!heldBy) return;
    const timer = setInterval(take, ASK_AGAIN_MS);
    return () => clearInterval(timer);
  }, [heldBy, take]);

  /** The person is working in the record: keep the hold (once a minute at most). */
  const touch = useCallback(() => {
    if (!heldBy && lastTaken.current && Date.now() - lastTaken.current > EXTEND_EVERY_MS) take();
  }, [heldBy, take]);

  /** The record was deleted: its hold went with it, so nothing is given back when the form closes. A release was
   *  sent for it and answered 404 "Record not found" (browser walk 2026-12-30, defect 31). */
  const forget = useCallback(() => { if (target) mine.current.delete(target); }, [target]);

  return { heldBy, touch, forget };
}

/** "Bill James is editing until 3:42 PM" — the notice, in the viewer's local time. */
export function heldNotice(h: HeldBy): string {
  const until = new Date(h.until).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return `${h.name} is editing until ${until} — read-only until they leave it`;
}
