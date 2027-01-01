/**
 * JournalEntriesPanel — the journal entry each document makes, in the flight simulator
 * (Bill, 2026-10-27: "a teaching tool rather than an accounting tool").
 *
 * For the simulation's invoices, cash and receipts: the entry the server WILL post (preview —
 * the real journalize, rolled back), then Post to journalize it for real, and the entry moves
 * to Posted. "Explain" switches between plain words and the ledger table; the same entries
 * either way. POST /wcapi/<model>/<id>/journal_preview/ and …/journalize/.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { getRecords, runCommand } from '@/api/wcapi';
import { formatCurrency } from '@/utils/stringUtils';
import { DbColumns, type DbColumnDef } from '@/apps/common/components/panels/DbColumns';

export interface JournalDoc { model: 'invoice' | 'cash' | 'receipt' | 'workorder'; id: number; ida: string }

export interface Entry { account: string; name: string; debit: number; credit: number; purpose: string }
/** may_post: the server's answer for this person, from the journalize command's own role list. */
export interface Preview { may_post?: boolean; posted: boolean; entries: Entry[]; debits: number; credits: number; balanced: boolean; note: string;
  headline?: string; headline_amount?: number;
  /** What to know before it posts, in the server's words (a cost no stock answers for, charges no line carries). */
  warning?: string }

const EXPLAIN_KEY = 'flightsim.journal.explain';

/** The ledger table: the shared list (DbColumns), its balance line as the footer. */
export const LEDGER_COLUMNS: DbColumnDef<Entry>[] = [
  { key: 'account', label: 'Account', render: (e) => <span style={{ fontFamily: 'ui-monospace, monospace' }}>{e.account}</span> },
  { key: 'name', label: 'Name', render: (e) => e.name },
  { key: 'debit', label: 'Debit', align: 'right', width: 90, render: (e) => (e.debit ? formatCurrency(e.debit) : '') },
  { key: 'credit', label: 'Credit', align: 'right', width: 90, render: (e) => (e.credit ? formatCurrency(e.credit) : '') },
];

/** What a line means, said plainly — by the account's role (the code after its number:
 *  1100-accounts_receivable), then by side. The GL rows carry no purpose, so the role is the
 *  reliable key. */
const MEANING: Record<string, { debit?: string; credit?: string }> = {
  accounts_receivable: { debit: 'the customer owes us more', credit: 'the customer owes us less' },
  sales_revenue: { credit: 'we earned revenue from the sale', debit: 'revenue taken back' },
  sales_discounts: { debit: 'a discount we gave reduces what we earned' },
  cost_of_goods_sold: { debit: 'what the goods cost us becomes an expense of the sale' },
  inventory: { debit: 'goods arrived on our shelves', credit: 'goods left our shelves' },
  sales_tax_payable: { credit: 'tax we collected and now owe the state', debit: 'tax we paid the state' },
  shipping_revenue: { credit: 'shipping we charged the customer' },
  cash: { debit: 'money arrived in the bank', credit: 'money left the bank' },
  undeposited_funds: { debit: 'money received, not yet deposited', credit: 'money deposited' },
  bad_debt: { debit: 'what we will not collect becomes a loss' },
  small_balance_writeoff: { debit: 'a small balance we will not collect becomes a loss' },
  accounts_payable: { credit: 'we owe the vendor', debit: 'we owe the vendor less' },
  received_not_billed: { debit: 'goods received, waiting for the vendor\'s bill',
                         credit: 'goods received, waiting for the vendor\'s bill' },
  opening_balance_equity: { credit: 'what the business started with', debit: 'what the business started with' },
};

const role = (account: string) => account.replace(/^[0-9]+-/, '');

function meaning(e: Entry): string {
  const side = e.debit ? 'debit' : 'credit';
  return MEANING[role(e.account)]?.[side] ?? `${side} ${e.name}`;
}

/** What happened, in a sentence, and its amount. The server says which (journal_preview.headline_of): it
 *  knows the document, whatever accounts the company or the customer posts it to. */
const HEADLINE: Record<string, (amount: string) => string> = {
  customer_owes: (a) => `we sold goods — the customer owes us ${a}`,
  customer_credited: (a) => `a credit — we owe the customer ${a}`,
  vendor_owed: (a) => `goods arrived — we owe the vendor ${a}`,
  vendor_credited: (a) => `a credit — the vendor owes us ${a}`,
  fine_owed: (a) => `a Small-Sting — we owe the person who filed it ${a}`,
  written_off: (a) => `we settled ${a} without money`,
  customer_paid: (a) => `the customer paid us ${a}`,
  paid_out: (a) => `we paid out ${a}`,
};

