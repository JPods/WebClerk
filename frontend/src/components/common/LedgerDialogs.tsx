/**
 * The dialogs of the Workflow's ledger commands: unapply (cash, invoice, receipt), refund, settle refund and charge (cash), reverse entry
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

/** One row of <cash|invoice|receipt>~applied. */
export interface Application {
  application: number; cash_id?: number | null; invoice_id?: number | null; receipt_id?: number | null;
  amount: number; state?: string;
}

/** What an application is, from the record it is looked at on: the other side of it, and the amount. */
export const applicationLabel = (a: Application, model: string): string => {
  const other = model !== 'cash' ? `cash ${a.cash_id}` : a.receipt_id ? `receipt ${a.receipt_id}` : `invoice ${a.invoice_id}`;
  return `${formatCurrency(a.amount)} · ${other}${a.state === 'pending' ? ' (queued)' : ''}`;
};

const INPUT = 'w-full px-2 py-1 text-sm rounded border db-border-all db-bg-surface db-text';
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

/** What cash~refund_preview answers: what is left, and the amount's two parts in proportion. */
export interface RefundPreview { left: number; refund: number; money: number; surcharge: number; choose: boolean }

const cents = (typed: string): number => Math.round(Number(typed) * 100);
const REFUND_FIELDS = { amount: 'amount', money: "customer's money", surcharge: 'surcharge' } as const;

/** Refund a card payment. Of one that carried a surcharge, a part refund shows how much is the customer's money and how
 *  much is surcharge, in proportion until the person changes it (Bill, 2026-12-28, Q819). The server says the parts. */
export const RefundDialog: React.FC<DialogProps & { load: (body: Record<string, unknown>) => Promise<RefundPreview> }> =
  ({ load, onSend, onClose }) => {
    const [shown, setShown] = useState<RefundPreview | null>(null);
    const [typed, setTyped] = useState({ amount: '', money: '', surcharge: '' });
    const [error, setError] = useState('');
    const [busy, setBusy] = useState(false);
    const split = !!shown?.choose;
    const read = async (body: Record<string, unknown>) => {
      setBusy(true);
      setError('');
      try {
        const parts = await load(body);
        setShown(parts);
        setTyped({ amount: parts.refund.toFixed(2), money: parts.money.toFixed(2), surcharge: parts.surcharge.toFixed(2) });
      } catch (e) {
        setShown(null);
        setError(refusedFrom(e, 'Not read').message);
      } finally {
        setBusy(false);
      }
    };
    useEffect(() => { read({}); }, []); // eslint-disable-line react-hooks/exhaustive-deps
    // The parts belong to the amount they were read for: another amount is read again before it can be sent.
    const isRead = !!shown && cents(typed.amount) === cents(String(shown.refund));
    const refund = async () => {
      setBusy(true);
      setError('');
      try {
        await onSend({ amount_cents: cents(typed.amount),
          ...(split && { money_cents: cents(typed.money), surcharge_cents: cents(typed.surcharge) }) });
        onClose();
      } catch (e: any) {
        setError(e?.message || 'Not refunded');
      } finally {
        setBusy(false);
      }
    };
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center" role="dialog" aria-label="Refund card">
        <div className="absolute inset-0 bg-black/50" onClick={onClose} />
        <div className="relative db-bg-surface db-text rounded-lg shadow-xl w-full max-w-md mx-4 px-5 py-4">
          <h2 className="text-base font-semibold">Refund card</h2>
          <div className="text-xs db-text-muted mb-3">
            {shown && `${formatCurrency(shown.left)} is left to refund. `}The money goes back to the card, and its invoice is open for it again.
          </div>
          {(Object.keys(REFUND_FIELDS) as (keyof typeof REFUND_FIELDS)[]).filter((name) => name === 'amount' || split).map((name) => (
            <div key={name} className="mb-2">
              <label className="block text-xs db-text-muted mb-1" htmlFor={`rf-${name}`}>{REFUND_FIELDS[name]}</label>
              <input id={`rf-${name}`} className={INPUT} type="number" min="0" step="0.01" value={typed[name]}
                onChange={(e) => setTyped((held) => ({ ...held, [name]: e.target.value }))}
                onBlur={name === 'amount' ? () => { if (!isRead && typed.amount) read({ amount_cents: cents(typed.amount) }); } : undefined} />
            </div>
          ))}
          {split && <div className="text-xs db-text-muted mb-2">This payment carried a card surcharge. The two parts add up to the refund; change them if it should be otherwise.</div>}
          {error && <div role="alert" className="mb-2 text-sm db-text-red">{error}</div>}
          <div className="flex justify-end gap-2">
            <button type="button" className="px-3 py-1.5 text-sm db-text-muted" onClick={onClose}>Cancel</button>
            <button type="button" disabled={busy || !isRead} onClick={refund} className="px-3 py-1.5 text-sm rounded disabled:opacity-50"
              style={{ background: 'var(--db-btn-primary)', color: 'var(--db-btn-primary-text)' }}>Refund</button>
          </div>
        </div>
      </div>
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
