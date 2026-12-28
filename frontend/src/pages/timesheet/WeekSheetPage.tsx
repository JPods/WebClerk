/* LastChecked: 2026-12-22 | WhereUsed: /timesheet route | WhoCreated: Bill+Claude */
/**
 * WeekSheetPage — My Week: one person's week (Bill, 2026-12-21, revision 6).
 *
 * The week is one time_sheet record whose config.lines are the lines: the work (a time item, a
 * project, an action), where its hours go (an order line, an invoice or a customer, typed as
 * 1005-so, 1097-inv or a customer), whether they are billed, and hours planned. Hours
 * worked are time entries: type hours in a cell and leave it, and that day's entry is saved. The
 * clock's own entries show beside the lines, read-only, by action (Q478): the person sorts out any
 * day that holds both. **+ line** clones a line to send hours somewhere else; moving hours between
 * lines is typing. ★ keeps a line for every new week.
 *
 * An admin approves the week's entries (approval is per entry, Q479); a cell not yet approved is
 * marked waiting, and one an invoice holds is locked. The +/- column shows, for an invoice line
 * whose newest hours are on a line, what it billed against the hours it took.
 *
 * The server reads the week (time_sheet~week) and keeps everything well formed; this page shows it
 * and sends what was typed. The arithmetic is weekSheet.ts.
 */
import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import apiClient from "@/api/axios";
import { getRecord, getRecords, newRecord, recordPath, refusedFrom, saveRecord } from "@/api/wcapi";
import { useAppSelector } from "@/store/hooks";
import { getUI } from "@/utils/contactUI";
import { withDevIdentifier } from "@/components/common/DevIdentifier";
import WaitingToBill from "./WaitingToBill";
import {
  addDays, balanceOf, carried, cellFor, counts, destinationOf, fromDay, fullLine, isEmptyLine, linesOf, NOWHERE, parseDestination,
  showDifference, showHours, strays, toDay, totals, typedInto, typedOf, waitingCount, weekDays, weekQuery, weekStart,
  withLine, withNewLine, withoutLine,
  type Cell, type Destination, type SheetLine, type TimeSheet, type Week, type WeekEntry,
} from "./weekSheet";

type Named = { id: number; label: string; sub?: string };

const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const results = (res: any): any[] => (Array.isArray(res?.results) ? res.results : []);
const personName = (c: any): string => c?.attention || c?.name || c?.email || `Contact ${c?.id}`;
const first = async (model: string, params: Record<string, unknown>) => results(await getRecords(model, { ...params, limit: 2 }))[0];

const cellStyle = (cell: Cell, isToday: boolean): React.CSSProperties => ({
  width: "100%", textAlign: "right", padding: "4px 6px", borderRadius: 4, outline: "none",
  background: cell.locked ? "var(--db-surface-alt)" : "var(--db-surface)",
  color: cell.isGuess ? "var(--db-text-muted)" : "var(--db-text)",
  // dashed = a guess or a forecast, solid = hours worked; a waiting cell is underlined amber
  border: `1px ${cell.isGuess || cell.into === "planned" ? "dashed" : "solid"} ${isToday ? "var(--db-accent)" : "var(--db-border)"}`,
  borderBottom: cell.waiting ? "2px solid var(--db-accent-amber, #f59e0b)" : undefined,
  fontStyle: cell.into === "planned" || cell.isGuess ? "italic" : "normal",
});

/** A document completed longer ago than this is old to send hours to (Q528, Bill 2026-12-23). */
const OLD_DAYS = 30;

/** A document typed in "goes to" that does not exist: an alert says what was typed, and the box empties. */
function missing(typed: string, why: string): Error {
  window.alert(`You entered ${typed.trim()}.\n\n${why} Nothing was saved.`);
  return new Error(why);
}

/** An order or invoice completed more than OLD_DAYS ago: an alert says so, and the hours still go there
 *  (warn, not police). dt_completed is stamped by the server when the document reached a terminal status. */
function warnIfOld(typed: string, doc: Record<string, any>) {
  const done = Number(doc.dt_completed) || 0;
  if (!done) return;
  const days = Math.floor((Date.now() - done) / 86_400_000);
  if (days <= OLD_DAYS) return;
  window.alert(`You entered ${typed.trim()}.\n\n${doc.ida} is old: it was ${doc.status || "completed"} on `
    + `${toDay(new Date(done))}, ${days} days ago. The hours will go there; change "goes to" if that is not meant.`);
}

