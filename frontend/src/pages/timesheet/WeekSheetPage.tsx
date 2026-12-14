/* LastChecked: 2026-12-14 | WhereUsed: /timesheet route | WhoCreated: Bill+Claude */
/**
 * WeekSheetPage — My Week: one person's hours for one week (Bill, 2026-12-14).
 *
 * Rows are pieces of work (an order's task line, or a project with no order), columns are the
 * seven days, and each cell is one time_entry. Type hours in a cell and leave it: that is the
 * save. Days to come hold planned hours (the forecast); today and the days behind hold hours
 * worked, and a plan with nothing entered against it shows dashed, as a guess to confirm.
 *
 * The server prices and guards every entry (services/time_entry.py); this page only reads,
 * shows and sends what was typed. The arithmetic is weekSheet.ts.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { deleteRecord, getRecord, getRecords, newRecord, refusedFrom, saveRecord } from "@/api/wcapi";
import { useAppSelector } from "@/store/hooks";
import { getUI, setUI } from "@/utils/contactUI";
import { withDevIdentifier } from "@/components/common/DevIdentifier";
import {
  addDays, cellFor, changeFor, fromDay, rowKey, rowsFor, showHours, toDay, totals, weekDays, weekStart, workOf,
  type Cell, type TimeEntry, type WorkKey,
} from "./weekSheet";

type Named = { id: number; label: string; sub?: string };
type Line = Named & { order_id: number; hours: number };

const PINNED_KEY = "timesheet.pinned";
const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const results = (res: any): any[] => (Array.isArray(res?.results) ? res.results : []);
const personName = (c: any): string => c?.attention || c?.name || c?.email || `Contact ${c?.id}`;
const lineLabel = (l: any): string => l?.item?.description || l?.item?.ida_item || `Line ${l?.line_number ?? l?.id}`;

const cellStyle = (cell: Cell, isToday: boolean): React.CSSProperties => ({
  width: "100%", textAlign: "right", padding: "4px 6px", borderRadius: 4, outline: "none",
  background: cell.locked ? "var(--db-surface-alt)" : "var(--db-surface)",
  color: cell.isGuess ? "var(--db-text-muted)" : "var(--db-text)",
  // dashed = a guess or a forecast, solid = hours worked (readme: a guess beats a blank)
  border: `1px ${cell.isGuess || cell.purpose === "planned" ? "dashed" : "solid"} ${isToday ? "var(--db-accent)" : "var(--db-border)"}`,
  fontStyle: cell.purpose === "planned" ? "italic" : "normal",
});

const WeekSheetPage: React.FC = () => {
  const me = useAppSelector((s) => s.auth.user) as any;
  const [theme] = useState<string>(() => getUI("theme.active", "dark"));
  const today = toDay(new Date());
  const [monday, setMonday] = useState(() => weekStart(today));
  const [personId, setPersonId] = useState<number | null>(me?.id ?? null);
  const [people, setPeople] = useState<Named[]>([]);
  const [entries, setEntries] = useState<TimeEntry[]>([]);
  const [pinned, setPinned] = useState<Record<string, WorkKey[]>>(() => getUI(PINNED_KEY, {}));
  const [lines, setLines] = useState<Record<number, Line>>({});
  const [projects, setProjects] = useState<Named[]>([]);
  const [orders, setOrders] = useState<Named[]>([]);
  const [pickOrder, setPickOrder] = useState<number | "">("");
  const [orderLines, setOrderLines] = useState<Line[]>([]);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [message, setMessage] = useState("");

  const days = useMemo(() => weekDays(monday), [monday]);

  useEffect(() => { if (personId == null && me?.id) setPersonId(me.id); }, [me?.id, personId]);

  // People whose week can be shown, the projects, and the open orders rows are picked from.
  useEffect(() => {
    getRecords("contact", { is_staff: true, is_active: true, limit: 200 })
      .then((res) => setPeople(results(res).map((c) => ({ id: Number(c.id), label: personName(c) }))))
      .catch(() => setPeople([]));
    getRecords("project", { is_active: true, limit: 500 })
      .then((res) => setProjects(results(res).map((p) => ({ id: Number(p.id), label: p.name || `Project ${p.id}`, sub: p.ida }))))
      .catch(() => setProjects([]));
    getRecords("order", { status: "open", limit: 200 })
      .then((res) => setOrders(results(res).map((o) => ({ id: Number(o.id), label: `${o.ida} ${o.company?.name || ""}`.trim() }))))
      .catch(() => setOrders([]));
  }, []);

  const load = useCallback(async () => {
    if (!personId) return;
    try {
      const res = await getRecords("time_entry", {
        contact_id: personId, work_date__gte: days[0], work_date__lte: days[6], limit: 500,
      }, { cache: false } as any);
      setEntries(results(res).map((e) => ({ ...e, id: Number(e.id), order_line: e.order_line ? Number(e.order_line) : null,
        project_id: e.project_id ? Number(e.project_id) : null })));
      setMessage("");
    } catch (err) {
      setMessage(refusedFrom(err)?.message || (err as Error)?.message || "Could not read the week.");
    }
  }, [personId, days]);

  useEffect(() => { load(); }, [load]);

  const rows = useMemo(() => rowsFor(entries, pinned[String(personId)] || []), [entries, pinned, personId]);

  // Name each order line a row shows: its order and its task.
  useEffect(() => {
    const missing = rows.map((r) => r.order_line).filter((id): id is number => !!id && !lines[id]);
    if (!missing.length) return;
    let alive = true;
    Promise.all(missing.map(async (id) => {
      const line = (await getRecord("order_line", id) as any)?.record;
      const orderId = Number(line?.order_id ?? line?.order);
      const order = orders.find((o) => o.id === orderId);
      return { id, order_id: orderId, label: lineLabel(line), sub: order?.label || `Order ${orderId}`,
        hours: Number(line?.quantity?.active || 0) } as Line;
    })).then((found) => { if (alive) setLines((prev) => ({ ...prev, ...Object.fromEntries(found.map((l) => [l.id, l])) })); })
      .catch(() => { /* a row without its name still shows its id */ });
    return () => { alive = false; };
  }, [rows, lines, orders]);

  // The lines of the order chosen in the picker.
  useEffect(() => {
    if (!pickOrder) { setOrderLines([]); return; }
    const order = orders.find((o) => o.id === pickOrder);
    getRecords("order_line", { order_id: pickOrder, limit: 200 })
      .then((res) => setOrderLines(results(res).map((l) => ({ id: Number(l.id), order_id: Number(pickOrder),
        label: lineLabel(l), sub: order?.label, hours: Number(l?.quantity?.active || 0) }))))
      .catch(() => setOrderLines([]));
  }, [pickOrder, orders]);

  const pin = (work: WorkKey) => {
    const key = String(personId);
    const mine = pinned[key] || [];
    if (mine.some((w) => rowKey(w) === rowKey(work))) return;
    const next = { ...pinned, [key]: [...mine, work] };
    setPinned(next);
    setUI(PINNED_KEY, next);
  };
  const unpin = (work: WorkKey) => {
    const key = String(personId);
    const next = { ...pinned, [key]: (pinned[key] || []).filter((w) => rowKey(w) !== rowKey(work)) };
    setPinned(next);
    setUI(PINNED_KEY, next);
  };

  const commit = async (row: WorkKey, day: string, cell: Cell, typed: string) => {
    const change = changeFor(cell, row, day, typed);
    setDraft((d) => { const { [`${rowKey(row)}|${day}`]: _gone, ...rest } = d; return rest; });
    if (change.kind === "none") return;
    try {
      if (change.kind === "create") await newRecord("time_entry", { ...change.values, contact: personId });
      else if (change.kind === "update") await saveRecord("time_entry", { id: change.id, hours: change.hours });
      else await deleteRecord("time_entry", change.id);
      pin(row);                       // a row once used stays on the sheet for the weeks after
      await load();
    } catch (err) {
      setMessage(refusedFrom(err)?.message || (err as Error)?.message || "Those hours were not saved.");
    }
  };

  const sums = useMemo(() => totals(entries, rows, days, today), [entries, rows, days, today]);
  const rowName = (row: WorkKey): Named => {
    if (row.order_line) {
      const line = lines[row.order_line];
      if (!line) return { id: row.order_line, label: `Order line ${row.order_line}` };
      // the order's name is read when it is shown: the list of orders may arrive after the line
      return { ...line, sub: orders.find((o) => o.id === line.order_id)?.label || line.sub };
    }
    const project = projects.find((p) => p.id === row.project_id);
    return { id: row.project_id || 0, label: project?.label || `Project ${row.project_id}`, sub: project?.sub || "no order" };
  };

  const button: React.CSSProperties = { border: "1px solid var(--db-border)", background: "var(--db-surface)",
    color: "var(--db-text)", borderRadius: 4, padding: "2px 8px", cursor: "pointer" };
  const select: React.CSSProperties = { ...button, maxWidth: 260 };
  const th: React.CSSProperties = { padding: "6px 8px", textAlign: "right", fontWeight: 600, color: "var(--db-text-muted)",
    borderBottom: "1px solid var(--db-border)", whiteSpace: "nowrap" };
  const td: React.CSSProperties = { padding: "3px 4px", borderBottom: "1px solid var(--db-border-light)" };

  return (
    <div className="db-root flex flex-col h-[calc(100vh-2rem)]" data-theme={theme}
      style={{ background: "var(--db-bg)", color: "var(--db-text)", fontSize: 13 }} data-wc="WeekSheet">
      <div className="flex items-center gap-2 px-3 py-2 flex-shrink-0 flex-wrap" style={{ borderBottom: "1px solid var(--db-border)" }}>
        <strong>My Week</strong>
        <select aria-label="Person" style={select} value={personId ?? ""} onChange={(e) => setPersonId(Number(e.target.value))}>
          {!people.some((p) => p.id === personId) && personId != null && <option value={personId}>{personName(me)}</option>}
          {people.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
        </select>
        <button style={button} onClick={() => setMonday(addDays(monday, -7))} title="The week before">‹</button>
        <span style={{ minWidth: 190, textAlign: "center" }}>
          {fromDay(days[0]).toLocaleDateString(undefined, { month: "short", day: "numeric" })} – {fromDay(days[6]).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}
        </span>
        <button style={button} onClick={() => setMonday(addDays(monday, 7))} title="The week after">›</button>
        <button style={button} onClick={() => setMonday(weekStart(today))}>This week</button>
        <span style={{ marginLeft: "auto", color: "var(--db-text-muted)" }}>
          solid = worked · <span style={{ fontStyle: "italic" }}>dashed = planned or a guess</span>
        </span>
      </div>

      {message && (
        <div role="alert" className="px-3 py-1" style={{ color: "var(--db-accent-red, #ef4444)" }}>{message}</div>
      )}

      <div className="flex-1 min-h-0 overflow-auto px-3 py-2">
        <table style={{ borderCollapse: "collapse", width: "100%", maxWidth: 1100 }}>
          <thead>
            <tr>
              <th style={{ ...th, textAlign: "left" }}>Work</th>
              {days.map((d, i) => (
                <th key={d} style={{ ...th, color: d === today ? "var(--db-accent)" : th.color, width: 78 }}>
                  {DAY_NAMES[i]} {fromDay(d).getDate()}
                </th>
              ))}
              <th style={{ ...th, width: 70 }}>Total</th>
              <th style={{ ...th, width: 28 }} />
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr><td colSpan={10} style={{ ...td, padding: 16, color: "var(--db-text-muted)" }}>
                No hours this week. Add a row below: an order's task, or a project such as PTO.
              </td></tr>
            )}
            {rows.map((row, ri) => {
              const name = rowName(row);
              const used = entries.some((e) => rowKey(workOf(e)) === rowKey(row));
              return (
                <tr key={rowKey(row)}>
                  <td style={td}>
                    <div>{name.label}</div>
                    <div style={{ color: "var(--db-text-muted)", fontSize: "0.85em" }}>{name.sub}</div>
                  </td>
                  {days.map((d) => {
                    const cell = cellFor(entries, row, d, today);
                    const key = `${rowKey(row)}|${d}`;
                    return (
                      <td key={d} style={td}>
                        <input
                          aria-label={`${name.label} ${d}`}
                          inputMode="decimal"
                          disabled={cell.locked}
                          title={cell.locked ? "Billed: these hours are on an invoice" : cell.isGuess ? "Planned. Press Enter to confirm, or type the hours worked" : undefined}
                          style={cellStyle(cell, d === today)}
                          value={draft[key] ?? showHours(cell.hours)}
                          onChange={(e) => setDraft((prev) => ({ ...prev, [key]: e.target.value }))}
                          onKeyDown={(e) => {
                            if (e.key !== "Enter") return;
                            // Enter on a guess confirms it as hours worked; otherwise it saves what was typed.
                            if (cell.isGuess && draft[key] === undefined) commit(row, d, cell, showHours(cell.hours));
                            else (e.target as HTMLInputElement).blur();
                          }}
                          onBlur={() => { if (draft[key] !== undefined) commit(row, d, cell, draft[key]); }}
                        />
                      </td>
                    );
                  })}
                  <td style={{ ...td, textAlign: "right", fontWeight: 600 }}>{showHours(sums.byRow[ri]) || "0"}</td>
                  <td style={td}>
                    {!used && <button style={{ ...button, padding: "0 6px" }} title="Take this row off the sheet" onClick={() => unpin(row)}>×</button>}
                  </td>
                </tr>
              );
            })}
          </tbody>
          <tfoot>
            <tr>
              <td style={{ ...td, fontWeight: 600 }}>Day total</td>
              {sums.byDay.map((h, i) => <td key={days[i]} style={{ ...td, textAlign: "right", fontWeight: 600, paddingRight: 10 }}>{showHours(h) || "0"}</td>)}
              <td style={{ ...td, textAlign: "right", fontWeight: 700 }}>{showHours(sums.week) || "0"}</td>
              <td style={td} />
            </tr>
          </tfoot>
        </table>

        <div className="flex items-center gap-2 mt-3 flex-wrap">
          <span style={{ color: "var(--db-text-muted)" }}>Add a row:</span>
          <select aria-label="Order" style={select} value={pickOrder} onChange={(e) => setPickOrder(e.target.value ? Number(e.target.value) : "")}>
            <option value="">an open order…</option>
            {orders.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
          </select>
          {pickOrder !== "" && (
            <select aria-label="Order task" style={select} value="" onChange={(e) => {
              const line = orderLines.find((l) => l.id === Number(e.target.value));
              if (!line) return;
              setLines((prev) => ({ ...prev, [line.id]: line }));
              pin({ order_line: line.id });
              setPickOrder("");
            }}>
              <option value="">its task…</option>
              {orderLines.map((l) => <option key={l.id} value={l.id}>{l.label} ({showHours(l.hours) || "0"} h)</option>)}
            </select>
          )}
          <span style={{ color: "var(--db-text-muted)" }}>or</span>
          <select aria-label="Project" style={select} value="" onChange={(e) => { if (e.target.value) pin({ project_id: Number(e.target.value) }); }}>
            <option value="">a project with no order…</option>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
          </select>
        </div>
      </div>
    </div>
  );
};

export default withDevIdentifier(WeekSheetPage, "WeekSheetPage", "teal", "pages/timesheet/WeekSheetPage.tsx");
