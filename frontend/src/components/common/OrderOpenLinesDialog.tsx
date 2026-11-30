/**
 * OrderOpenLinesDialog — order~complete with open lines: two confirmations, then each open line is
 * cut to what was invoiced (Bill, 2026-11-30): ordered (active) becomes the invoiced quantity, the
 * rest is kept as quantity.cancel, remaining goes to zero. Step 1 lists ordered, invoiced and remaining per
 * line, what is packed and not shipped, and the documents made from the order (left as they are).
 * Step 2 states the count and the value. The server refuses if the open lines changed between.
 *
 * LastChecked: 2026-11-30 | WhereUsed: WorkflowSelect (order Complete) | WhoCreated: Claude
 */
import React, { useState } from 'react';

export interface OpenLine {
  line_id: number; line_number: number; item: string; active: number; invoiced: number;
  remaining: number; value: number; packed: number; backorders: { id: number; qty_remaining: number }[];
}
export interface OpenLines {
  open_lines: OpenLine[]; open_line_count: number; value: number; currency: string;
  packed_not_shipped: OpenLine[]; made_from_left_open: { model: string; id: number; ida: string; status: string }[];
  completing_does: string;
}

export interface CompleteReport {
  order_id: number; ida: string; by: string; dt: number; value: number; currency: string;
  lines: { line_id: number; line_number: number; item: string; active_before: number; active: number; invoiced: number;
    remaining_before: number; remaining: number; cancel: number; value: number; packed: number; backorders_left_open: number[] }[];
  made_from_left_open: { model: string; id: number; ida: string; status: string }[];
}

export const money = (v: number, currency: string) => `${Number(v || 0).toFixed(2)}${currency ? ` ${currency}` : ''}`;

/** The second confirmation's sentence: the count and the value, never only the count. */
export const secondConfirm = (f: OpenLines) =>
  `Cancel the remaining quantity of ${f.open_line_count} open line(s), ${money(f.value, f.currency)}, and complete the order? Each line's ordered quantity becomes what was invoiced.`;

const box: React.CSSProperties = {
  background: 'var(--db-surface, #fff)', color: 'var(--db-text, #212529)', border: '1px solid var(--db-border, #dee2e6)',
  borderRadius: 6, padding: 16, minWidth: 420, maxWidth: 640, maxHeight: '80vh', overflow: 'auto',
};
const cell: React.CSSProperties = { padding: '2px 8px', borderBottom: '1px solid var(--db-border, #dee2e6)', textAlign: 'right' };

