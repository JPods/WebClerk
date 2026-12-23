/* LastChecked: 2026-12-22 | WhereUsed: panelRegistry (billing), PanelSectionRenderer, DynamicDetail | WhoCreated: Bill+Claude */
/**
 * ActionTime — an action's clock time: each piece (a time entry, source clock) with its start and
 * stop, a way to add one that was worked without the clock, and the header that carries the total
 * and the clock button (revision 6). Every change is a command the server does (clock.ts); nothing
 * here waits for the form's Save. A piece on an invoice is locked; an approved piece that is
 * changed waits for approval again. The pieces also show on the person's My Week, beside the
 * hours they typed.
 */
import { useEffect, useMemo, useState } from "react";
import ClockButton from "./ClockButton";
import { clearMessage, clock, piecesChanged, readPieces, showElapsed, toLocalInput, useClocks, watchPieces, type ClockPiece } from "./clock";
import { saveRecord } from "@/api/wcapi";
import { parseDatetimeInput } from "@/utils/fieldFormatters";
import "./clock.css";

const HOUR = 3600000;

/** The action's pieces: read once, then whatever a command changed them to. */
export const useActionPieces = (actionId: number): ClockPiece[] => {
  const [pieces, setPieces] = useState<ClockPiece[]>([]);
  useEffect(() => {
    let alive = true;
    const read = () => { if (actionId) readPieces(actionId).then((p) => { if (alive) setPieces(p); }).catch(() => undefined); };
    read();
    const stop = watchPieces(actionId, (p) => { if (p) setPieces(p); else read(); });
    return () => { alive = false; stop(); };
  }, [actionId]);
  return pieces;
};

const elapsedOf = (p: ClockPiece) => (p.dt_end ? p.dt_end - p.dt_begin : 0);

interface HeaderProps { actionId: number; billable: any; onBillable: (next: any) => void }

/** The panel's header: pieces and total, the clock, and whether the time is billable. */
export const ActionTimeHeader: React.FC<HeaderProps> = ({ actionId, billable, onBillable }) => {
  const pieces = useActionPieces(actionId);
  const total = pieces.filter((p) => !p.is_dismissed).reduce((sum, p) => sum + elapsedOf(p), 0);
  return (
    <div className="wc-clock-row wc-clock-head" onClick={(e) => e.stopPropagation()}>
      {pieces.length > 0 && <span className="wc-clock-muted">{pieces.length} · {showElapsed(total)}</span>}
      <ClockButton actionId={actionId} billable={billable} />
      <label className="wc-clock-row wc-clock-muted" title="Where the clock's hours go: the order or customer this action bills">
        <input type="checkbox" checked={billable?.is_billable !== false}
          onChange={(e) => onBillable({ ...(billable || { rate_unit: "hour", currency: "USD" }), is_billable: e.target.checked })} />
        billable
      </label>
    </div>
  );
};

