/**
 * SerialIssueDialog — issue a serialized unit to a customer on an invoice (serial~issue), so it can
 * be claimed and serviced (Bill, 2026-11-29: he tests serial service from the screen; the invoice's
 * Assign Serial entry was never built). Customer by search; invoice from that customer's invoices;
 * warranty months (12). The server links customer and invoice and starts the warranty clock.
 *
 * LastChecked: 2026-11-29 | WhereUsed: WorkflowSelect (serial Issue) | WhoCreated: Claude
 */
import React, { useEffect, useState } from 'react';
import { getRecords } from '@/api/wcapi';
import { OrgLookup } from '@/components/widgets/OrgLookupWidget';

export interface IssueChoice { customer_id: number; invoice_id?: number; warranty_months: number }

/** What is sent: the customer is required; an invoice only when one was chosen. */
export const issueBody = (customerId: number | null, invoiceId: number | null, months: number): IssueChoice | null =>
  customerId ? { customer_id: customerId, ...(invoiceId ? { invoice_id: invoiceId } : {}), warranty_months: months > 0 ? months : 12 } : null;

const SerialIssueDialog: React.FC<{ busy?: boolean; onCancel: () => void; onIssue: (body: IssueChoice) => void }> =
  ({ busy, onCancel, onIssue }) => {
    const [customer, setCustomer] = useState<{ id: number; company?: string } | null>(null);
    const [invoices, setInvoices] = useState<any[]>([]);
    const [invoiceId, setInvoiceId] = useState<number | null>(null);
    const [months, setMonths] = useState(12);
    useEffect(() => {
      setInvoiceId(null);
      if (!customer?.id) { setInvoices([]); return; }
      getRecords('invoice', { customer_id: customer.id, limit: 25, ordering: '-id' })
        .then((res: any) => setInvoices(res?.results || []))
        .catch(() => setInvoices([]));
    }, [customer?.id]);
    const body = issueBody(customer?.id ?? null, invoiceId, months);
    return (
      <div role="dialog" aria-modal="true" data-wc="serial-issue"
        style={{ position: 'fixed', inset: 0, background: 'rgba(15,23,42,0.35)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000 }}>
        <div style={{ background: 'var(--db-surface, #fff)', color: 'var(--db-text, #212529)', border: '1px solid var(--db-border, #dee2e6)', borderRadius: 6, padding: 16, minWidth: 380 }}>
          <div style={{ fontWeight: 600, marginBottom: 8 }}>Issue this unit</div>
          <div style={{ marginBottom: 8 }}>
            customer: <strong>{customer ? (customer.company || `#${customer.id}`) : 'none chosen'}</strong>{' '}
            <OrgLookup searchModel="customer" currentId={customer?.id ?? null} onSelect={(c) => setCustomer(c)} placeholder="customer name…" />
          </div>
          <label style={{ display: 'block', marginBottom: 8 }}>invoice:{' '}
            <select value={invoiceId ?? ''} onChange={(e) => setInvoiceId(e.target.value ? Number(e.target.value) : null)} disabled={!customer} data-wc-field="invoice_id">
              <option value="">(none)</option>
              {invoices.map((i) => <option key={i.id} value={i.id}>{i.ida || `#${i.id}`}</option>)}
            </select>
          </label>
          <label style={{ display: 'block', marginBottom: 12 }}>warranty months:{' '}
            <input type="number" min={0} value={months} onChange={(e) => setMonths(Number(e.target.value))} style={{ width: 60 }} data-wc-field="warranty_months" />
          </label>
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
            <button type="button" onClick={onCancel}>Cancel</button>
            <button type="button" disabled={!body || busy} onClick={() => body && onIssue(body)} data-wc="issue-serial">Issue</button>
          </div>
        </div>
      </div>
    );
  };

export default SerialIssueDialog;