/** Where a destination typed in its box points, or why it points nowhere. */
async function resolveDestination(typed: string, itemId?: number | null): Promise<Destination> {
  const said = parseDestination(typed);
  if (said.kind === "none") return NOWHERE;
  if (said.kind === "invoice") {
    const invoice = await first("invoice", { ida: said.ida });
    if (!invoice) throw missing(typed, `There is no invoice ${said.ida}.`);
    warnIfOld(typed, invoice);
    return { ...NOWHERE, invoice_id: Number(invoice.id) };
  }
  if (said.kind === "order") {
    const order = await first("order", { ida: said.ida });
    if (!order) throw missing(typed, `There is no order ${said.ida}.`);
    warnIfOld(typed, order);
    // The person names the order, never its line: the server gives the order's line of this item,
    // adding one when the order has none (Q529).
    if (!itemId) throw new Error(`Say what this work is (a time item) before sending it to ${order.ida}: `
      + "the hours go to the order's line of that item.");
    const got = (await apiClient.post(`${recordPath("order", Number(order.id))}time_line/`, { item: itemId })).data?.data?.result;
    return { ...NOWHERE, order_line: Number(got.order_line) };
  }
  const customer = (await first("customer", { ida: said.text })) || (await first("customer", { company: said.text }));
  if (!customer) throw new Error(`No customer is ${said.text}. Type an order (1005-so), an invoice (1097-inv) or a customer's ida.`);
  return { ...NOWHERE, customer_id: Number(customer.id) };
}

/** How a destination is written back in its box. */
async function writeDestination(d: Destination): Promise<string> {
  if (d.order_line) {
    const line = (await getRecord("order_line", d.order_line) as any)?.record;
    const order = line ? (await getRecord("order", Number(line.order_id ?? line.order)) as any)?.record : null;
    return order ? order.ida : `order line ${d.order_line}`;     // the order, never its line (Q529)
  }
  if (d.invoice_id) return (await getRecord("invoice", d.invoice_id) as any)?.record?.ida || `invoice ${d.invoice_id}`;
  if (d.customer_id) {
    const c = (await getRecord("customer", d.customer_id) as any)?.record;
    return c?.ida || c?.company || `customer ${d.customer_id}`;
  }
  return "";
}
const GONE: Record<string, string> = { item_id: "time item", order_line: "order line", invoice_id: "invoice", customer_id: "customer" };
const goneText = (gone: string[]) => gone.includes("item_id") && gone.length === 1
  ? "Its time item was deleted: put new hours on another line (+)"
  : `The ${gone.filter((g) => g !== "item_id").map((g) => GONE[g] || g).join(" and ")} it goes to was deleted: choose another place in Goes to`;
const destinationKey = (d: Destination) => `${d.order_line || ""}|${d.invoice_id || ""}|${d.customer_id || ""}`;

