/* LastChecked: 2026-12-19 | WhereUsed: /timesheet route | WhoCreated: Bill+Claude */
/**
 * WeekSheetPage — My Week: one person's time sheet for one week (Bill, 2026-12-14).
 *
 * The sheet is one time_sheet record; its config.lines are the rows (an order's task line, or a
 * project with no order) and each row holds seven days of hours. Type hours in a cell and leave
 * it: the sheet is saved. Days to come hold planned hours (the forecast); today and the days
 * behind hold hours worked, and a plan with nothing entered against it shows dashed, as a guess
 * to confirm. Approve turns the hours worked into time entries, which orders and invoices draw on.
 *
 * ★ keeps a row every week (contact.config.ui.timesheet.rows; Bill, 2026-12-19, Q397). With none kept,
 * a week starts with the last one's rows. **My time items** lists every time item the company offers
 * (purpose time-tracking), so a person can ★ their usual ones before the sheet holds them; it writes the
 * same kept rows, so there is one list of defaults, not two. Whether a row is billable is the person's decision; its time
 * item only gives the first guess.
 *
 * The server keeps the sheet well formed and does the approving (services/time_sheet.py); this
 * page reads, shows and sends what was typed. The arithmetic is weekSheet.ts.
 */
import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import apiClient from "@/api/axios";
import { getRecord, getRecords, newRecord, recordPath, refusedFrom, saveRecord } from "@/api/wcapi";
import { useAppSelector } from "@/store/hooks";
import { getUI, personUI, setUI } from "@/utils/contactUI";
import { withDevIdentifier } from "@/components/common/DevIdentifier";
import ActionTimePanel from "./ActionTimePanel";
import WaitingToBill from "./WaitingToBill";
import {
  addDays, billedCells, cellFor, fromDay, isEmptyRow, linesOf, rowKey, showHours, toDay, toggleKept, totals, typedInto,
  weekDays, weekQuery, weekStart, withBillable, withNote, withRow, withStanding, withoutRow,
  type Cell, type SheetLine, type TimeSheet, type WorkKey,
} from "./weekSheet";

type Named = { id: number; label: string; sub?: string };
type Line = Named & { order_id: number; hours: number };

const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const results = (res: any): any[] => (Array.isArray(res?.results) ? res.results : []);
const personName = (c: any): string => c?.attention || c?.name || c?.email || `Contact ${c?.id}`;
const lineLabel = (l: any): string => l?.item?.description || l?.item?.ida_item || `Line ${l?.line_number ?? l?.id}`;

const emptyWeek = () => { const { hours, planned, notes } = linesOf({ id: 0, dt_begin: 0, config: { lines: [{} as SheetLine] } })[0]; return { hours, planned, notes }; };

const cellStyle = (cell: Cell, isToday: boolean, locked: boolean): React.CSSProperties => ({
  width: "100%", textAlign: "right", padding: "4px 6px", borderRadius: 4, outline: "none",
  background: locked ? "var(--db-surface-alt)" : "var(--db-surface)",
  color: cell.isGuess ? "var(--db-text-muted)" : "var(--db-text)",
  // dashed = a guess or a forecast, solid = hours worked
  border: `1px ${cell.isGuess || cell.into === "planned" ? "dashed" : "solid"} ${isToday ? "var(--db-accent)" : "var(--db-border)"}`,
  fontStyle: cell.into === "planned" || cell.isGuess ? "italic" : "normal",
});