export function headline(doc: JournalDoc, p: Preview): string {
  const name = `${doc.model.charAt(0).toUpperCase()}${doc.model.slice(1)} ${doc.ida}`;
  if (!p.entries.length || !p.headline) return name;
  return `${name}: ${HEADLINE[p.headline](formatCurrency(p.headline_amount ?? 0))}`;
}

export async function command(doc: JournalDoc, verb: 'journal_preview' | 'journalize') {
  return runCommand(doc.model, doc.id, verb);
}

/** The cash applied to an invoice — payments, discounts, write-offs — read through the cash
 *  records' invoice link, the same reader the invoice's Cash panel uses. No new store
 *  (Bill, 2026-11-08: "The journal entries should also show the payments"). */
async function appliedCash(invoiceId: number): Promise<JournalDoc[]> {
  try {
    const res: any = await getRecords('cash', { invoice: invoiceId, limit: 100 });
    const rows: any[] = res?.results || res?.data?.results || [];
    return rows.filter((c) => c?.id).map((c) => ({ model: 'cash' as const, id: Number(c.id), ida: c.ida || `#${c.id}` }));
  } catch {
    return [];
  }
}

const DocEntry: React.FC<{ doc: JournalDoc; explain: boolean; onPosted: () => void }> = ({ doc, explain, onPosted }) => {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState('');
  const [posting, setPosting] = useState(false);
  const [notes, setNotes] = useState<string[]>([]);   // what the post also did ("released and posted")

  const load = useCallback(async () => {
    setError('');
    try { setPreview(await command(doc, 'journal_preview')); }
    catch (e: any) { setError(e?.response?.data?.message || e?.message || 'Preview failed'); }
  }, [doc]);
  useEffect(() => { load(); }, [load]);

  const post = async () => {
    // A receipt's charges have a question of their own, which the server asks when it is posted.
    if (doc.model === 'invoice' && preview?.warning && !confirm(`${preview.warning}\n\nPost it anyway?`)) return;
    setPosting(true);
    setError('');
    try {
      const result = await command(doc, 'journalize');
      setNotes(Array.isArray(result?.messages) ? result.messages : []);
      await load(); onPosted();
    }
    catch (e: any) { setError(e?.response?.data?.message || e?.message || 'Post failed'); }
    finally { setPosting(false); }
  };

  return (
    <div className="fs-journal-doc" style={{ borderBottom: '1px solid var(--db-border-light, #e9ecef)', padding: '6px 8px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <strong style={{ fontSize: 12 }}>{preview ? headline(doc, preview) : `${doc.model} ${doc.ida}`}</strong>
        {preview && (
          <span style={{ fontSize: 10, padding: '1px 6px', borderRadius: 8,
                         background: preview.posted ? 'var(--db-bg-row-active, #e7f1ff)' : 'var(--db-surface-alt, #f1f3f5)' }}>
            {preview.posted ? 'Posted' : 'Preview'}
          </span>
        )}
        {preview?.may_post && !preview.posted && preview.entries.length > 0 && (
          <button className="fs-btn" style={{ marginLeft: 'auto' }} onClick={post} disabled={posting}
                  title="Journalize this document: the entry below is written to the GL and the document locks">
            {posting ? 'Posting…' : 'Post'}
          </button>
        )}
      </div>
      {error && <div style={{ color: 'var(--db-accent-red, #c92a2a)', fontSize: 11 }}>{error}</div>}
      {notes.map((n, i) => <div key={i} style={{ fontSize: 11, opacity: 0.85 }} data-wc="journal-post-note">{n}</div>)}
      {preview?.warning && <div style={{ fontSize: 11, color: 'var(--db-accent-amber, #b45309)' }} data-wc="journal-warning">{preview.warning}</div>}
      {preview && !preview.entries.length && <div style={{ fontSize: 11, opacity: 0.7 }}>{preview.note}</div>}
      {preview && preview.entries.length > 0 && (explain ? (
        <div style={{ fontFamily: 'ui-monospace, monospace', fontSize: 11, marginTop: 4 }}>
          {[...preview.entries].sort((a, b) => (b.debit ? 1 : 0) - (a.debit ? 1 : 0)).map((e, i) => (
            <div key={i} style={{ display: 'grid', gridTemplateColumns: '2.2em 16em 7em 1fr', paddingLeft: e.debit ? 0 : '1.5em' }}>
              <span>{e.debit ? 'Dr' : 'Cr'}</span>
              <span title={e.account}>{e.name}</span>
              <span style={{ textAlign: 'right' }}>{formatCurrency(e.debit || e.credit)}</span>
              <span style={{ opacity: 0.7, paddingLeft: 8 }}>— {meaning(e)}</span>
            </div>
          ))}
          <div style={{ marginTop: 2, opacity: 0.8 }}>
            Debits {formatCurrency(preview.debits)} {preview.balanced ? '=' : '≠'} Credits {formatCurrency(preview.credits)} {preview.balanced ? '✓' : '✗'}
          </div>
        </div>
      ) : (
        <DbColumns<Entry & { _i: number }>
          storageKey="flightsim:journal"
          columns={LEDGER_COLUMNS}
          data={preview.entries.map((e, i) => ({ ...e, _i: i }))}
          rowKey={(e) => e._i}
          compact
          footer={
            <tr className="dg-tfoot-row">
              <td />
              {/* The footer sums every debit and every credit (AR + COGS on a sale), not the
                  document's total: Bill read $182.34 as the invoice total of 1056-inv, 2026-11-08. */}
              <td colSpan={2}>{preview.balanced ? 'Balanced — total debits / total credits' : 'OUT OF BALANCE — total debits / total credits'}</td>
              <td style={{ textAlign: 'right' }}>{formatCurrency(preview.debits)}</td>
              <td style={{ textAlign: 'right' }}>{formatCurrency(preview.credits)}</td>
            </tr>
          }
        />
      ))}
    </div>
  );
};

const JournalEntriesPanel: React.FC<{ docs: JournalDoc[]; onPosted: () => void }> = ({ docs, onPosted }) => {
  const [explain, setExplain] = useState<boolean>(() => {
    try { return localStorage.getItem(EXPLAIN_KEY) !== 'table'; } catch { return true; }
  });
  const toggle = (on: boolean) => {
    setExplain(on);
    try { localStorage.setItem(EXPLAIN_KEY, on ? 'explain' : 'table'); } catch { /* per-viewer convenience only */ }
  };
  // Each invoice's applied cash sits under the invoice's own entry; a cash doc the caller also
  // listed on its own is shown once, under its invoice.
  const [applied, setApplied] = useState<Record<number, JournalDoc[]>>({});
  const invoiceIds = docs.filter((d) => d.model === 'invoice').map((d) => d.id).join(',');
  useEffect(() => {
    let stale = false;
    (async () => {
      const pairs = await Promise.all(invoiceIds.split(',').filter(Boolean)
        .map(async (id) => [Number(id), await appliedCash(Number(id))] as const));
      if (!stale) setApplied(Object.fromEntries(pairs));
    })();
    return () => { stale = true; };
  }, [invoiceIds, onPosted]);
  const nestedIds = new Set(Object.values(applied).flat().map((c) => c.id));
  const shown = docs.filter((d) => !(d.model === 'cash' && nestedIds.has(d.id)));
  return (
    <>
      <label style={{ display: 'flex', alignItems: 'center', gap: 4, fontSize: 11, padding: '4px 8px' }}>
        <input type="checkbox" checked={explain} onChange={(e) => toggle(e.target.checked)} />
        Explain — plain words instead of the ledger table
      </label>
      {shown.length ? shown.map((d) => (
        <React.Fragment key={`${d.model}:${d.id}`}>
          <DocEntry doc={d} explain={explain} onPosted={onPosted} />
          {d.model === 'invoice' && (applied[d.id] || []).map((c) => (
            <div key={`cash:${c.id}`} style={{ paddingLeft: 16 }} data-wc="journal-applied-cash" title={`Applied to invoice ${d.ida}`}>
              <DocEntry doc={c} explain={explain} onPosted={onPosted} />
            </div>
          ))}
        </React.Fragment>
      )) : <div className="fs-section-empty">No invoice, cash or receipt yet</div>}
    </>
  );
};

export default JournalEntriesPanel;