const OrderOpenLinesDialog: React.FC<{ found: OpenLines; busy?: boolean; onCancel: () => void; onConfirm: (count: number) => void }> =
  ({ found, busy, onCancel, onConfirm }) => {
    const [step, setStep] = useState<1 | 2>(1);
    return (
      <div role="dialog" aria-modal="true" data-wc="order-open-lines"
        style={{ position: 'fixed', inset: 0, background: 'rgba(15,23,42,0.35)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000 }}>
        <div style={box}>
          <div style={{ fontWeight: 600, marginBottom: 8 }}>{found.open_line_count} open line(s)</div>
          {step === 1 ? (
            <>
              <p style={{ margin: '0 0 8px' }}>{found.completing_does}</p>
              {found.packed_not_shipped.length > 0 && (
                <div role="alert" data-wc="packed-not-shipped"
                  style={{ border: '2px solid #dc2626', background: '#fef2f2', color: '#991b1b', borderRadius: 4, padding: 8, margin: '0 0 8px', fontWeight: 600 }}>
                  Packed and not shipped: completing takes these lines to zero remaining with goods already in a box.
                  <ul style={{ margin: '4px 0 0 16px' }}>
                    {found.packed_not_shipped.map((l) => <li key={l.line_id}>line {l.line_number} {l.item}: {l.packed} packed</li>)}
                  </ul>
                </div>
              )}
              <table style={{ borderCollapse: 'collapse', marginBottom: 8, width: '100%', fontSize: 12 }}>
                <thead><tr>{['line', 'item', 'ordered (active)', 'invoiced', 'remaining', 'value', 'backorders'].map((h) => <th key={h} style={cell}>{h}</th>)}</tr></thead>
                <tbody>
                  {found.open_lines.map((l) => (
                    <tr key={l.line_id}>
                      <td style={cell}>{l.line_number}</td><td style={{ ...cell, textAlign: 'left' }}>{l.item}</td>
                      <td style={cell}>{l.active}</td><td style={cell}>{l.invoiced}</td><td style={cell}>{l.remaining}</td>
                      <td style={cell}>{money(l.value, found.currency)}</td>
                      <td style={cell}>{l.backorders.length ? l.backorders.map((b) => `#${b.id} (${b.qty_remaining})`).join(', ') + ' stays open' : ''}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {found.made_from_left_open.length > 0 && (
                <div data-wc="made-from-left-open" style={{ marginBottom: 8 }}>
                  Made from this order, left open: {found.made_from_left_open.map((d) => `${d.model} ${d.ida || d.id}`).join(', ')}
                </div>
              )}
              <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                <button type="button" onClick={onCancel}>Keep the order open</button>
                <button type="button" onClick={() => setStep(2)} style={{ background: '#dc2626', color: '#fff', borderRadius: 4, padding: '2px 10px' }}>
                  Cancel the remaining and complete…</button>
              </div>
            </>
          ) : (
            <>
              <p style={{ margin: '0 0 8px', fontWeight: 600 }}>{secondConfirm(found)}</p>
              {found.made_from_left_open.length > 0 && (
                <p style={{ margin: '0 0 8px' }}>Made from this order, left open: {found.made_from_left_open.map((d) => `${d.model} ${d.ida || d.id}`).join(', ')}</p>
              )}
              <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                <button type="button" onClick={() => setStep(1)}>Back</button>
                <button type="button" disabled={busy} onClick={() => onConfirm(found.open_line_count)} data-wc="confirm-open-lines"
                  style={{ background: '#dc2626', color: '#fff', borderRadius: 4, padding: '2px 10px' }}>
                  Complete {found.open_line_count} line(s) and the order</button>
              </div>
            </>
          )}
        </div>
      </div>
    );
  };

/** What order~complete did, shown once it has run (Bill, 2026-11-29). The same report is kept in
 *  the Log (audit, order~complete) on the order. */
export const OrderCompleteReport: React.FC<{ report: CompleteReport; onClose: () => void }> = ({ report, onClose }) => (
  <div role="dialog" aria-modal="true" data-wc="order-complete-report"
    style={{ position: 'fixed', inset: 0, background: 'rgba(15,23,42,0.35)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000 }}>
    <div style={box}>
      <div style={{ fontWeight: 600, marginBottom: 4 }}>Order {report.ida} completed</div>
      <div style={{ marginBottom: 8, fontSize: 12 }}>
        By {report.by}, {new Date(report.dt).toLocaleString()}. {report.lines.length} line(s) cut to what was invoiced,
        {' '}{money(report.value, report.currency)} canceled.
      </div>
      <table style={{ borderCollapse: 'collapse', marginBottom: 8, width: '100%', fontSize: 12 }}>
        <thead><tr>{['line', 'item', 'ordered before', 'ordered now (active)', 'invoiced', 'canceled', 'remaining now', 'value canceled', 'backorders left open'].map((h) => <th key={h} style={cell}>{h}</th>)}</tr></thead>
        <tbody>
          {report.lines.map((l) => (
            <tr key={l.line_id}>
              <td style={cell}>{l.line_number}</td><td style={{ ...cell, textAlign: 'left' }}>{l.item}</td>
              <td style={cell}>{l.active_before}</td><td style={cell}>{l.active}</td><td style={cell}>{l.invoiced}</td>
              <td style={cell}>{l.cancel}</td><td style={cell}>{l.remaining}</td><td style={cell}>{money(l.value, report.currency)}</td>
              <td style={cell}>{l.backorders_left_open.map((b) => `#${b}`).join(', ')}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {report.made_from_left_open.length > 0 && (
        <div style={{ marginBottom: 8 }}>Made from this order, left open: {report.made_from_left_open.map((d) => `${d.model} ${d.ida || d.id}`).join(', ')}</div>
      )}
      <div style={{ display: 'flex', justifyContent: 'flex-end' }}><button type="button" onClick={onClose}>Close</button></div>
    </div>
  </div>
);

export default OrderOpenLinesDialog;
