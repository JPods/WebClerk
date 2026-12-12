/**
 * LineSerialsDialog — the serial numbers of a line; its quantity is their count (Bill, 2026-12-05,
 * of WC2: the quantity cell "opened a dialog ... to choose available serial numbers", and the same
 * "is also true for receipt.quantity.active").
 *
 * invoice: tick the item's units in stock (and the ones this line already holds); Save sends the
 *          whole list to invoice_line~serials {serial_ids}.
 * receipt: the numbers do not exist yet, so they are typed, pasted or scanned, one per line; Save
 *          sends the whole list to receipt_line~serials {serial_idas}.
 * The server sets the quantity and answers it; a refusal's sentence is shown here as it came.
 *
 * LastChecked: 2026-12-06 | WhereUsed: LineCardRenderer | WhoCreated: Claude
 */
import React, { useEffect, useMemo, useState } from 'react';
import apiClient from '@/api/axios';
import { getRecord, refusedFrom } from '@/api/wcapi';
import { callCommand } from '@/components/common/WorkflowSelect';
import type { SerialSite } from '@/apps/products/types/serialTypes';

export type SerialsMode = 'invoice' | 'receipt';

/** A unit as products/items/<id>/serials/ lists it. */
export interface SerialUnit {
  id: number;
  serial_ida: string;
  status: string;
  site?: SerialSite | null;
  config?: Record<string, any> | null;
  refs?: Record<string, any> | null;
}

/** What <line>~serials answers (data.result). */
export interface LineSerialsResult {
  line_id: number;
  quantity: number;
  serials: { id: number; serial_ida: string; status: string }[];
}

/** The documents whose line quantity is a count of serial numbers. */
export const isSerialDocument = (modelName?: string): modelName is SerialsMode =>
  modelName === 'invoice' || modelName === 'receipt';

/** An item is serialized when its flags say so (item.flags.serialized). */
export async function itemIsSerialized(itemId: number): Promise<boolean> {
  const payload: any = await getRecord('item', itemId);
  return payload?.record?.flags?.serialized === true;
}

/** Typed, pasted or scanned serial numbers: one per line; commas and tabs also part them, so a
 *  spreadsheet row or column pastes in. Blank entries are dropped; order is kept. */
export function parseSerials(text: string): string[] {
  return text.split(/[\n\r,\t]+/).map((s) => s.trim()).filter(Boolean);
}

/** The numbers that are in the list more than once, each named once. */
export function duplicateSerials(list: string[]): string[] {
  const seen = new Set<string>();
  const twice = new Set<string>();
  for (const s of list) (seen.has(s) ? twice : seen).add(s);
  return [...twice];
}

/** invoice_line~serials: the whole list of units the line ships. */
export const invoiceSerialsBody = (ids: Iterable<number>): { serial_ids: number[] } =>
  ({ serial_ids: [...new Set(ids)].sort((a, b) => a - b) });

/** receipt_line~serials: the whole list of numbers the line received. */
export const receiptSerialsBody = (text: string): { serial_idas: string[] } =>
  ({ serial_idas: parseSerials(text) });

/** The units an invoice line holds: issued, and marked with the line (config.sales_line_ref). */
export const heldByInvoiceLine = (units: SerialUnit[], lineId: number): SerialUnit[] =>
  units.filter((u) => u.status === 'issued' && Number(u.config?.sales_line_ref) === lineId);

/** The units a receipt line received (refs.source.receipt_line_id). */
export const heldByReceiptLine = (units: SerialUnit[], lineId: number): SerialUnit[] =>
  units.filter((u) => Number(u.refs?.source?.receipt_line_id) === lineId);

/** Why the dialog cannot open yet, or null: the command needs a saved line on a saved document. */
export function serialsNotYet(modelName: string, lineId: unknown, hasChanges: boolean): string | null {
  const saved = typeof lineId === 'number' && lineId > 0;
  return saved && !hasChanges ? null : `Save the ${modelName} first; then choose this line's serial numbers`;
}

async function unitsOf(itemId: number, status?: string): Promise<SerialUnit[]> {
  const res = await apiClient.get(`/wcapi/products/items/${itemId}/serials/`, status ? { params: { status } } : undefined);
  return res.data?.data?.results ?? [];
}

const bySerial = (a: SerialUnit, b: SerialUnit) => a.serial_ida.localeCompare(b.serial_ida, undefined, { numeric: true });

export interface LineSerialsDialogProps {
  mode: SerialsMode;
  lineId: number;
  itemId: number;
  itemCode: string;
  onCancel: () => void;
  /** The server's answer: the screen reloads the document and shows its quantity. */
  onSaved: (result: LineSerialsResult) => void;
}

