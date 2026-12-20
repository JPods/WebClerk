/* LastChecked: 2026-12-19 | WhereUsed: WeekSheetPage | WhoCreated: Bill+Claude */
/**
 * WaitingToBill — everyone's approved, billable hours that no invoice holds yet, so none are
 * forgotten (Bill, 2026-12-19, goal 4). Hours on an order show under the order, which invoices them
 * (Workflow, To Invoice). Hours on no order show under their project; any open invoice can take them
 * (Workflow, Add Time). Reads only.
 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getRecords, refusedFrom } from "@/api/wcapi";
import { showHours } from "./weekSheet";

interface Entry { hours: number | string; amount: number | string; order_line?: number | null; project_id?: number | null; time_sheet?: number | null }
export interface Waiting { order: number | null; project: number | null; hours: number; amount: number }

/** One total for each order, then for each project, then for hours on neither. Hours on a sheet that
 * is open again wait for its approval, as the server has it, and are left out. */
export const groupWaiting = (entries: Entry[], openSheets: Set<number>, orderOf: Record<number, number>): Waiting[] => {
  const groups = new Map<string, Waiting>();
  for (const e of entries) {
    if (e.time_sheet && openSheets.has(Number(e.time_sheet))) continue;
    const order = e.order_line ? orderOf[e.order_line] ?? null : null;
    const project = order ? null : e.project_id ?? null;
    const key = `${order}|${project}`;
    const g = groups.get(key) || { order, project, hours: 0, amount: 0 };
    groups.set(key, { ...g, hours: g.hours + Number(e.hours), amount: g.amount + Number(e.amount) });
  }
  const rank = (g: Waiting) => (g.order ? 0 : g.project ? 1 : 2);
  return [...groups.values()].sort((a, b) => rank(a) - rank(b) || b.hours - a.hours);
};

const LIMIT = 500;
const byIds = async (model: string, ids: (number | null | undefined)[]): Promise<any[]> => {
  const list = [...new Set(ids.filter(Boolean))];
  if (!list.length) return [];
  return ((await getRecords(model, { id__in: list.join(","), limit: list.length })) as any)?.results || [];
};

const WaitingToBill: React.FC<{ stamp: unknown }> = ({ stamp }) => {
  const [rows, setRows] = useState<(Waiting & { label: string })[] | null>(null);
  const [message, setMessage] = useState("");

  useEffect(() => {
    let alive = true;
    (async () => {
      const entries: Entry[] = ((await getRecords("time_entry", { is_billable: true, status: "open", invoice_line__isnull: true, hours__gt: 0, limit: LIMIT },
        { cache: false } as any)) as any)?.results || [];
      const [sheets, lines] = await Promise.all([
        byIds("time_sheet", entries.map((e) => e.time_sheet)), byIds("order_line", entries.map((e) => e.order_line))]);
      const groups = groupWaiting(entries, new Set(sheets.filter((s) => s.status !== "approved").map((s) => Number(s.id))),
        Object.fromEntries(lines.map((l) => [l.id, Number(l.order_id ?? l.order)])));
      const [orders, projects] = await Promise.all([
        byIds("order", groups.map((g) => g.order)), byIds("project", groups.map((g) => g.project))]);
      const order = (id: number) => { const o = orders.find((x) => Number(x.id) === id); return [o?.ida || `Order ${id}`, o?.company?.name].filter(Boolean).join(" "); };
      const project = (id: number) => projects.find((x) => Number(x.id) === id)?.name || `Project ${id}`;
      if (!alive) return;
      setMessage(entries.length === LIMIT ? `Showing the first ${LIMIT} entries; more wait.` : "");
      setRows(groups.map((g) => ({ ...g, label: g.order ? order(g.order) : g.project ? project(g.project) : "No order or project" })));
    })().catch((err) => { if (alive) setMessage(refusedFrom(err, "Could not read the hours waiting to be billed.").message); });
    return () => { alive = false; };
  }, [stamp]);

  const muted = { color: "var(--db-text-muted)" };
  const cell: React.CSSProperties = { padding: "4px 12px 4px 0", borderBottom: "1px solid var(--db-border)" };
  return (
    <section data-wc="waiting-to-bill" style={{ marginTop: 20, maxWidth: 1100 }}>
      <strong>Waiting to bill</strong>{" "}
      <span style={muted}>everyone's approved, billable hours on no invoice yet</span>
      {message && <div role="alert" style={{ color: "var(--db-accent-red)" }}>{message}</div>}
      {rows?.length === 0 && <div style={muted}>Nothing waits.</div>}
      {!!rows?.length && (
        <table style={{ borderCollapse: "collapse", marginTop: 6 }}><tbody>
          {rows.map((g) => (
            <tr key={`${g.order}|${g.project}`}>
              <td style={cell}>{g.order ? <Link to={`/order/${g.order}`}>{g.label}</Link> : g.label}</td>
              <td style={{ ...cell, textAlign: "right" }}>{showHours(g.hours)} h</td>
              <td style={{ ...cell, textAlign: "right" }} title="At the rates on the hours; the invoice uses the customer's price">
                {g.amount ? `about ${g.amount.toLocaleString(undefined, { maximumFractionDigits: 0 })}` : ""}</td>
              <td style={{ ...cell, ...muted }}>{g.order ? "open the order: Workflow, To Invoice" : "open an invoice: Workflow, Add Time"}</td>
            </tr>
          ))}
        </tbody></table>
      )}
    </section>
  );
};

export default WaitingToBill;
