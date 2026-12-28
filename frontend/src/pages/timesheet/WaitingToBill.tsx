/* LastChecked: 2026-12-22 | WhereUsed: WeekSheetPage | WhoCreated: Bill+Claude */
/**
 * WaitingToBill — everyone's approved, billable hours that no invoice holds yet, so none are
 * forgotten (Bill, 2026-12-19, goal 4; revision 6). Hours on an order show under the order, which
 * invoices them (Workflow, To Invoice). Hours meant for an invoice or a customer, or for nowhere
 * yet, show under it, or under their project; an invoice takes them with Workflow, Add Time.
 * Reads only.
 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getRecords, refusedFrom } from "@/api/wcapi";
import { showHours } from "./weekSheet";

interface Entry {
  hours: number | string; amount: number | string; order_line?: number | null; invoice_id?: number | null;
  customer_id?: number | null; project_id?: number | null; status?: string | null;
}
/** `applied`: the hours are on their order already, and To Invoice bills them. */
export interface Waiting { order: number | null; applied: boolean; invoice: number | null; customer: number | null; project: number | null; hours: number; amount: number }

/** One total for each order (hours applied to it, and hours not yet applied, apart), invoice and
 * customer the hours go to, then each project of hours going nowhere yet, then hours on neither. */
export const groupWaiting = (entries: Entry[], orderOf: Record<number, number>): Waiting[] => {
  const groups = new Map<string, Waiting>();
  for (const e of entries) {
    const order = e.order_line ? orderOf[e.order_line] ?? null : null;
    const invoice = order ? null : e.invoice_id ?? null;
    const customer = order || invoice ? null : e.customer_id ?? null;
    const project = order || invoice || customer ? null : e.project_id ?? null;
    const applied = !!order && e.status === "applied";
    const key = `${order}|${applied}|${invoice}|${customer}|${project}`;
    const g = groups.get(key) || { order, applied, invoice, customer, project, hours: 0, amount: 0 };
    groups.set(key, { ...g, hours: g.hours + Number(e.hours), amount: g.amount + Number(e.amount) });
  }
  const rank = (g: Waiting) => (g.order ? 0 : g.invoice ? 1 : g.customer ? 2 : g.project ? 3 : 4);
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
      // ready to bill: billable, approved, not dismissed, on no invoice, hours, and either still open
      // or applied to their order: applied hours wait for To Invoice (L5-001). Flagged hours do not.
      const entries: Entry[] = ((await getRecords("time_entry", { is_billable: true, is_dismissed: false, status__in: "open,applied",
        dt_approved__gt: 0, invoice_line__isnull: true, hours__gt: 0, limit: LIMIT }, { cache: false } as any)) as any)?.results || [];
      const lines = await byIds("order_line", entries.map((e) => e.order_line));
      const groups = groupWaiting(entries, Object.fromEntries(lines.map((l) => [l.id, Number(l.order_id ?? l.order)])));
      const [orders, invoices, customers, projects] = await Promise.all([
        byIds("order", groups.map((g) => g.order)), byIds("invoice", groups.map((g) => g.invoice)),
        byIds("customer", groups.map((g) => g.customer)), byIds("project", groups.map((g) => g.project))]);
      const named = (list: any[], id: number, what: string) => {
        const r = list.find((x) => Number(x.id) === id);
        return [r?.ida || r?.name || `${what} ${id}`, r?.company?.name || (typeof r?.company === "string" ? r.company : "")].filter(Boolean).join(" ");
      };
      const label = (g: Waiting) => g.order ? named(orders, g.order, "Order") : g.invoice ? named(invoices, g.invoice, "Invoice")
        : g.customer ? named(customers, g.customer, "Customer") : g.project ? named(projects, g.project, "Project") : "Nowhere yet, no project";
      if (!alive) return;
      setMessage(entries.length === LIMIT ? `Showing the first ${LIMIT} entries; more wait.` : "");
      setRows(groups.map((g) => ({ ...g, label: label(g) })));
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
            <tr key={`${g.order}|${g.applied}|${g.invoice}|${g.customer}|${g.project}`}>
              <td style={cell}>{g.order ? <Link to={`/order/${g.order}`}>{g.label}</Link>
                : g.invoice ? <Link to={`/invoice/${g.invoice}`}>{g.label}</Link> : g.label}</td>
              <td style={{ ...cell, textAlign: "right" }}>{showHours(g.hours)} h</td>
              <td style={{ ...cell, textAlign: "right" }} title="At the rates on the hours; the invoice uses the customer's price">
                {g.amount ? `about ${g.amount.toLocaleString(undefined, { maximumFractionDigits: 0 })}` : ""}</td>
              <td style={{ ...cell, ...muted }}>{g.order ? (g.applied ? "applied: open the order: Workflow, To Invoice" : "not applied yet: Apply on My Week, or open the order: Workflow, Add Time")
                : g.invoice ? "open the invoice: Workflow, Add Time" : "open an invoice for the customer: Workflow, Add Time"}</td>
            </tr>
          ))}
        </tbody></table>
      )}
    </section>
  );
};

export default WaitingToBill;