const LineSerialsDialog: React.FC<LineSerialsDialogProps> = ({ mode, lineId, itemId, itemCode, onCancel, onSaved }) => {
  const [units, setUnits] = useState<SerialUnit[] | null>(null);   // invoice: in stock + held
  const [chosen, setChosen] = useState<Set<number>>(new Set());
  const [filter, setFilter] = useState('');
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState('');

  useEffect(() => {
    let live = true;
    const load = mode === 'invoice'
      ? Promise.all([unitsOf(itemId, 'available'), unitsOf(itemId, 'received'), unitsOf(itemId, 'issued')])
        .then(([available, received, issued]) => {
          const held = heldByInvoiceLine(issued, lineId);
          if (!live) return;
          setUnits([...held, ...available, ...received].sort(bySerial));
          setChosen(new Set(held.map((u) => u.id)));
        })
      : unitsOf(itemId).then((all) => {
          if (!live) return;
          const held = heldByReceiptLine(all, lineId).sort(bySerial);
          setUnits(held);
          setText(held.map((u) => u.serial_ida).join('\n'));
        });
    load.catch((err) => { if (live) { setUnits([]); setRefusal(refusedFrom(err, 'Could not read the serial numbers').message); } });
    return () => { live = false; };
  }, [mode, itemId, lineId]);

  const typed = useMemo(() => parseSerials(text), [text]);
  const twice = useMemo(() => duplicateSerials(typed), [typed]);
  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return (units ?? []).filter((u) => !q || u.serial_ida.toLowerCase().includes(q));
  }, [units, filter]);
  const count = mode === 'invoice' ? chosen.size : typed.length;

  const toggle = (id: number) => setChosen((prev) => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  const save = async () => {
    setBusy(true);
    setRefusal('');
    try {
      const result: LineSerialsResult = await callCommand(`${mode}_line`, lineId, 'serials',
        mode === 'invoice' ? invoiceSerialsBody(chosen) : receiptSerialsBody(text));
      onSaved(result);
    } catch (err) {
      setRefusal(refusedFrom(err, 'The serial numbers were not saved').message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div role="dialog" aria-modal="true" data-wc="line-serials" data-wc-mode={mode}
      style={{ position: 'fixed', inset: 0, background: 'rgba(15,23,42,0.35)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000 }}>
      <div style={{ background: 'var(--db-surface, #fff)', color: 'var(--db-text, #212529)', border: '1px solid var(--db-border, #dee2e6)', borderRadius: 6, padding: 16, minWidth: 380, maxWidth: 520 }}>
        <div style={{ fontWeight: 600, marginBottom: 8 }}>
          {mode === 'invoice' ? `Serial numbers this line ships: ${itemCode}` : `Serial numbers this line received: ${itemCode}`}
        </div>
        {units === null ? (
          <div style={{ marginBottom: 8 }}>reading…</div>
        ) : mode === 'invoice' ? (
          <>
            <input type="text" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="filter serial numbers…"
              data-wc-field="filter" autoFocus style={{ width: '100%', marginBottom: 8 }} />
            <div style={{ maxHeight: 280, overflowY: 'auto', border: '1px solid var(--db-border, #dee2e6)', borderRadius: 4, padding: 4, marginBottom: 8 }}>
              {units.length === 0 && <div>No units of {itemCode} in stock.</div>}
              {shown.map((u) => (
                <label key={u.id} style={{ display: 'block' }}>
                  <input type="checkbox" checked={chosen.has(u.id)} onChange={() => toggle(u.id)} data-wc-serial={u.id} />{' '}
                  {u.serial_ida} <span style={{ color: 'var(--wc-text-muted, #6c757d)' }}>{u.status === 'issued' ? 'on this line' : u.status}</span>
                </label>
              ))}
            </div>
          </>
        ) : (
          <textarea value={text} onChange={(e) => setText(e.target.value)} rows={10} autoFocus data-wc-field="serial_idas"
            placeholder="one serial number per line; type, paste or scan"
            style={{ width: '100%', marginBottom: 8, fontFamily: 'monospace' }} />
        )}
        <div style={{ marginBottom: 8 }} data-wc="serial-count">
          {count} {mode === 'invoice' ? 'chosen' : 'entered'}: quantity will be {count}
        </div>
        {mode === 'receipt' && twice.length > 0 && (
          <div role="alert" style={{ color: 'var(--wc-danger, #dc2626)', marginBottom: 8 }}>In the list twice: {twice.join(', ')}</div>
        )}
        {refusal && <div role="alert" data-wc="refusal" style={{ color: 'var(--wc-danger, #dc2626)', marginBottom: 8 }}>{refusal}</div>}
        <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
          <button type="button" onClick={onCancel}>Cancel</button>
          <button type="button" disabled={busy || units === null || twice.length > 0} onClick={save} data-wc="save-serials">Save</button>
        </div>
      </div>
    </div>
  );
};

export default LineSerialsDialog;
