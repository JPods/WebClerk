/**
 * AddCashDialog — add cash from an order, invoice or receipt (release #9, Bill 2026-09-26).
 *
 * Built on AddRelatedDialog (one generic add-a-related-record dialog). Save calls
 * POST /wcapi/<model>/<id>/add_cash/: the Cash is saved, then applied (invoice, receipt) or
 * kept as a deposit (order). "Write off the rest" adds a second Cash, method write-off, for
 * what is left — a company record against a loss account, never refused (Bill). On an invoice,
 * the customer's available cash is listed and applied through apply_balance; on a receipt, the
 * vendor's payments with money left are: prepayments, and ones already posted as an expense
 * (Bill, 2026-12-20, Q417 and Q422). On a credit memo (a negative balance) the money goes out: the
 * customer's cash paid out is listed, and what is applied to the memo is negative, as it is (Bill, 2026-12-20).
 * Replaces CashDialog and AddCashModal, which sent non-fields (cash_method_id, notes).
 * "Charge a card" (invoice only; never for reps — Bill, 2026-09-26) opens SpreedlyCardForm:
 * processGatewayCash makes a connection-payservice Cash, then pays it through the gateway.
 */
import ValueLabel from '@/components/common/ValueLabel';
import React, { useCallback, useEffect, useState } from 'react';
import { useDispatch } from 'react-redux';
import AddRelatedDialog, { RelatedField, RelatedValues } from '@/apps/common/components/dialogs/AddRelatedDialog';
import { everyRecord } from '@/api/everyRecord';
import { addCash, applyBalance } from '../models/cash/services/cashApi';
import SpreedlyCardForm from './SpreedlyCardForm';
import { useAppSelector } from '@/store/hooks';
import { showToast } from '@/store/slices/toastSlice';
import { formatCurrency } from '@/utils/stringUtils';

type CashDocument = 'order' | 'invoice' | 'receipt';

interface AddCashDialogProps {
  isOpen: boolean;
  onClose: () => void;
  model: CashDocument;
  id: number;
  /** What is still open on the document (an order: its total). */
  balance: number;
  customerId?: number | null;
  vendorId?: number | null;
  partyName?: string;
  onDone?: () => void;
}

const METHODS = [
  { value: 'check', label: 'Check' },
  { value: 'cash', label: 'Cash' },
  { value: 'ach', label: 'ACH' },
  { value: 'wire', label: 'Wire' },
  { value: 'card', label: 'Card (entered by hand)' },
  { value: 'other', label: 'Other' },
];
/** An invoice's settlements that are not money: each its own Cash on its own GL (Bill, 2026-11-02:
 *  "A 2% net 10 discount is 2 cash entries ... with different gls"). */
const ADJUSTMENTS = [
  { value: 'discount', label: 'Discount (early payment)' },
  { value: 'write-off', label: 'Write-off' },
  { value: 'small-balance', label: 'Small balance' },
];

const today = () => new Date().toISOString().slice(0, 10);

