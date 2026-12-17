/* LastChecked: 2026-12-17 | WhereUsed: WeekSheetPage | WhoCreated: Bill+Claude */
/**
 * ActionTimePanel — the clock time on actions, beside the week sheet (Bill, 2026-12-17).
 *
 * Two columns. Left, "Not yet on the sheet": the person's finished clock spans on actions in
 * this week. Right, "Accounted for": the spans already put on a row. Tick spans, choose a row,
 * and their hours are added to that row on the span's day; "By order" sends every span whose
 * action names an order and a line to that line. "Dismiss" accounts for a span with no hours on
 * any row (clock noise). A span taken back takes its hours off the row and waits again.
 *
 * The server does all of it (services/time_spans.py: time_sheet~spans, ~link, ~unlink,
 * ~transfer); this panel reads, shows and sends what was chosen.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import apiClient from "@/api/axios";
import { recordPath, refusedFrom } from "@/api/wcapi";
import { rowKey, showHours, toDay, weekStart, type TimeSheet, type WorkKey } from "./weekSheet";

export interface Span {
  action_id: number;
  action: string;
  id: string;
  dt_in: number;
  day: number;
  hours: number;
  reason: string;
  order: { id: number; ida: string; company: string } | null;
  order_line: number | null;
  linked: (WorkKey & { time_sheet: number; day: number; hours: number; dismissed?: boolean }) | null;
  week?: number;
}

export interface SheetRow { work: WorkKey; label: string; sub?: string }

interface Props {
  sheet: TimeSheet | null;
  rows: SheetRow[];
  /** Changes when the sheet was saved elsewhere on the page, so the lists are read again. */
  stamp: unknown;
  onChanged: () => Promise<void> | void;
  onWeek: (monday: string) => void;
  /** Makes the week's sheet: clock time is read once the week has one. */
  onStart: () => void;
}

const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const spanKey = (s: Span) => `${s.action_id}|${s.id}`;
const HALF_DAY = 12 * 3600000;