const WeekSheetPage: React.FC = () => {
  const me = useAppSelector((s) => s.auth.user) as any;
  const [theme] = useState<string>(() => getUI("theme.active", "dark"));
  const today = toDay(new Date());
  const [monday, setMonday] = useState(() => weekStart(today));
  const [personId, setPersonId] = useState<number | null>(me?.id ?? null);
  const [people, setPeople] = useState<Named[]>([]);
  const [sheet, setSheet] = useState<TimeSheet | null>(null);
  const [week, setWeek] = useState<Week | null>(null);
  // With no sheet yet: the lines the server will start this week with, from the last one.
  const [lastLines, setLastLines] = useState<SheetLine[]>([]);
  // With no sheet yet: how many entries (the clock's, most often) the week already holds.
  const [unseen, setUnseen] = useState(0);
  const [busy, setBusy] = useState(false);
  const [projects, setProjects] = useState<Named[]>([]);
  const [timeItems, setTimeItems] = useState<(Named & { billable: boolean })[]>([]);
  const [destinations, setDestinations] = useState<Record<string, string>>({});   // destinationKey → as written
  const [destDraft, setDestDraft] = useState<Record<string, string>>({});
  const [notesOpen, setNotesOpen] = useState<string | null>(null);
  const [pickItem, setPickItem] = useState<number | "">("");
  const [pickProject, setPickProject] = useState<number | "">("");
  const [onlyWorked, setOnlyWorked] = useState(false);
  const [itemsOpen, setItemsOpen] = useState(false);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [message, setMessage] = useState("");
  const [said, setSaid] = useState("");                    // what the server said after approving

  const days = useMemo(() => weekDays(monday), [monday]);

  useEffect(() => { if (personId == null && me?.id) setPersonId(me.id); }, [me?.id, personId]);

  useEffect(() => {
    const unread = (what: string) => (err: unknown) => setMessage(refusedFrom(err, `Could not read ${what}.`).message);
    getRecords("contact", { is_staff: true, is_active: true, limit: 200 })
      .then((res) => setPeople(results(res).map((c) => ({ id: Number(c.id), label: personName(c) }))))
      .catch(unread("the people"));
    getRecords("project", { is_active: true, limit: 500 })
      .then((res) => setProjects(results(res).map((p) => ({ id: Number(p.id), label: p.name || `Project ${p.id}`, sub: p.ida }))))
      .catch(unread("the projects"));
    getRecords("item", { purpose: "time-tracking", is_active: true, limit: 200 })
      .then((res) => setTimeItems(results(res).map((i) => ({ id: Number(i.id), label: i.name || i.ida,
        billable: i.config?.service?.billing?.is_billable !== false,
        sub: i.config?.service?.billing?.is_billable === false ? `${i.ida} · generally not billed`
          : `${i.ida}${Number(i.price?.base) ? ` · ${Number(i.price.base)}/${String(i.uom || "hr").toLowerCase()}` : ""}` }))
        .sort((a, b) => a.label.localeCompare(b.label))))
      .catch(unread("the time items"));
  }, []);

  const failed = (err: unknown, otherwise: string) =>
    setMessage(refusedFrom(err)?.message || (err as Error)?.message || otherwise);

  const readWeek = async (id: number): Promise<Week> =>
    (await apiClient.post(`${recordPath("time_sheet", id)}week/`, {})).data?.data?.result as Week;

  const load = useCallback(async () => {
    if (!personId) return;
    try {
      const q = weekQuery(days[0]);
      const found = results(await getRecords("time_sheet", {
        contact_id: personId, dt_begin__gte: q.from, dt_begin__lte: q.to, limit: 1,
      }, { cache: false } as any))[0] as TimeSheet | undefined;
      setSheet(found ? { ...found, id: Number(found.id) } : null);
      setWeek(found ? await readWeek(Number(found.id)) : null);
      const before = found ? null : results(await getRecords("time_sheet", {
        contact_id: personId, dt_begin__lt: q.from, ordering: "-dt_begin", limit: 1 }, { cache: false } as any))[0];
      setLastLines(carried(linesOf(before)));
      // A sheet is only the week's lines; entries count by person and day without one (Q475).
      setUnseen(found ? 0 : Number(((await getRecords("time_entry", { contact_id: personId, dt_begin__gte: q.moment - 12 * 3600000,
        dt_begin__lt: q.moment - 12 * 3600000 + 7 * 86400000, limit: 1 }, { cache: false } as any)) as any)?.count || 0));
    } catch (err) {
      failed(err, "Could not read the week.");
    }
  }, [personId, days]);

  useEffect(() => { load(); }, [load]);

  const lines = useMemo(() => week?.lines.map((l) => ({ ...l })) ?? lastLines, [week, lastLines]);
  const entries = useMemo(() => week?.entries ?? [], [week]);
  const mine = personId != null && Number(personId) === Number(me?.id);
  // Approval is an admin's (Q479); the server decides, this only keeps the button off other screens.
  const isAdmin = !!me?.is_superuser || String(me?.role || "").toLowerCase() === "admin";

  // Write each line's destination as the person would type it.
  useEffect(() => {
    const missing = lines.map(destinationOf).filter((d) => destinationKey(d) !== "||" && !(destinationKey(d) in destinations));
    if (!missing.length) return;
    let alive = true;
    Promise.all(missing.map(async (d) => [destinationKey(d), await writeDestination(d)] as const))
      .then((found) => { if (alive) setDestinations((prev) => ({ ...prev, ...Object.fromEntries(found) })); })
      .catch((err) => failed(err, "Could not read where the hours go."));
    return () => { alive = false; };
  }, [lines, destinations]);

  /** The week's sheet, made if this is the first thing done in the week. The server starts a new
   * sheet with the lines of the person's last one, keys and all. */
  const sheetForWeek = async (): Promise<TimeSheet> => {
    if (sheet) return sheet;
    const made = await newRecord("time_sheet", { dt_begin: weekQuery(days[0]).moment, contact: personId });
    const fresh = { ...(made.record as TimeSheet), id: Number(made.id) };
    setSheet(fresh);
    return fresh;
  };

  /** The moment a day of this week begins: the server says, also for a sheet made just now. */
  const dayBegin = async (sheetId: number, index: number): Promise<number> =>
    (week ?? await readWeek(sheetId)).days[index];

  const act = async (what: () => Promise<unknown>, otherwise: string) => {
    setBusy(true);
    setMessage("");
    try {
      await what();
    } catch (err) {
      failed(err, otherwise);
    } finally {
      await load();
      setBusy(false);
    }
  };

  /** Save the sheet's lines after a change; null changes nothing. */
  const saveLines = (change: (now: SheetLine[]) => SheetLine[] | null) => act(async () => {
    const current = await sheetForWeek();
    const next = change((await readWeek(current.id)).lines);
    if (next) await saveRecord("time_sheet", { id: current.id, config: { lines: next } });
  }, "The week was not saved.");

  const startWeek = () => act(sheetForWeek, "The week was not started.");

  const commit = (line: SheetLine, index: number, cell: Cell, typed: string) => {
    setDraft((d) => Object.fromEntries(Object.entries(d).filter(([k]) => k !== `${line.key}|${index}`)));
    const todo = typedInto(line, index, cell, typed);
    if (todo.kind === "none") return;
    if (todo.kind === "plan") { saveLines((now) => withLine(now, line.key, { planned: todo.planned })); return; }
    if (todo.kind === "change") {
      act(() => saveRecord("time_entry", { id: todo.entry.id, hours: todo.hours }), "The hours were not saved.");
      return;
    }
    act(async () => {
      const current = await sheetForWeek();
      // The line's work, destination and billable are the server's to put on the hours (L5-002).
      await newRecord("time_entry", { dt_begin: await dayBegin(current.id, index), contact: personId,
        time_sheet: current.id, line_key: line.key, hours: todo.hours });
    }, "The hours were not saved.");
  };

  const note = (line: SheetLine, index: number, entry: WeekEntry | null, text: string) => {
    if ((entry?.notes || "") === text) return;
    if (entry) { act(() => saveRecord("time_entry", { id: entry.id, notes: text }), "The note was not saved."); return; }
    act(async () => {
      const current = await sheetForWeek();
      await newRecord("time_entry", { dt_begin: await dayBegin(current.id, index), contact: personId,
        time_sheet: current.id, line_key: line.key, hours: 0, notes: text });
    }, "The note was not saved.");
  };

  const setDestination = (line: SheetLine, typed: string) => {
    setDestDraft((d) => Object.fromEntries(Object.entries(d).filter(([k]) => k !== line.key)));
    if (typed.trim() === (destinations[destinationKey(destinationOf(line))] || "")) return;
    act(async () => {
      const where = await resolveDestination(typed, line.item_id);
      const current = await sheetForWeek();
      const now = (await readWeek(current.id)).lines;
      await saveRecord("time_sheet", { id: current.id, config: { lines: withLine(now, line.key, where) } });
    }, "Where the hours go was not saved.");
  };

  const approve = () => act(async () => {
    if (!sheet) return;
    const done = (await apiClient.post(`${recordPath("time_sheet", sheet.id)}approve/`, {})).data?.data?.result;
    const both = (done?.both || []).map((b: any) => `${b.day}: ${showHours(b.typed)} typed, ${showHours(b.clock)} clocked`);
    setSaid(`${done?.approved ?? 0} entries approved${done?.running?.length ? `; ${done.running.length} running clock(s) left out` : ""}.`
      + (both.length ? ` Typed and clocked on the same day — check they are not the same work: ${both.join("; ")}.` : ""));
  }, "The week was not approved.");

  const keep = (line: SheetLine) => saveLines((now) => withLine(now, line.key, { is_kept: !line.is_kept }));
  const keepItem = (itemId: number) => saveLines((now) => {
    const at = now.find((l) => l.item_id === itemId && !l.project_id && !l.action_id);
    return at ? withLine(now, at.key, { is_kept: !at.is_kept }) : [...now, { ...fullLine({ item_id: itemId }), is_kept: true }];
  });
  const billable = (line: SheetLine) => line.is_billable ?? (timeItems.find((i) => i.id === line.item_id)?.billable ?? true);
  // A line whose hours are applied or billed is locked: the order or invoice decides from then on, and new
  // hours go on a new line (+) (Bill, 2026-12-23: "Once applied, they should be locked to change").
  const lineLocked = (line: SheetLine) => entries.some((e) => e.line_key === line.key && (e.is_billed || e.is_applied));
  const toApply = (line: SheetLine) => (line.order_line || line.invoice_id) && !line.customer_id
    ? entries.filter((e) => e.line_key === line.key && e.is_approved && !e.is_billed && !e.is_applied && e.is_billable && counts(e) && e.hours > 0)
    : [];
  const applyLine = (line: SheetLine, where: string) => {
    if (!sheet || !window.confirm(`Apply this line's approved hours to ${where}?\n\nThe line locks: from then on its hours `
      + `are changed on ${where}, and new hours go on a new line (+).`)) return;
    act(async () => {
      const done = (await apiClient.post(`${recordPath("time_sheet", sheet.id)}apply/`, { line: line.key })).data?.data?.result;
      setSaid(done?.message || "Applied.");
    }, "The hours were not applied.");
  };

  const sums = useMemo(() => totals(lines, entries, week?.clock || [], days, today), [lines, entries, week, days, today]);
  const lost = useMemo(() => strays(entries), [entries]);
  const waiting = useMemo(() => waitingCount(entries), [entries]);

  const lineName = (line: SheetLine): Named => {
    const project = projects.find((p) => p.id === line.project_id);
    const item = timeItems.find((i) => i.id === line.item_id);
    const action = entries.find((e) => e.action_id === line.action_id)?.action
      || week?.clock.find((c) => c.action_id === line.action_id)?.action;
    const label = item?.label || action || project?.label
      || (line.order_line ? "Order work" : line.item_id ? `Item ${line.item_id}` : `Project ${line.project_id}`);
    const sub = [item && project ? `on ${project.label}` : "", action && label !== action ? action : "",
      !item && !action && project ? "project" : ""].filter(Boolean).join(" · ");
    return { id: line.item_id || line.project_id || 0, label, sub: sub || item?.sub };
  };

  const button: React.CSSProperties = { border: "1px solid var(--db-border)", background: "var(--db-surface)",
    color: "var(--db-text)", borderRadius: 4, padding: "2px 8px", cursor: "pointer" };
  const select: React.CSSProperties = { ...button, maxWidth: 260 };
  const th: React.CSSProperties = { padding: "6px 8px", textAlign: "right", fontWeight: 600, color: "var(--db-text-muted)",
    borderBottom: "1px solid var(--db-border)", whiteSpace: "nowrap" };
  const td: React.CSSProperties = { padding: "3px 4px", borderBottom: "1px solid var(--db-border-light)" };
  const muted: React.CSSProperties = { color: "var(--db-text-muted)" };
  const COLS = 13;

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
            title="The time items you can use; ★ the ones your week opens with" onClick={() => setItemsOpen(!itemsOpen)}>My time items</button>
        )}
        <label style={{ marginLeft: "auto", ...muted, cursor: "pointer" }} title="Hide the lines with no hours this week">
          <input type="checkbox" checked={onlyWorked} onChange={(e) => setOnlyWorked(e.target.checked)} /> only lines with hours
        </label>
        <span style={muted}>
          solid = worked · <span style={{ fontStyle: "italic" }}>dashed = planned or a guess</span> ·{" "}
          <span style={{ borderBottom: "2px solid var(--db-accent-amber, #f59e0b)" }}>waiting approval</span>
        </span>
        {week && (
          <span data-wc="sheet-waiting" style={{ padding: "1px 8px", borderRadius: 10, border: "1px solid var(--db-border)",
            color: waiting ? "var(--db-accent-amber, #f59e0b)" : "var(--db-accent-green, #22c55e)" }}>
            {waiting ? `${waiting} waiting approval` : "All approved"}
          </span>
        )}
        {week && waiting > 0 && isAdmin && (
          <button style={button} disabled={busy} onClick={approve} data-wc="sheet-approve"
            title="An admin approves the week's entries; running clocks are left out">Approve</button>
        )}
      </div>

      {message && <div role="alert" className="px-3 py-1" style={{ color: "var(--db-accent-red, #ef4444)" }}>{message}</div>}
      {said && <div role="status" className="px-3 py-1" data-wc="sheet-said" style={muted}>{said}</div>}

      <div className="flex-1 min-h-0 overflow-auto px-3 py-2">
        {mine && itemsOpen && (
          <div data-wc="sheet-my-items-panel" className="mb-3" style={{ maxWidth: 700, border: "1px solid var(--db-border)", borderRadius: 4 }}>
            <div className="px-2 py-1" style={{ ...muted, borderBottom: "1px solid var(--db-border)" }}>
              The company's time items. ★ one to keep it as a line of every new week.
            </div>
            <table style={{ borderCollapse: "collapse", width: "100%" }}>
              <thead><tr>
                <th style={{ ...th, width: 40, textAlign: "center" }}>★</th>
                <th style={{ ...th, textAlign: "left" }}>time item</th>
                <th style={{ ...th, textAlign: "left" }}>ida · rate</th>
                <th style={{ ...th, width: 60 }}>billable</th>
              </tr></thead>
              <tbody>
                {!timeItems.length && (
                  <tr><td colSpan={4} style={{ ...td, ...muted }}>No time items yet. An admin makes them as items with purpose time-tracking.</td></tr>
                )}
                {timeItems.map((item) => {
                  const on = lines.some((l) => l.item_id === item.id && !l.project_id && !l.action_id && l.is_kept);
                  return (
                    <tr key={item.id} data-wc="sheet-my-item">
                      <td style={{ ...td, textAlign: "center" }}>
                        <button style={{ ...button, padding: "0 6px", color: on ? "var(--db-accent)" : undefined }} aria-pressed={on}
                          aria-label={`${item.label} every week`} disabled={busy} onClick={() => keepItem(item.id)}>{on ? "★" : "☆"}</button>
                      </td>
                      <td style={td}>{item.label}</td>
                      <td style={{ ...td, ...muted }}>{item.sub}</td>
                      <td style={{ ...td, textAlign: "center" }}>{item.billable ? "yes" : "no"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <table style={{ borderCollapse: "collapse", width: "100%", maxWidth: 1300 }}>
          <thead>
            <tr>
              <th style={{ ...th, textAlign: "left" }}>Work</th>
              <th style={{ ...th, textAlign: "left", width: 130 }} title="Where the hours go: an order (1005-so), an invoice (1097-inv), or a customer. Empty: not decided yet">Goes to</th>
              {days.map((d, i) => (
                <th key={d} style={{ ...th, color: d === today ? "var(--db-accent)" : th.color, width: 70 }}>{DAY_NAMES[i]} {fromDay(d).getDate()}</th>
              ))}
              <th style={{ ...th, width: 60 }}>Total</th>
              <th style={{ ...th, width: 60 }} title="What an invoice line billed against the hours it took: + billed more than worked">+/-</th>
              <th style={{ ...th, width: 56 }} title="Whether these hours may be billed to a customer. You decide; the time item only suggests.">Billable</th>
              <th style={{ ...th, width: 120 }} />
            </tr>
          </thead>
          <tbody>
            {!sheet && (
              <tr><td colSpan={COLS} style={{ ...td, padding: "8px 4px", ...muted }}>
                No sheet for this week yet. Type hours in any line, or{" "}
                <button style={button} disabled={busy} onClick={startWeek}>Start this week</button>{" "}
                with the lines kept (★), or with none kept, the last week's.
                {unseen > 0 && <span data-wc="sheet-unseen"> This week already holds {unseen} time {unseen === 1 ? "entry" : "entries"} (the clock's, most often); start the week to see them.</span>}
              </td></tr>
            )}
            {lines.map((line) => ({ line, name: lineName(line), typed: typedOf(entries, line.key) }))
              .filter(({ line }) => !(onlyWorked && isEmptyLine(line, entries)))
              .sort((a, b) => Number(b.line.is_kept) - Number(a.line.is_kept) || a.name.label.localeCompare(b.name.label))
              .map(({ line, name, typed }, ri) => {
                const rowAt = lines.indexOf(line);
                const balances = balanceOf(week?.invoices || [], { key: line.key });
                const destination = destinations[destinationKey(destinationOf(line))] ?? "";
                return (
                  <Fragment key={line.key || `new-${ri}`}>
                    <tr data-wc="sheet-row">
                      <td style={td}>
                        <div>{name.label}</div>
                        <div style={{ ...muted, fontSize: "0.85em" }}>{name.sub}</div>
                        {!!line.gone?.length && <div role="alert" data-wc="sheet-gone" style={{ color: "var(--db-accent-red, #ef4444)", fontSize: "0.85em" }}>
                          {goneText(line.gone)}</div>}
                        {lineLocked(line) && <div data-wc="sheet-applied" style={{ ...muted, fontSize: "0.85em" }}>
                          applied to {destination}: change it there · new hours: + line</div>}
                      </td>
                      <td style={td}>
                        <input aria-label={`${name.label} goes to`} data-wc="sheet-destination" placeholder="not yet"
                          disabled={busy || lineLocked(line)} title={lineLocked(line) ? `Applied to ${destination}: change these hours on ${destination}. New hours go on a new line (+)` : undefined}
                          style={{ ...cellStyle({ hours: 0, into: "hours", isGuess: false, entry: null, locked: false, waiting: false }, false), textAlign: "left" }}
                          value={destDraft[line.key] ?? destination}
                          onChange={(e) => setDestDraft((d) => ({ ...d, [line.key]: e.target.value }))}
                          onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }}
                          onBlur={() => { if (destDraft[line.key] !== undefined) setDestination(line, destDraft[line.key]); }} />
                      </td>
                      {days.map((d, i) => {
                        const cell = cellFor(line, typed[i], i, d, today);
                        const cellKey = `${line.key}|${i}`;
                        return (
                          <td key={d} style={td}>
                            <input aria-label={`${name.label} ${d}`} inputMode="decimal" disabled={cell.locked || lineLocked(line) || busy}
                              title={[cell.entry?.notes, cell.entry?.is_billed ? "Billed: these hours are on an invoice"
                                : cell.locked || lineLocked(line) ? `Applied to ${destination}: change them there. New hours go on a new line (+)`
                                : cell.waiting ? "Waiting for an admin's approval"
                                  : cell.isGuess ? "Planned. Press Enter to confirm, or type the hours worked" : ""].filter(Boolean).join(" — ") || undefined}
                              style={cellStyle(cell, d === today)} value={draft[cellKey] ?? showHours(cell.hours)}
                              onChange={(e) => setDraft((prev) => ({ ...prev, [cellKey]: e.target.value }))}
                              onKeyDown={(e) => {
                                if (e.key !== "Enter") return;
                                if (cell.isGuess && draft[cellKey] === undefined) commit(line, i, cell, showHours(cell.hours));
                                else (e.target as HTMLInputElement).blur();
                              }}
                              onBlur={() => { if (draft[cellKey] !== undefined) commit(line, i, cell, draft[cellKey]); }} />
                          </td>
                        );
                      })}
                      <td style={{ ...td, textAlign: "right", fontWeight: 600 }}>{showHours(sums.byRow[rowAt]) || "0"}</td>
                      <td style={{ ...td, textAlign: "right" }} data-wc="sheet-difference"
                        title={balances.map((b) => `${b.invoice}: billed ${showHours(b.quantity)}, took ${showHours(b.hours)} hours`).join("; ") || undefined}>
                        {balances.map((b) => showDifference(b.difference) || "0").join(" ")}
                      </td>
                      <td style={{ ...td, textAlign: "center" }}>
                        <input type="checkbox" aria-label={`${name.label} billable`} checked={billable(line)} disabled={busy || lineLocked(line)}
                          onChange={(e) => { const say = e.target.checked; saveLines((now) => withLine(now, line.key, { is_billable: say })); }} />
                      </td>
                      <td style={{ ...td, whiteSpace: "nowrap" }}>
                        <button style={{ ...button, padding: "0 6px", color: line.is_kept ? "var(--db-accent)" : undefined }} aria-pressed={line.is_kept}
                          data-wc="sheet-keep" disabled={busy} title={line.is_kept ? "In every new week. Click to stop" : "Keep this line for every new week"}
                          onClick={() => keep(line)}>{line.is_kept ? "★" : "☆"}</button>{" "}
                        {toApply(line).length > 0 && <><button style={{ ...button, padding: "0 6px" }} data-wc="sheet-apply" disabled={busy}
                          title={`Apply ${showHours(toApply(line).reduce((n, e) => n + e.hours, 0))} approved hours to ${destination}; the line then locks`}
                          onClick={() => applyLine(line, destination)}>Apply</button>{" "}</>}
                        <button style={{ ...button, padding: "0 6px" }} data-wc="sheet-clone" disabled={busy}
                          title="+ line: the same work, its hours going somewhere else"
                          onClick={() => saveLines((now) => withNewLine(now, { ...line, ...NOWHERE }))}>+</button>{" "}
                        <button style={{ ...button, padding: "0 6px", color: notesOpen === line.key ? "var(--db-accent)" : undefined }}
                          aria-expanded={notesOpen === line.key} data-wc="sheet-notes" title="What was done each day"
                          onClick={() => setNotesOpen(notesOpen === line.key ? null : line.key)}>✎</button>{" "}
                        {isEmptyLine(line, entries) && sheet && <button style={{ ...button, padding: "0 6px" }} disabled={busy}
                          title="Take this line off" onClick={() => saveLines((now) => withoutLine(now, line.key))}>×</button>}
                      </td>
                    </tr>
                    {notesOpen === line.key && (
                      <tr data-wc="sheet-notes-row">
                        <td colSpan={2} style={{ ...td, ...muted, textAlign: "right" }}>notes</td>
                        {days.map((d, i) => (
                          <td key={d} style={td}>
                            <textarea aria-label={`${name.label} ${d} note`} rows={2} defaultValue={typed[i]?.notes || ""} placeholder="note"
                              style={{ width: "100%", fontSize: "0.85em", padding: 3, borderRadius: 4, border: "1px solid var(--db-border)",
                                background: "var(--db-surface)", color: "var(--db-text)" }}
                              onBlur={(e) => note(line, i, typed[i], e.target.value.trim())} />
                          </td>
                        ))}
                        <td colSpan={4} style={td} />
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            {(week?.clock || []).map((row, ci) => {
              const balances = balanceOf(week?.invoices || [], { action_id: row.action_id });
              return (
                <tr key={`clock-${row.action_id}`} data-wc="sheet-clock-row" style={muted}>
                  <td style={td}><div>{row.action}</div><div style={{ fontSize: "0.85em" }}>clock · read-only</div></td>
                  <td style={td} />
                  {row.hours.map((h, i) => (
                    <td key={days[i]} style={{ ...td, textAlign: "right", paddingRight: 10 }}
                      title={(week?.both || []).some((b) => b.action_id === row.action_id && b.day === toDay(fromDay(days[i])))
                        ? "Typed hours on this action the same day: check they are not the same work" : undefined}>{showHours(h)}</td>
                  ))}
                  <td style={{ ...td, textAlign: "right", fontWeight: 600 }}>{showHours(sums.clockByRow[ci]) || "0"}</td>
                  <td style={{ ...td, textAlign: "right" }}>{balances.map((b) => showDifference(b.difference) || "0").join(" ")}</td>
                  <td colSpan={2} style={{ ...td, fontSize: "0.85em" }}>change it on the action</td>
                </tr>
              );
            })}
            {lost.length > 0 && (
              <tr data-wc="sheet-strays">
                <td colSpan={COLS} style={{ ...td, color: "var(--db-accent-amber, #f59e0b)" }}>
                  Hours on a line no longer on this sheet:{" "}
                  {lost.map((e) => `${DAY_NAMES[e.day]} ${showHours(e.hours)} h${e.is_billed ? " (billed)" : ""}`).join(", ")}.
                  {" "}They still count. Put the line back, or set them to 0.
                </td>
              </tr>
            )}
          </tbody>
          <tfoot>
            <tr>
              <td colSpan={2} style={{ ...td, fontWeight: 600 }}>Day total</td>
              {sums.byDay.map((h, i) => <td key={days[i]} style={{ ...td, textAlign: "right", fontWeight: 600, paddingRight: 10 }}>{showHours(h) || "0"}</td>)}
              <td style={{ ...td, textAlign: "right", fontWeight: 700 }}>{showHours(sums.week) || "0"}</td>
              <td colSpan={3} style={td} />
            </tr>
          </tfoot>
        </table>
        {!!week?.both.length && (
          <div className="mt-2" data-wc="sheet-both" style={{ color: "var(--db-accent-amber, #f59e0b)" }}>
            Typed and clocked on the same day — check they are not the same work:{" "}
            {week.both.map((b) => `${b.day}: ${showHours(b.typed)} typed, ${showHours(b.clock)} clocked`).join("; ")}.
          </div>
        )}

        <div className="flex items-center gap-2 mt-3 flex-wrap">
          <span style={muted}>Add a line:</span>
          <select aria-label="Time item" style={select} value={pickItem} onChange={(e) => setPickItem(e.target.value ? Number(e.target.value) : "")}>
            <option value="">{pickProject === "" ? "a time item…" : "no time item"}</option>
            {timeItems.map((i) => <option key={i.id} value={i.id}>{i.label}</option>)}
          </select>
          <span style={muted}>on</span>
          <select aria-label="Project" style={select} value={pickProject} onChange={(e) => setPickProject(e.target.value ? Number(e.target.value) : "")}>
            <option value="">no project</option>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
          </select>
          <button style={button} disabled={busy || (pickItem === "" && pickProject === "")} onClick={() => {
            saveLines((now) => withNewLine(now, { item_id: pickItem || null, project_id: pickProject || null }));
            setPickItem(""); setPickProject("");
          }}>Add</button>
          <span style={muted}>then type where its hours go · ★ keeps a line every week · + clones a line</span>
        </div>

        <WaitingToBill stamp={week} />
      </div>
    </div>
  );
};

export default withDevIdentifier(WeekSheetPage, "WeekSheetPage", "teal", "pages/timesheet/WeekSheetPage.tsx");
