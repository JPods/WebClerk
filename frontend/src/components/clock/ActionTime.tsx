/* LastChecked: 2026-12-19 | WhereUsed: panelRegistry (billing), PanelSectionRenderer, DynamicDetail | WhoCreated: Bill+Claude */
/**
 * ActionTime — an action's time: each piece with its start and stop, a way to add one that was
 * worked without the clock, and the header that carries the total and the clock button.
 * Every change is a command the server does (clock.ts); nothing here waits for the form's Save.
 */
import { useEffect, useMemo, useState } from "react";
import ClockButton from "./ClockButton";
import { clearMessage, clock, showElapsed, toLocalInput, useClocks, watchTimes, type ActionTimes, type TimeSpan } from "./clock";
import { parseDatetimeInput } from "@/utils/fieldFormatters";
import "./clock.css";

const HOUR = 3600000;
const clean = (raw: any): ActionTimes => ({ ...(raw || {}), entries: Array.isArray(raw?.entries) ? raw.entries : [] });

/** The action's spans: the record's, then whatever a command changed them to. */
export const useActionTimes = (actionId: number, raw: any): ActionTimes => {
  const stored = JSON.stringify(clean(raw));
  const [times, setTimes] = useState<ActionTimes>(() => JSON.parse(stored));
  useEffect(() => { setTimes(JSON.parse(stored)); }, [stored]);
  useEffect(() => watchTimes(actionId, (t) => setTimes(clean(t))), [actionId]);
  return times;
};

interface HeaderProps { actionId: number; times: any; billable: any; onBillable: (next: any) => void }

/** The panel's header: pieces and total, the clock, and whether the time is billable. */
export const ActionTimeHeader: React.FC<HeaderProps> = ({ actionId, times: raw, billable, onBillable }) => {
  const times = useActionTimes(actionId, raw);
  const total = times.total_elapsed_ms ?? 0;
  return (
    <div className="wc-clock-row wc-clock-head" onClick={(e) => e.stopPropagation()}>
      {times.entries.length > 0 && <span className="wc-clock-muted">{times.entries.length} · {showElapsed(total)}</span>}
      <ClockButton actionId={actionId} />
      <label className="wc-clock-row wc-clock-muted">
        <input type="checkbox" checked={billable?.is_billable !== false}
          onChange={(e) => onBillable({ ...(billable || { rate_unit: "hour", currency: "USD" }), is_billable: e.target.checked })} />
        billable
      </label>
    </div>
  );
};

const when = (ms: number) => new Date(ms).toLocaleString(undefined, {
  weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

interface Draft { id?: string; dt_in: string; dt_out: string; percent_active: number; reason: string }

const SpanForm: React.FC<{ actionId: number; start: Draft; fixed: boolean; running: boolean; onDone: () => void }> = ({ actionId, start, fixed, running, onDone }) => {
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

const ActionTime: React.FC<{ actionId: number; times: any }> = ({ actionId, times: raw }) => {
  const times = useActionTimes(actionId, raw);
  const { message } = useClocks();
  const [editing, setEditing] = useState<string | null>(null);      // a span's id, or "new"
  const newest = useMemo(() => [...times.entries].sort((a, b) => (b.dt_in || 0) - (a.dt_in || 0)), [times]);
  // a guess beats a blank: the last whole hour
  const fresh = (): Draft => {
    const end = Math.floor(Date.now() / (HOUR / 4)) * (HOUR / 4);
    return { dt_in: toLocalInput(end - HOUR), dt_out: toLocalInput(end), percent_active: 100, reason: "" };
  };
  const draftOf = (s: TimeSpan): Draft => ({ id: s.id, dt_in: s.dt_in ? toLocalInput(s.dt_in) : "",
    dt_out: s.dt_out ? toLocalInput(s.dt_out) : "", percent_active: s.percent_active ?? 100, reason: s.reason || "" });

  return (
    <div className="wc-spans" data-wc="action-spans">
      <div className="wc-clock-row">
        {editing !== "new" && <button type="button" className="wc-clock-plain" data-wc="span-add" onClick={() => setEditing("new")}>+ Add time</button>}
        {!times.entries.length && editing !== "new" && <span className="wc-clock-muted">No time yet. Clock In starts it; Add time records work already done.</span>}
        {message && <span role="alert" className="wc-clock-alert">{message}</span>}
      </div>
      {editing === "new" && <div className="wc-span"><SpanForm actionId={actionId} start={fresh()} fixed={false} running={false} onDone={() => setEditing(null)} /></div>}
      {newest.map((s) => {
        const on = !!s.dt_in && !s.dt_out;
        return (
          <div key={s.id} className={`wc-span${on ? " is-on" : ""}`} data-wc="action-span">
            {editing === s.id ? <SpanForm actionId={actionId} start={draftOf(s)} fixed={!!s.linked} running={on} onDone={() => setEditing(null)} /> : (
              <div className="wc-clock-row">
                <span className="wc-clock-muted">{s.dt_in ? when(s.dt_in) : ""}{s.dt_out ? ` → ${when(s.dt_out)}` : ""}</span>
                <strong>{on ? "running" : showElapsed(s.elapsed_ms ?? 0)}</strong>
                {(s.percent_active ?? 100) < 100 && <span className="wc-clock-muted">{s.percent_active}% active</span>}
                <span className="wc-clock-grow">{s.reason}</span>
                {s.linked && <span className="wc-clock-muted" title="Take it back on My Week to change its times">
                  {s.linked.dismissed ? "dismissed" : "on the week sheet"}</span>}
                <button type="button" className="wc-clock-plain" onClick={() => setEditing(s.id)}>Change</button>
                {!s.linked && <button type="button" className="wc-clock-plain" title="Take this time off the action"
                  onClick={() => { if (window.confirm("Take this time off the action?")) clock("clock_remove", actionId, { span: s.id }); }}>×</button>}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
};

export default ActionTime;