const when = (ms: number) => new Date(ms).toLocaleString(undefined, {
  weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

interface Draft { id?: number; dt_in: string; dt_out: string; percent_active: number; reason: string }

const SpanForm: React.FC<{ actionId: number; start: Draft; fixed: boolean; running: boolean; billable?: unknown; onDone: () => void }> = ({ actionId, start, fixed, running, billable, onDone }) => {
  const [draft, setDraft] = useState(start);
  const [busy, setBusy] = useState(false);
  const change = (part: Partial<Draft>) => setDraft((d) => ({ ...d, ...part }));
  const save = async () => {
    const body: Record<string, unknown> = { reason: draft.reason };
    if (draft.id) body.span = draft.id;
    // only what was changed is sent: a field shows minutes, and the clock keeps seconds
    if (!draft.id || draft.dt_in !== start.dt_in) body.dt_in = parseDatetimeInput(draft.dt_in);
    if (draft.dt_out && (!draft.id || draft.dt_out !== start.dt_out)) body.dt_out = parseDatetimeInput(draft.dt_out);
    if (!draft.id || draft.percent_active !== start.percent_active) body.percent_active = draft.percent_active;
    if (!draft.id && billable) body.billable = billable;   // a new piece goes where the screen bills (Q516)
    setBusy(true);
    const done = await clock("clock_change", actionId, body);
    setBusy(false);
    if (done) onDone();
  };
  return (
    <div className="wc-clock-row" data-wc="span-form">
      {!fixed && <>
        <label>start <input className="wc-clock-field" type="datetime-local" data-field-path="dt_in" value={draft.dt_in} onChange={(e) => change({ dt_in: e.target.value })} /></label>
        <label>stop <input className="wc-clock-field" type="datetime-local" data-field-path="dt_out" value={draft.dt_out} onChange={(e) => change({ dt_out: e.target.value })} /></label>
        <label title="The share of this time spent working">active{" "}
          <input className="wc-clock-field" type="number" min={0} max={100} step={5} data-field-path="percent_active" value={draft.percent_active}
            onChange={(e) => change({ percent_active: Number(e.target.value) })} />%</label>
      </>}
      <input className="wc-clock-field wc-clock-grow" placeholder="What was this time for?" aria-label="Reason" data-field-path="reason" value={draft.reason}
        onChange={(e) => change({ reason: e.target.value })} onKeyDown={(e) => { if (e.key === "Enter") save(); }} />
      <button type="button" className="wc-clock-plain" data-wc="span-save" disabled={busy || !draft.dt_in || (!draft.dt_out && !running)} onClick={save}>Save time</button>
      <button type="button" className="wc-clock-plain" onClick={() => { clearMessage(); onDone(); }}>Cancel</button>
    </div>
  );
};

const ActionTime: React.FC<{ actionId: number; billable?: unknown }> = ({ actionId, billable }) => {
  const pieces = useActionPieces(actionId);
  const { message } = useClocks();
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const newest = useMemo(() => [...pieces].sort((a, b) => b.dt_begin - a.dt_begin), [pieces]);
  // a guess beats a blank: the last whole hour
  const fresh = (): Draft => {
    const end = Math.floor(Date.now() / (HOUR / 4)) * (HOUR / 4);
    return { dt_in: toLocalInput(end - HOUR), dt_out: toLocalInput(end), percent_active: 100, reason: "" };
  };
  const draftOf = (p: ClockPiece): Draft => ({ id: p.id, dt_in: toLocalInput(p.dt_begin),
    dt_out: p.dt_end ? toLocalInput(p.dt_end) : "", percent_active: p.percent_active ?? 100, reason: p.notes || "" });
  const dismiss = async (p: ClockPiece) => {
    await saveRecord("time_entry", { id: p.id, is_dismissed: !p.is_dismissed });
    piecesChanged(actionId);
  };

  return (
    <div className="wc-spans" data-wc="action-spans">
      <div className="wc-clock-row">
        {editing !== "new" && <button type="button" className="wc-clock-plain" data-wc="span-add" onClick={() => setEditing("new")}>+ Add time</button>}
        {!pieces.length && editing !== "new" && <span className="wc-clock-muted">No time yet. Clock In starts it; Add time records work already done.</span>}
        {message && <span role="alert" className="wc-clock-alert">{message}</span>}
      </div>
      {editing === "new" && <div className="wc-span"><SpanForm actionId={actionId} start={fresh()} fixed={false} running={false} billable={billable} onDone={() => setEditing(null)} /></div>}
      {newest.map((p) => {
        const on = !p.dt_end;
        return (
          <div key={p.id} className={`wc-span${on ? " is-on" : ""}`} data-wc="action-span">
            {editing === p.id ? <SpanForm actionId={actionId} start={draftOf(p)} fixed={p.is_billed} running={on} onDone={() => setEditing(null)} /> : (
              <div className="wc-clock-row">
                <span className="wc-clock-muted">{when(p.dt_begin)}{p.dt_end ? ` → ${when(p.dt_end)}` : ""}</span>
                <strong style={p.is_dismissed ? { textDecoration: "line-through" } : undefined}>{on ? "running" : showElapsed(elapsedOf(p))}</strong>
                {(p.percent_active ?? 100) < 100 && <span className="wc-clock-muted">{p.percent_active}% active</span>}
                <span className="wc-clock-grow">{p.notes}</span>
                <span className="wc-clock-muted" data-wc="span-state">
                  {p.is_billed ? "billed" : p.is_dismissed ? "dismissed" : on ? "" : p.is_approved ? "approved" : "waiting approval"}</span>
                {!p.is_billed && <button type="button" className="wc-clock-plain" onClick={() => setEditing(p.id)}>Change</button>}
                {!p.is_billed && !on && <button type="button" className="wc-clock-plain" data-wc="span-dismiss"
                  title={p.is_dismissed ? "Count this time again" : "Count this time nowhere: no week total, no invoice"}
                  onClick={() => dismiss(p).catch(() => undefined)}>{p.is_dismissed ? "Count it" : "Dismiss"}</button>}
                {!p.is_billed && <button type="button" className="wc-clock-plain" title="Take this time off the action"
                  onClick={() => { if (window.confirm("Take this time off the action?")) clock("clock_remove", actionId, { span: p.id }); }}>×</button>}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
};

export default ActionTime;