const ActionTimePanel: React.FC<Props> = ({ sheet, rows, stamp, onChanged, onWeek, onStart }) => {
  const [pending, setPending] = useState<Span[]>([]);
  const [linked, setLinked] = useState<Span[]>([]);
  const [other, setOther] = useState<Span[]>([]);
  const [showOther, setShowOther] = useState(false);
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [target, setTarget] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  const read = useCallback(async () => {
    if (!sheet) { setPending([]); setLinked([]); setOther([]); return; }
    try {
      const res = (await apiClient.post(`${recordPath("time_sheet", sheet.id)}spans/`, {})).data;
      const found = res?.data?.result;
      setPending(found?.pending || []); setLinked(found?.linked || []); setOther(found?.other_weeks || []);
      setChosen(new Set());
    } catch (err) {
      setMessage(refusedFrom(err)?.message || "Could not read the clock time.");
    }
  }, [sheet?.id]);   // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { read(); }, [read, stamp]);

  // The rows time can go on: the sheet's, then the order line each chosen span's action names.
  const targets = useMemo(() => {
    const out = rows.map((r) => ({ key: rowKey(r.work), work: r.work, label: r.sub ? `${r.label} · ${r.sub}` : r.label }));
    for (const s of pending) {
      const key = s.order_line ? `line:${s.order_line}` : "";
      if (key && s.order && !out.some((t) => t.key === key)) {
        out.push({ key, work: { order_line: s.order_line }, label: `${s.order.ida} ${s.order.company} · the action's order`.replace(/\s+/g, " ") });
      }
    }
    return out;
  }, [rows, pending]);

  // A guess beats a blank: when every chosen span names the same order line, that row is offered.
  const guess = useMemo(() => {
    const lines = new Set(pending.filter((s) => chosen.has(spanKey(s))).map((s) => s.order_line || 0));
    const only = lines.size === 1 ? [...lines][0] : 0;
    return only ? `line:${only}` : "";
  }, [pending, chosen]);
  const going = target || guess;

  const run = async (verb: string, body: Record<string, unknown>, otherwise: string) => {
    if (!sheet) return;
    setBusy(true); setMessage("");
    try {
      await apiClient.post(`${recordPath("time_sheet", sheet.id)}${verb}/`, body);
      setTarget("");
      await onChanged();
      await read();
    } catch (err) {
      setMessage(refusedFrom(err)?.message || otherwise);
    } finally {
      setBusy(false);
    }
  };

  const named = (spans: Span[]) => spans.map((s) => ({ action_id: s.action_id, id: s.id }));
  const put = () => {
    const to = targets.find((t) => t.key === going);
    if (!to) return;
    run("link", { spans: named(pending.filter((s) => chosen.has(spanKey(s)))), line: to.work }, "The time was not put on the row.");
  };
  const tick = (s: Span) => setChosen((prev) => {
    const next = new Set(prev);
    if (next.has(spanKey(s))) next.delete(spanKey(s)); else next.add(spanKey(s));
    return next;
  });
  const rowLabel = (work: WorkKey) => targets.find((t) => t.key === rowKey(work))?.label
    || (work.order_line ? `Order line ${work.order_line}` : work.item_id ? `Item ${work.item_id}` : `Project ${work.project_id}`);

  const button: React.CSSProperties = { border: "1px solid var(--db-border)", background: "var(--db-surface)",
    color: "var(--db-text)", borderRadius: 4, padding: "2px 8px", cursor: "pointer" };
  const column: React.CSSProperties = { flex: 1, minWidth: 320, border: "1px solid var(--db-border)", borderRadius: 6, padding: 8 };
  const muted: React.CSSProperties = { color: "var(--db-text-muted)" };
  const line: React.CSSProperties = { display: "flex", gap: 8, alignItems: "baseline", padding: "3px 0",
    borderBottom: "1px solid var(--db-border-light)" };

  const what = (s: Span) => (
    <span style={{ flex: 1, minWidth: 0 }}>
      <Link to={`/action/${s.action_id}`} style={{ color: "var(--db-accent)" }}>{s.action}</Link>
      {s.reason && <span style={muted}> · {s.reason}</span>}
    </span>
  );

  if (!sheet) {
    return (
      <div className="mt-4" style={{ color: "var(--db-text-muted)" }} data-wc="action-time">
        Clock time on actions is listed once the week has a sheet.{" "}
        <button style={button} data-wc="action-time-start" onClick={onStart}>Start this week</button>
      </div>
    );
  }
  const transferable = pending.filter((s) => s.order_line).length;

  return (
    <div className="mt-4" style={{ maxWidth: 1100 }} data-wc="action-time">
      <div className="flex items-center gap-2 flex-wrap mb-2">
        <strong>Clock time on actions</strong>
        <span style={muted}>{pending.length} not yet on the sheet · {linked.length} accounted for</span>
        {message && <span role="alert" style={{ color: "var(--db-accent-red, #ef4444)" }}>{message}</span>}
      </div>
      <div className="flex gap-3 flex-wrap items-start">
        <div style={column} data-wc="action-time-pending">
          <div className="flex items-center gap-2 flex-wrap mb-1">
            <span style={{ fontWeight: 600 }}>Not yet on the sheet</span>
            <button style={button} disabled={busy || !transferable} data-wc="action-time-transfer"
              title="Every span whose action names an order and a line goes to that line"
              onClick={() => run("transfer", {}, "The time was not transferred.")}>By order ({transferable})</button>
          </div>
          {!pending.length && <div style={muted}>No clock time waits in this week.</div>}
          {pending.map((s) => (
            <label key={spanKey(s)} style={{ ...line, cursor: "pointer" }} data-wc="action-time-span">
              <input type="checkbox" checked={chosen.has(spanKey(s))} onChange={() => tick(s)} />
              <span style={{ width: 34 }}>{DAY_NAMES[s.day] || ""}</span>
              <span style={{ width: 40, textAlign: "right", fontWeight: 600 }}>{showHours(s.hours) || "0"}</span>
              {what(s)}
              <span style={muted} title={s.order ? "The order this action bills to" : "This action names no order"}>
                {s.order ? `→ ${s.order.ida}${s.order_line ? "" : " (choose a line)"}` : "no order"}
              </span>
            </label>
          ))}
          {pending.length > 0 && (
            <div className="flex items-center gap-2 flex-wrap mt-2">
              <span style={muted}>Put {chosen.size || "the ticked"} on</span>
              <select aria-label="Row for the clock time" data-wc="action-time-row" value={going}
                style={{ ...button, maxWidth: 300, borderStyle: !target && guess ? "dashed" : "solid" }}
                title={!target && guess ? "A guess: the order the action names" : undefined}
                onChange={(e) => setTarget(e.target.value)}>
                <option value="">a row…</option>
                {targets.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}
              </select>
              <button style={button} disabled={busy || !chosen.size || !going} data-wc="action-time-put" onClick={put}>Add to the row</button>
              <button style={button} disabled={busy || !chosen.size} data-wc="action-time-dismiss"
                title="Account for the ticked time with no hours on any row"
                onClick={() => run("dismiss", { spans: named(pending.filter((s) => chosen.has(spanKey(s)))) }, "The time was not dismissed.")}>Dismiss</button>
            </div>
          )}
          {other.length > 0 && (
            <div className="mt-2">
              <button style={button} data-wc="action-time-other" onClick={() => setShowOther((v) => !v)}>
                {showOther ? "Hide" : "Show"} all unassigned time ({other.length} in other weeks)
              </button>
              {showOther && other.map((s) => {
                const monday = weekStart(toDay(new Date(Number(s.week) + HALF_DAY)));
                return (
                  <div key={spanKey(s)} style={line} data-wc="action-time-other-span">
                    <button style={{ ...button, padding: "0 6px" }} title="Open that week to put this time on a row"
                      onClick={() => onWeek(monday)}>{monday}</button>
                    <span style={{ width: 40, textAlign: "right", fontWeight: 600 }}>{showHours(s.hours) || "0"}</span>
                    {what(s)}
                  </div>
                );
              })}
            </div>
          )}
        </div>
        <div style={column} data-wc="action-time-linked">
          <div style={{ fontWeight: 600 }} className="mb-1">Accounted for</div>
          {!linked.length && <div style={muted}>Nothing from the clock is on this sheet yet.</div>}
          {linked.map((s) => (
            <div key={spanKey(s)} style={line} data-wc="action-time-span">
              <span style={{ width: 34 }}>{DAY_NAMES[s.day] || ""}</span>
              <span style={{ width: 40, textAlign: "right", fontWeight: 600,
                textDecoration: s.linked?.dismissed ? "line-through" : undefined }}>
                {showHours(s.linked?.dismissed ? s.hours : s.linked?.hours ?? s.hours) || "0"}</span>
              {what(s)}
              <span style={muted}>{s.linked?.dismissed ? "dismissed" : s.linked ? rowLabel(s.linked) : ""}</span>
              <button style={{ ...button, padding: "0 6px" }} disabled={busy} title="Take this time back off the row"
                onClick={() => run("unlink", { spans: named([s]) }, "The time was not taken back.")}>↩</button>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};

export default ActionTimePanel;