const AddCashDialog: React.FC<AddCashDialogProps> = ({
  isOpen, onClose, model, id, balance, customerId, vendorId, partyName, onDone,
}) => {
  const dispatch = useDispatch();
  const [available, setAvailable] = useState<any[]>([]);
  const [unread, setUnread] = useState('');       // why the payments already made could not be read
  // A write-off settles a receivable (AR); the AP side has no write-off yet (Fable: a receipt's
  // would post a disbursement that never happened).
  const canWriteOff = model === 'invoice' && balance >= 0;
  const isCredit = model === 'invoice' && balance < 0;
  // Reps do not take card payments at this time (Bill, 2026-09-26).
  const role = useAppSelector((state) => state.auth.user?.role);
  const isRep = role === 'rep';
  const canCharge = model === 'invoice' && !isRep && balance > 0;
  const [charging, setCharging] = useState(false);
  const [chargeAmount, setChargeAmount] = useState('');
  useEffect(() => { if (isOpen) { setCharging(false); setChargeAmount(balance > 0 ? String(balance) : ''); } },
            [isOpen, balance]);

  const loadAvailable = useCallback(async () => {
    // Only cash with money left, asked of the server (Fable: 50 then a client filter could miss them).
    // The type says which way it went: a credit memo and a bill take cash paid out.
    const ask = model === 'invoice' && customerId ? { customer_id: customerId, type: isCredit ? 'cash-out' : 'cash-in', available__gt: 0 }
      : model === 'receipt' && vendorId ? { vendor_id: vendorId, type: 'cash-out', available__gt: 0 } : null;
    setAvailable([]);
    setUnread('');
    if (!ask) return;
    try {
      setAvailable((await everyRecord('cash', ask)).filter((c: any) => (c.available ?? 0) > 0.005));
    } catch (e: any) {
      setUnread(e?.message || 'the server did not answer');
    }
  }, [model, customerId, vendorId, isCredit]);

  useEffect(() => { if (isOpen) loadAvailable(); }, [isOpen, loadAvailable]);

  const fields: RelatedField[] = [
    { name: 'amount', label: model === 'receipt' ? 'Amount paid' : isCredit ? 'Amount refunded (negative)' : 'Amount received', kind: 'number', required: true },
    { name: 'method', label: 'Method', kind: 'select', options: canWriteOff ? [...METHODS, ...ADJUSTMENTS] : METHODS },
    { name: 'date', label: 'Date', kind: 'date' },
    { name: 'reference', label: 'Reference / check #', kind: 'text', placeholder: 'Check #, trans ID…' },
    { name: 'reason', label: 'Note', kind: 'textarea', placeholder: 'Optional' },
    ...(canWriteOff ? [{ name: 'write_off_rest', kind: 'checkbox' as const,
                     // Names what it writes off: the balance less the amount received (Bill, 2026-10-25).
                     label: (v: RelatedValues) => {
                       const rest = Math.round((balance - (Number(v.amount) || 0)) * 100) / 100;
                       return rest > 0 ? `Write off what is left: ${formatCurrency(rest)}` : 'Write off what is left (nothing left)';
                     },
                     hint: 'A write-off Cash for the remaining balance, posted to bad debt' }] : []),
  ];

  const save = async (v: RelatedValues) => {
    const amount = Number(v.amount);
    // One command: the payment, its application and the write-off of what is left stand or
    // fall together on the server, so an action always balances (Bill, 2026-10-25).
    const result: any = await addCash(model, id, {
      amount, method: String(v.method || 'check'), reference: String(v.reference || ''),
      reason: String(v.reason || ''), date: v.date ? new Date(String(v.date)).toISOString() : undefined,
      ...(canWriteOff && v.write_off_rest ? { write_off_rest: true } : {}),
    });
    if (result?.applied?.state === 'refused') {
      dispatch(showToast({ message: result.applied.reason, type: 'info' }));
    } else {
      dispatch(showToast({ message: model === 'order'
        ? `Deposit of ${formatCurrency(amount)} recorded` : `${formatCurrency(amount)} applied`, type: 'success' }));
    }
    if (result?.written_off) {
      dispatch(showToast({ message: `${formatCurrency(result.written_off.amount)} written off`, type: 'success' }));
    }
    // The server's coaching (a payment on a planned invoice: release it — Bill, 2026-11-08).
    for (const note of (Array.isArray(result?.messages) ? result.messages : [])) {
      dispatch(showToast({ message: String(note), type: 'info' }));
    }
    onDone?.();
  };

  const applyExisting = async (cash: any) => {
    const amount = (isCredit ? -1 : 1) * Math.min(Number(cash.available) || 0, Math.abs(balance));
    try {
      await applyBalance(model as 'invoice' | 'receipt', id, { cash_id: cash.id, amount });
      dispatch(showToast({ message: `${formatCurrency(amount)} applied from cash ${cash.ida || cash.id}`, type: 'success' }));
      onDone?.();
      onClose();
    } catch (e: any) {
      dispatch(showToast({ message: e.message, type: 'error' }));
    }
  };

  return (
    <AddRelatedDialog
      isOpen={isOpen}
      title={model === 'order' ? 'Add a deposit' : model === 'receipt' ? 'Pay this bill' : isCredit ? 'Refund this credit memo' : 'Add cash'}
      subtitle={<>{partyName ? `${partyName} · ` : ''}{formatCurrency(balance)} open</>}
      fields={fields}
      initial={{ amount: balance > 0 || isCredit ? String(balance) : '', method: 'check', date: today() }}
      saveLabel={model === 'order' ? 'Record deposit' : 'Add and apply'}
      onSave={save}
      onClose={onClose}
    >
      {canCharge && (
        <div>
          <div className="text-xs font-semibold uppercase tracking-wider db-text-muted mb-1">Or charge a card</div>
          {!charging ? (
            <div className="flex items-center gap-2 text-sm db-text">
              <input type="number" min="0" step="0.01" value={chargeAmount}
                     onChange={(e) => setChargeAmount(e.target.value)}
                     className="w-28 px-2 py-0.5 rounded border db-input" aria-label="Amount to charge" />
              <button onClick={() => setCharging(true)}
                      disabled={!(Number(chargeAmount) > 0 && Number(chargeAmount) <= balance + 0.005)}
                      className="px-2 py-0.5 text-xs rounded disabled:opacity-50"
                      style={{ background: 'var(--db-btn-primary)', color: 'var(--db-btn-primary-text)' }}>
                Charge a card
              </button>
            </div>
          ) : (
            <SpreedlyCardForm
              invoiceId={id}
              amount={Number(chargeAmount)}
              customerName={partyName}
              onSuccess={() => { onDone?.(); onClose(); }}
              onCancel={() => setCharging(false)}
            />
          )}
        </div>
      )}
      {unread && (
        <div role="alert" className="text-sm text-red-600 dark:text-red-400">
          Could not read the payments already made, so none are listed: {unread}
        </div>
      )}
      {available.length > 0 && (
        <div>
          <div className="text-xs font-semibold uppercase tracking-wider db-text-muted mb-1">
            {model === 'receipt' || isCredit ? 'Or use a payment already made' : 'Or apply cash already received'}
          </div>
          {available.map((c) => (
            <div key={c.id} className="flex items-center justify-between py-1 text-sm db-text">
              <span>{c.ida || c.id} · {c.method ? <ValueLabel model="cash" field="method" value={c.method} /> : 'cash'}{model === 'receipt' && c.category ? <> · <ValueLabel model="cash" field="category" value={c.category} /></> : ''} · {formatCurrency(c.available)} available</span>
              <button onClick={() => applyExisting(c)} className="px-2 py-0.5 text-xs rounded"
                      style={{ background: 'var(--db-btn-primary)', color: 'var(--db-btn-primary-text)' }}>
                Apply
              </button>
            </div>
          ))}
        </div>
      )}
    </AddRelatedDialog>
  );
};

export default AddCashDialog;