const WeekSheetPage: React.FC = () => {
  const me = useAppSelector((s) => s.auth.user) as any;
  const [theme] = useState<string>(() => getUI("theme.active", "dark"));
  const today = toDay(new Date());
  const [monday, setMonday] = useState(() => weekStart(today));
  const [personId, setPersonId] = useState<number | null>(me?.id ?? null);
  const [people, setPeople] = useState<Named[]>([]);
  const [sheet, setSheet] = useState<TimeSheet | null>(null);
  const [billed, setBilled] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [named, setNamed] = useState<Record<number, Line>>({});
  const [projects, setProjects] = useState<Named[]>([]);
  // The rows the signed-in person sees every week, saved in their own contact.config. Read from the
  // contact the session signed in with, not the browser's cache, which may be new or someone else's;
  // once changed here, what was chosen here.
  const [keptHere, setKeptHere] = useState<WorkKey[] | null>(null);
  const kept: WorkKey[] = useMemo(() => keptHere ?? (personUI<WorkKey[]>(me, "timesheet.rows") || []), [keptHere, me]);
  // With none kept and no sheet yet: the rows of the last sheet, which the server will start this one with.
  const [lastRows, setLastRows] = useState<SheetLine[]>([]);
  const [notesOpen, setNotesOpen] = useState<string | null>(null);      // the row whose notes are shown
  const [pickItem, setPickItem] = useState<number | "">("");
  const [pickProject, setPickProject] = useState<number | "">("");
  const [timeItems, setTimeItems] = useState<(Named & { billable: boolean })[]>([]);
  const [onlyWorked, setOnlyWorked] = useState(false);
  const [itemsOpen, setItemsOpen] = useState(false);                    // the My time items panel
  const [orders, setOrders] = useState<Named[]>([]);
  const [pickOrder, setPickOrder] = useState<number | "">("");
  const [orderLines, setOrderLines] = useState<Line[]>([]);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [message, setMessage] = useState("");

  const days = useMemo(() => weekDays(monday), [monday]);

  useEffect(() => { if (personId == null && me?.id) setPersonId(me.id); }, [me?.id, personId]);

  // People whose week can be shown, the projects, and the open orders rows are picked from.
  useEffect(() => {
    const unread = (what: string) => (err: unknown) => setMessage(refusedFrom(err, `Could not read ${what}.`).message);
    getRecords("contact", { is_staff: true, is_active: true, limit: 200 })
      .then((res) => setPeople(results(res).map((c) => ({ id: Number(c.id), label: personName(c) }))))
      .catch(unread("the people"));
    getRecords("project", { is_active: true, limit: 500 })
      .then((res) => setProjects(results(res).map((p) => ({ id: Number(p.id), label: p.name || `Project ${p.id}`, sub: p.ida }))))
      .catch(unread("the projects"));
    // The company's time items (purpose time-tracking), paid and unpaid alike.
    getRecords("item", { purpose: "time-tracking", is_active: true, limit: 200 })
      .then((res) => setTimeItems(results(res).map((i) => ({ id: Number(i.id), label: i.name || i.ida,
        billable: i.config?.service?.billing?.is_billable !== false,
        sub: i.config?.service?.billing?.is_billable === false ? `${i.ida} · generally not billed`
          : `${i.ida}${Number(i.price?.base) ? ` · ${Number(i.price.base)}/${String(i.uom || "hr").toLowerCase()}` : ""}` }))
        .sort((a, b) => a.label.localeCompare(b.label))))
      .catch(unread("the time items"));
    getRecords("order", { status: "open", limit: 200 })
      .then((res) => setOrders(results(res).map((o) => ({ id: Number(o.id), label: `${o.ida} ${o.company?.name || ""}`.trim() }))))
      .catch(unread("the open orders"));
  }, []);

  const load = useCallback(async () => {
    if (!personId) return;
    try {
      const q = weekQuery(days[0]);
      const found = results(await getRecords("time_sheet", {
        contact_id: personId, dt_begin__gte: q.from, dt_begin__lte: q.to, limit: 1,
      }, { cache: false } as any))[0] as TimeSheet | undefined;
      setSheet(found ? { ...found, id: Number(found.id) } : null);
      const before = found ? null : results(await getRecords("time_sheet", {
        contact_id: personId, dt_begin__lt: q.from, ordering: "-dt_begin", limit: 1 }, { cache: false } as any))[0];
      setLastRows(linesOf(before).map((l) => ({ ...l, ...emptyWeek() })));
      const entries = found ? results(await getRecords("time_entry", { time_sheet_id: found.id, status: "billed", limit: 200 },
        { cache: false } as any)) : [];
      setBilled(billedCells(found || null, entries));
      setMessage("");
    } catch (err) {
      setMessage(refusedFrom(err)?.message || (err as Error)?.message || "Could not read the week.");
    }
  }, [personId, days]);

  useEffect(() => { load(); }, [load]);

  const sheetLines = useMemo(() => linesOf(sheet), [sheet]);
  // What is kept is the signed-in person's: another person's week shows only its own rows.
  const mine = personId != null && Number(personId) === Number(me?.id);
  const keptKeys = useMemo(() => new Set(mine ? kept.map(rowKey) : []), [kept, mine]);
  const lines = useMemo(() => withStanding(sheetLines, mine && kept.length ? kept : sheet ? [] : lastRows),
    [sheetLines, kept, mine, sheet, lastRows]);
  const keep = (work: WorkKey) => { const next = toggleKept(kept, work); setKeptHere(next); setUI("timesheet.rows", next); };
  const approved = sheet?.status === "approved";

  // Name each order line a row shows: its order and its task.
  useEffect(() => {
    const missing = lines.map((r) => r.order_line).filter((id): id is number => !!id && !named[id]);
    if (!missing.length) return;
    let alive = true;
    Promise.all(missing.map(async (id) => {
      const line = (await getRecord("order_line", id) as any)?.record;
      const orderId = Number(line?.order_id ?? line?.order);
      return { id, order_id: orderId, label: lineLabel(line), sub: `Order ${orderId}`,
        hours: Number(line?.quantity?.active || 0) } as Line;
    })).then((found) => { if (alive) setNamed((prev) => ({ ...prev, ...Object.fromEntries(found.map((l) => [l.id, l])) })); })
      .catch((err) => setMessage(refusedFrom(err, "Could not read the order lines.").message));
    return () => { alive = false; };
  }, [lines, named]);

  // The lines of the order chosen in the picker.
  useEffect(() => {
    if (!pickOrder) { setOrderLines([]); return; }
    const order = orders.find((o) => o.id === pickOrder);
    getRecords("order_line", { order_id: pickOrder, limit: 200 })
      .then((res) => setOrderLines(results(res).map((l) => ({ id: Number(l.id), order_id: Number(pickOrder),
        label: lineLabel(l), sub: order?.label, hours: Number(l?.quantity?.active || 0) }))))
      .catch((err) => { setOrderLines([]); setMessage(refusedFrom(err, "Could not read the order's lines.").message); });
  }, [pickOrder, orders]);

  const failed = (err: unknown, otherwise: string) =>
    setMessage(refusedFrom(err)?.message || (err as Error)?.message || otherwise);

  /** The week's sheet, made if this is the first thing done in the week. The server starts a
   * new sheet with the rows of the person's last one. */
  const sheetForWeek = async (): Promise<TimeSheet> => {
    if (sheet) return sheet;
    const made = await newRecord("time_sheet", { dt_begin: weekQuery(days[0]).moment, contact: personId });
    const fresh = { ...(made.record as TimeSheet), id: Number(made.id) };
    setSheet(fresh);
    return fresh;
  };

  const save = async (change: (now: SheetLine[]) => SheetLine[] | null) => {
    setBusy(true);
    try {
      const current = await sheetForWeek();
      const next = change(linesOf(current));
      if (next) await saveRecord("time_sheet", { id: current.id, config: { lines: next } });
      await load();
    } catch (err) {
      failed(err, "The sheet was not saved.");
      await load();
    } finally {
      setBusy(false);
    }
  };

  const startWeek = () => save(() => null);
  const addRow = (work: WorkKey) => save((now) => { const next = withRow(now, work); return next === now ? null : next; });
  // Taking a row off also stops keeping it; a row that is only kept has nothing on the sheet to take off.
  const removeRow = (row: SheetLine, index: number) => {
    if (keptKeys.has(rowKey(row))) keep(row);
    if (index < sheetLines.length) save((now) => withoutRow(now, index));
  };
  /** Change one row, which joins the sheet first if it is only kept. */
  const changeRow = (row: SheetLine, change: (all: SheetLine[], at: number) => SheetLine[] | null) => save((now) => {
    const all = withRow(now, row);
    return change(all, all.findIndex((l) => rowKey(l) === rowKey(row)));
  });
  const billable = (row: SheetLine) => row.is_billable ?? (timeItems.find((i) => i.id === row.item_id)?.billable ?? true);

  const commit = (row: number, index: number, cell: Cell, typed: string) => {
    setDraft((d) => Object.fromEntries(Object.entries(d).filter(([k]) => k !== `${row}|${index}`)));
    const locked = billed.has(`${rowKey(lines[row])}|${index}`);
    if (!typedInto(lines, row, index, cell, typed, locked)) return;
    changeRow(lines[row], (all, at) => typedInto(all, at, index, cellFor(all[at], index, days[index], today), typed, locked));
  };

  const approve = async () => {
    if (!sheet) return;
    setBusy(true);
    try {
      await apiClient.post(`${recordPath("time_sheet", sheet.id)}approve/`, {});
      await load();
    } catch (err) {
      failed(err, "The sheet was not approved.");
    } finally {
      setBusy(false);
    }
  };

  const sums = useMemo(() => totals(lines, days, today), [lines, days, today]);
  const rowName = (row: WorkKey): Named => {
    if (row.order_line) {
      const line = named[row.order_line];
      if (!line) return { id: row.order_line, label: `Order line ${row.order_line}` };
      // the order's name is read when it is shown: the list of orders may arrive after the line
      return { ...line, sub: orders.find((o) => o.id === line.order_id)?.label || line.sub };
    }
    const project = projects.find((p) => p.id === row.project_id);
    if (row.item_id) {
      const item = timeItems.find((i) => i.id === row.item_id);
      return { id: row.item_id, label: item?.label || `Item ${row.item_id}`,
        sub: project ? `on ${project.label}` : item?.sub || "time item" };
    }
    return { id: row.project_id || 0, label: project?.label || `Project ${row.project_id}`, sub: "project" };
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
        {mine && (
          <button style={{ ...button, color: itemsOpen ? "var(--db-accent)" : undefined }} aria-expanded={itemsOpen} data-wc="sheet-my-items"
            title="The time items you can use; ★ the ones your week opens with" onClick={() => setItemsOpen(!itemsOpen)}>
            My time items{kept.some((k) => k.item_id && !k.project_id) ? ` (${kept.filter((k) => k.item_id && !k.project_id).length} ★)` : ""}
          </button>
        )}
        <label style={{ marginLeft: "auto", color: "var(--db-text-muted)", cursor: "pointer" }} title="Hide the rows with no hours this week">
          <input type="checkbox" checked={onlyWorked} onChange={(e) => setOnlyWorked(e.target.checked)} /> only rows with hours
        </label>
        <span style={{ color: "var(--db-text-muted)" }}>
          solid = worked · <span style={{ fontStyle: "italic" }}>dashed = planned or a guess</span>
        </span>
        {sheet && (
          <span data-wc="sheet-status" title={approved && sheet.config?.approval?.by?.name ? `Approved by ${sheet.config.approval.by.name}` : undefined}
            style={{ padding: "1px 8px", borderRadius: 10, border: "1px solid var(--db-border)",
              color: approved ? "var(--db-accent-green, #22c55e)" : "var(--db-text-muted)" }}>
            {approved ? `Approved · ${sheet.config?.approval?.entries ?? 0} entries` : "Open"}
          </span>
        )}
        {sheet && !approved && (
          <button style={button} disabled={busy} onClick={approve}
            title="Write the hours worked as time entries, which orders and invoices draw on">Approve</button>
        )}
      </div>

      {message && (
        <div role="alert" className="px-3 py-1" style={{ color: "var(--db-accent-red, #ef4444)" }}>{message}</div>
      )}

      <div className="flex-1 min-h-0 overflow-auto px-3 py-2">
        {mine && itemsOpen && (
          <div data-wc="sheet-my-items-panel" className="mb-3" style={{ maxWidth: 700, border: "1px solid var(--db-border)", borderRadius: 4 }}>
            <div className="px-2 py-1" style={{ color: "var(--db-text-muted)", borderBottom: "1px solid var(--db-border)" }}>
              The company's time items. ★ one to see it in your week every week; your week opens with these.
            </div>
            <table style={{ borderCollapse: "collapse", width: "100%" }}>
              <thead>
                <tr>
                  <th style={{ ...th, width: 40, textAlign: "center" }}>★</th>
                  <th style={{ ...th, textAlign: "left" }}>time item</th>
                  <th style={{ ...th, textAlign: "left" }}>ida · rate</th>
                  <th style={{ ...th, width: 60 }}>billable</th>
                </tr>
              </thead>
              <tbody>
                {!timeItems.length && (
                  <tr><td colSpan={4} style={{ ...td, color: "var(--db-text-muted)" }}>No time items yet. An admin makes them as items with purpose time-tracking.</td></tr>
                )}
                {timeItems.map((item) => {
                  const work = { item_id: item.id };
                  const on = keptKeys.has(rowKey(work));
                  return (
                    <tr key={item.id} data-wc="sheet-my-item">
                      <td style={{ ...td, textAlign: "center" }}>
                        <button style={{ ...button, padding: "0 6px", color: on ? "var(--db-accent)" : undefined }} aria-pressed={on}
                          aria-label={`${item.label} every week`} title={on ? "In your week every week. Click to stop" : "Show in your week every week"}
                          onClick={() => keep(work)}>{on ? "★" : "☆"}</button>
                      </td>
                      <td style={td}>{item.label}</td>
                      <td style={{ ...td, color: "var(--db-text-muted)" }}>{item.sub}</td>
                      <td style={{ ...td, textAlign: "center" }}>{item.billable ? "yes" : "no"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {kept.some((k) => k.order_line || k.project_id) && (
              <div className="px-2 py-1" style={{ color: "var(--db-text-muted)" }}>
                Your other ★ rows (an order's task, or work on a project) are kept from the sheet itself.
              </div>
            )}
          </div>
        )}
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
              <th style={{ ...th, width: 60 }} title="Whether these hours may be billed to a customer. You decide; the time item only suggests.">Billable</th>
              <th style={{ ...th, width: 110 }} />
            </tr>
          </thead>
          <tbody>
            {!sheet && (
              <tr><td colSpan={11} style={{ ...td, padding: "8px 4px", color: "var(--db-text-muted)" }}>
                No sheet for this week yet. Type hours in any row, or{" "}
                <button style={button} disabled={busy} onClick={startWeek}>Start this week</button>{" "}
                {mine && kept.length ? "with the rows you keep (★)." : "with the rows of the last one."}
              </td></tr>
            )}
            {/* The rows kept every week, then the rest, each in alphabetical order. ri stays the row's
                place in the sheet. */}
            {lines.map((row, ri) => ({ row, ri, name: rowName(row), isKept: keptKeys.has(rowKey(row)) }))
              .filter(({ row }) => !(onlyWorked && isEmptyRow(row)))
              .sort((a, b) => Number(b.isKept) - Number(a.isKept) || a.name.label.localeCompare(b.name.label)
                || (a.name.sub || "").localeCompare(b.name.sub || ""))
              .map(({ row, ri, name, isKept }) => {
              const key = rowKey(row);
              const noted = row.notes.some(Boolean);
              return (
                <Fragment key={key}>
                <tr data-wc="sheet-row">
                  <td style={td}>
                    <div>{name.label}</div>
                    <div style={{ color: "var(--db-text-muted)", fontSize: "0.85em" }}>{name.sub}</div>
                  </td>
                  {days.map((d, i) => {
                    const cell = cellFor(row, i, d, today);
                    const cellKey = `${ri}|${i}`;
                    const locked = billed.has(`${rowKey(row)}|${i}`);
                    return (
                      <td key={d} style={td}>
                        <input
                          aria-label={`${name.label} ${d}`}
                          inputMode="decimal"
                          disabled={locked}
                          title={[row.notes[i], locked ? "Billed: these hours are on an invoice" : cell.isGuess ? "Planned. Press Enter to confirm, or type the hours worked" : ""].filter(Boolean).join(" — ") || undefined}
                          style={cellStyle(cell, d === today, locked)}
                          value={draft[cellKey] ?? showHours(cell.hours)}
                          onChange={(e) => setDraft((prev) => ({ ...prev, [cellKey]: e.target.value }))}
                          onKeyDown={(e) => {
                            if (e.key !== "Enter") return;
                            // Enter on a guess confirms it as hours worked; otherwise it saves what was typed.
                            if (cell.isGuess && draft[cellKey] === undefined) commit(ri, i, cell, showHours(cell.hours));
                            else (e.target as HTMLInputElement).blur();
                          }}
                          onBlur={() => { if (draft[cellKey] !== undefined) commit(ri, i, cell, draft[cellKey]); }}
                        />
                      </td>
                    );
                  })}
                  <td style={{ ...td, textAlign: "right", fontWeight: 600 }}>{showHours(sums.byRow[ri]) || "0"}</td>
                  <td style={{ ...td, textAlign: "center" }}>
                    <input type="checkbox" aria-label={`${name.label} billable`} checked={billable(row)}
                      disabled={busy || days.some((_, i) => billed.has(`${key}|${i}`))}
                      onChange={(e) => { const say = e.target.checked; changeRow(row, (all, at) => withBillable(all, at, say)); }} />
                  </td>
                  <td style={{ ...td, whiteSpace: "nowrap" }}>
                    {mine && <button style={{ ...button, padding: "0 6px", color: isKept ? "var(--db-accent)" : undefined }} aria-pressed={isKept} data-wc="sheet-keep"
                      title={isKept ? "Shown every week. Click to stop" : "Show this row every week"} onClick={() => keep(row)}>{isKept ? "★" : "☆"}</button>}{" "}
                    <button style={{ ...button, padding: "0 6px", color: noted ? "var(--db-accent)" : undefined }} aria-expanded={notesOpen === key} data-wc="sheet-notes"
                      title={noted ? "Notes: what was done each day" : "Add a note to a day"} onClick={() => setNotesOpen(notesOpen === key ? null : key)}>✎</button>{" "}
                    {isEmptyRow(row) && (ri < sheetLines.length || isKept) && <button style={{ ...button, padding: "0 6px" }}
                      title="Take this row off" onClick={() => removeRow(row, ri)}>×</button>}
                  </td>
                </tr>
                {notesOpen === key && (
                  <tr data-wc="sheet-notes-row">
                    <td style={{ ...td, color: "var(--db-text-muted)", textAlign: "right" }}>notes</td>
                    {days.map((d, i) => (
                      <td key={d} style={td}>
                        <textarea aria-label={`${name.label} ${d} note`} rows={2} defaultValue={row.notes[i]} placeholder="note"
                          style={{ width: "100%", fontSize: "0.85em", padding: 3, borderRadius: 4, border: "1px solid var(--db-border)",
                            background: "var(--db-surface)", color: "var(--db-text)" }}
                          onBlur={(e) => { const note = e.target.value.trim();
                            if (note !== (row.notes[i] || "")) changeRow(row, (all, at) => withNote(all, at, i, note)); }} />
                      </td>
                    ))}
                    <td colSpan={3} style={td} />
                  </tr>
                )}
                </Fragment>
              );
            })}
          </tbody>
          <tfoot>
            <tr>
              <td style={{ ...td, fontWeight: 600 }}>Day total</td>
              {sums.byDay.map((h, i) => <td key={days[i]} style={{ ...td, textAlign: "right", fontWeight: 600, paddingRight: 10 }}>{showHours(h) || "0"}</td>)}
              <td style={{ ...td, textAlign: "right", fontWeight: 700 }}>{showHours(sums.week) || "0"}</td>
              <td colSpan={2} style={td} />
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
              setNamed((prev) => ({ ...prev, [line.id]: line }));
              addRow({ order_line: line.id });
              setPickOrder("");
            }}>
              <option value="">its task…</option>
              {orderLines.map((l) => <option key={l.id} value={l.id}>{l.label} ({showHours(l.hours) || "0"} h)</option>)}
            </select>
          )}
          <span style={{ color: "var(--db-text-muted)" }}>or</span>
          <select aria-label="Time item" style={select} value={pickItem} onChange={(e) => setPickItem(e.target.value ? Number(e.target.value) : "")}>
            <option value="">{pickProject === "" ? "a time item…" : "no time item"}</option>
            {timeItems.map((i) => <option key={i.id} value={i.id}>{i.label}</option>)}
          </select>
          <span style={{ color: "var(--db-text-muted)" }}>on</span>
          <select aria-label="Project" style={select} value={pickProject} onChange={(e) => setPickProject(e.target.value ? Number(e.target.value) : "")}>
            <option value="">no project</option>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
          </select>
          <button style={button} disabled={busy || (pickItem === "" && pickProject === "")} onClick={() => {
            addRow({ item_id: pickItem || null, project_id: pickProject || null });
            setPickItem(""); setPickProject("");
          }}>Add</button>
          <span style={{ color: "var(--db-text-muted)" }}>★ shows a row every week</span>
        </div>

        <ActionTimePanel sheet={sheet} stamp={sheet} onChanged={load} onWeek={setMonday} onStart={startWeek}
          rows={lines.map((row) => { const name = rowName(row); return { work: row, label: name.label, sub: name.sub }; })} />
        <WaitingToBill stamp={sheet} />
      </div>
    </div>
  );
};

export default withDevIdentifier(WeekSheetPage, "WeekSheetPage", "teal", "pages/timesheet/WeekSheetPage.tsx");
