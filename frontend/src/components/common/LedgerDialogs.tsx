/**
 * The dialogs of the Workflow's ledger commands: unapply (cash, invoice), settle refund and charge (cash), reverse entry
 * (gl_journal) and journal entry (gl_account). Each gathers a command's body and stays open with what was typed when
 * the server refuses, showing its sentence. The server checks and calculates everything (Bill, 2026-12-28, Q787-Q789).
 *
 * LastChecked: 2026-12-28 | WhereUsed: WorkflowSelect | WhoCreated: Claude
 */
import React, { useEffect, useState } from 'react';
import AddRelatedDialog, { type RelatedField } from '@/apps/common/components/dialogs/AddRelatedDialog';
import { refusedFrom } from '@/api/wcapi';
import { formatCurrency } from '@/utils/stringUtils';

type Send = (body: Record<string, unknown>) => Promise<void>;
interface DialogProps { onSend: Send; onClose: () => void }

/** One row of <cash|invoice>~applied. */
export interface Application {
  application: number; cash_id?: number | null; invoice_id?: number | null; receipt_id?: number | null;
  amount: number; state?: string;
}

/** What an application is, from the record it is looked at on: the other side of it, and the amount. */
export const applicationLabel = (a: Application, model: string): string => {
  const other = model === 'invoice' ? `cash ${a.cash_id}` : a.receipt_id ? `receipt ${a.receipt_id}` : `invoice ${a.invoice_id}`;
  return `${formatCurrency(a.amount)} · ${other}${a.state === 'pending' ? ' (queued)' : ''}`;
};

const REASON: RelatedField = { name: 'reason', label: 'reason', kind: 'textarea', required: true };

export const UnapplyDialog: React.FC<DialogProps & { model: string; load: () => Promise<{ applications: Application[] }> }> =
  ({ model, load, onSend, onClose }) => {
    const [rows, setRows] = useState<Application[] | null>(null);
    const [failed, setFailed] = useState('');
    useEffect(() => {
      load().then((r) => setRows(r?.applications ?? [])).catch((e) => setFailed(refusedFrom(e, 'Not read').message));
    }, []); // eslint-disable-line react-hooks/exhaustive-deps
    if (!rows && !failed) return null;
    const some = !!rows?.length;
    return (
      <AddRelatedDialog isOpen title="Unapply" saveLabel="Unapply" onClose={onClose}
        subtitle={failed || (some ? 'The money goes back to its cash, and the document is open for it again.' : `Nothing is applied on this ${model}.`)}
        initial={rows?.length === 1 ? { application: String(rows[0].application) } : {}}
        fields={some ? [
          { name: 'application', label: 'application', kind: 'select', required: true,
            options: [{ value: '', label: '' }, ...rows!.map((a) => ({ value: String(a.application), label: applicationLabel(a, model) }))] },
          REASON] : [{ ...REASON, name: 'none', label: 'reason', placeholder: 'Nothing to unapply' }]}
        onSave={async (v) => {
          if (!some) throw new Error(failed || `Nothing is applied on this ${model}.`);
          await onSend({ application: Number(v.application), reason: v.reason });
        }} />
    );
  };

export const SettleRefundDialog: React.FC<DialogProps> = ({ onSend, onClose }) => (
  <AddRelatedDialog isOpen title="Settle refund" saveLabel="Record" onClose={onClose}
    subtitle="The card processor gave no clear answer. Look the refund up there, then record what it shows."
    fields={[
      { name: 'outcome', label: 'outcome', kind: 'select', required: true, options: [
        { value: '', label: '' },
        { value: 'refunded', label: 'it was refunded: take it off the invoice' },
        { value: 'not-refunded', label: 'it was not refunded: another refund may be tried' }] },
      { name: 'reference', label: 'reference', kind: 'text', placeholder: "The processor's number for the refund" }]}
    onSave={(v) => onSend({ outcome: v.outcome, reference: v.reference ?? '' })} />
);

export const SettleChargeDialog: React.FC<DialogProps> = ({ onSend, onClose }) => (
  <AddRelatedDialog isOpen title="Settle charge" saveLabel="Record" onClose={onClose}
    subtitle="The card processor gave no clear answer. Look the charge up there, then record what it shows."
    fields={[
      { name: 'outcome', label: 'outcome', kind: 'select', required: true, options: [
        { value: '', label: '' },
        { value: 'charged', label: 'it was charged: record the payment' },
        { value: 'not-charged', label: 'it was not charged: the invoice may be paid by card again' }] },
      { name: 'reference', label: 'reference', kind: 'text', placeholder: "The processor's transaction token; needed if it was charged" }]}
    onSave={(v) => onSend({ outcome: v.outcome, reference: v.reference ?? '' })} />
);

export const ReverseEntryDialog: React.FC<DialogProps & { entry: string }> = ({ entry, onSend, onClose }) => (
  <AddRelatedDialog isOpen title={`Reverse ${entry}`} saveLabel="Reverse" onClose={onClose} fields={[REASON]}
    subtitle="Posts the exact opposite of every row of this entry. Both stay in the journal."
    onSave={(v) => onSend({ reason: v.reason })} />
);

interface Line { account: string; debit: string; credit: string }
const EMPTY: Line = { account: '', debit: '', credit: '' };
const INPUT = 'w-full px-2 py-1 text-sm rounded border db-border-all db-bg-surface db-text';

/** The lines as sent: one with nothing typed on it is not a line. */
export const typedLines = (lines: Line[]) => lines
  .filter((l) => l.account.trim() || l.debit.trim() || l.credit.trim())
  .map((l) => ({ account: l.account.trim(), ...(l.debit.trim() && { debit: l.debit.trim() }), ...(l.credit.trim() && { credit: l.credit.trim() }) }));

export const JournalEntryDialog: React.FC<DialogProps & { account?: string }> = ({ account, onSend, onClose }) => {
  const [memo, setMemo] = useState('');
  const [lines, setLines] = useState<Line[]>([{ ...EMPTY, account: account ?? '' }, EMPTY]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const set = (at: number, name: keyof Line, value: string) =>
    setLines((held) => held.map((l, n) => (n === at ? { ...l, [name]: value } : l)));
  const post = async () => {
    setBusy(true);
    setError('');
    try {
      await onSend({ memo, lines: typedLines(lines) });
      onClose();
    } catch (e: any) {
      setError(e?.message || 'Not posted');
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center" role="dialog" aria-label="Journal entry">
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <div className="relative db-bg-surface db-text rounded-lg shadow-xl w-full max-w-lg mx-4 px-5 py-4">
        <h2 className="text-base font-semibold">Journal entry</h2>
        <div className="text-xs db-text-muted mb-3">Debits equal credits. A posted entry is not edited: it is reversed.</div>
        <label className="block text-xs db-text-muted mb-1" htmlFor="je-memo">memo *</label>
        <input id="je-memo" className={INPUT} maxLength={255} value={memo} onChange={(e) => setMemo(e.target.value)} />
        <table className="w-full my-3 text-sm">
          <thead><tr>{Object.keys(EMPTY).map((name) => <th key={name} className="text-left text-xs db-text-muted">{name}</th>)}</tr></thead>
          <tbody>
            {lines.map((line, at) => (
              <tr key={at}>
                {(Object.keys(EMPTY) as (keyof Line)[]).map((name) => (
                  <td key={name} className="p-0.5">
                    <input aria-label={`${name} ${at + 1}`} className={INPUT} value={line[name]}
                      inputMode={name === 'account' ? undefined : 'decimal'} onChange={(e) => set(at, name, e.target.value)} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {error && <div className="mb-2 text-sm db-text-red">{error}</div>}
        <div className="flex gap-2">
          <button type="button" className="text-sm db-text-muted mr-auto" onClick={() => setLines((held) => [...held, EMPTY])}>Add line</button>
          <button type="button" className="px-3 py-1.5 text-sm db-text-muted" onClick={onClose}>Cancel</button>
          <button type="button" disabled={busy || !memo.trim()} onClick={post} className="px-3 py-1.5 text-sm rounded disabled:opacity-50"
            style={{ background: 'var(--db-btn-primary)', color: 'var(--db-btn-primary-text)' }}>Post</button>
        </div>
      </div>
    </div>
  );
};
