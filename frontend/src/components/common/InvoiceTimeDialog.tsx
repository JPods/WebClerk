/**
 * InvoiceTimeDialog — "Add Time" on an invoice: approved, billable hours that are on no order, ticked
 * onto this invoice (Bill, 2026-12-19, Q395: "They will invoice directly without an order"). The
 * server lists them (invoice~time_waiting), prices them for this customer, adds a line for each time
 * item and locks the hours (invoice~add_time). Hours on an order are invoiced from the order.
 *
 * LastChecked: 2026-12-19 | WhereUsed: WorkflowSelect (invoice Add Time) | WhoCreated: Bill+Claude
 */
import React, { useEffect, useMemo, useState } from 'react';
import apiClient from '@/api/axios';
import { getTimeBillingItems, recordPath, refusedFrom } from '@/api/wcapi';

export interface WaitingTime {
  id: number; dt_begin: number; hours: number; rate: number; notes: string; person: string;
  project_id: number | null; project: string; action: string; item_id: number | null; item: string;
}

/** The waiting hours under each project, by name, those with none last. */
export const byProject = (entries: WaitingTime[]): { project: string; entries: WaitingTime[] }[] => {
  const groups = new Map<string, WaitingTime[]>();
  for (const e of entries) groups.set(e.project, [...(groups.get(e.project) || []), e]);
  return [...groups].map(([project, list]) => ({ project, entries: list }))
    .sort((a, b) => Number(!a.project) - Number(!b.project) || a.project.localeCompare(b.project));
};

const hoursOf = (entries: WaitingTime[]) => Math.round(entries.reduce((sum, e) => sum + e.hours, 0) * 100) / 100;

interface Props { invoiceId: number; busy?: boolean; onCancel: () => void; onAdd: (body: { entries: number[]; item?: number }) => void }

const InvoiceTimeDialog: React.FC<Props> = ({ invoiceId, busy, onCancel, onAdd }) => {
  const [waiting, setWaiting] = useState<WaitingTime[] | null>(null);
  const [items, setItems] = useState<any[]>([]);
  const [chosen, setChosen] = useState<Set<number>>(new Set());
  const [item, setItem] = useState<number | ''>('');
  const [problem, setProblem] = useState('');

  useEffect(() => {
    apiClient.post(`${recordPath('invoice', invoiceId)}time_waiting/`, {})
      .then((res) => setWaiting(res.data?.data?.result?.entries || []))
      .catch((err) => setProblem(refusedFrom(err, 'Could not read the waiting hours.').message));
    getTimeBillingItems()
      .then((list) => setItems(list.filter((i: any) => /^(hr|hrs|hour|hours)$/i.test(String(i.uom || '')))))
      .catch((err) => setProblem(refusedFrom(err, 'Could not read the time items.').message));
  }, [invoiceId]);

  const groups = useMemo(() => byProject(waiting || []), [waiting]);
  const picked = (waiting || []).filter((e) => chosen.has(e.id));
  const unnamed = picked.some((e) => !e.item_id);
  const set = (ids: number[], on: boolean) => setChosen((prev) => {
    const next = new Set(prev);
    ids.forEach((id) => (on ? next.add(id) : next.delete(id)));
    return next;
  });
  const button: React.CSSProperties = { padding: '3px 12px', border: '1px solid var(--db-border)', borderRadius: 4,
    background: 'var(--db-surface)', color: 'var(--db-text)' };
  const muted: React.CSSProperties = { color: 'var(--db-text-muted)' };

  return (
    <div role="dialog" aria-modal="true" aria-label="Add time to this invoice" data-wc="invoice-time"
      style={{ position: 'fixed', inset: 0, background: 'rgba(15,23,42,0.35)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000, padding: 16 }}>
      <div style={{ background: 'var(--db-surface)', color: 'var(--db-text)', border: '1px solid var(--db-border)', borderRadius: 6,
        padding: 16, width: 680, maxWidth: '100%', maxHeight: '85vh', display: 'flex', flexDirection: 'column', gap: 10, fontSize: 13 }}>
        <div style={{ fontWeight: 600 }}>Add time to this invoice</div>
        <div style={muted}>Approved, billable hours on no order. Hours on an order are invoiced from the order.</div>
        {problem && <div role="alert" style={{ color: 'var(--db-accent-red)' }}>{problem}</div>}
        <div style={{ overflow: 'auto', flex: 1 }}>
          {waiting === null && !problem && <div style={muted}>Reading…</div>}
          {waiting?.length === 0 && <div style={muted}>No hours wait. Enter them on My Week, mark the row billable, and approve the week.</div>}
          {groups.map(({ project, entries }) => (
            <div key={project || '-'} style={{ marginBottom: 10 }}>
              <label style={{ display: 'flex', gap: 8, fontWeight: 600, borderBottom: '1px solid var(--db-border)', padding: '4px 0' }}>
                <input type="checkbox" checked={entries.every((e) => chosen.has(e.id))} onChange={(ev) => set(entries.map((e) => e.id), ev.target.checked)} />
                <span style={{ flex: 1 }}>{project || 'No project'}</span><span>{hoursOf(entries)} h</span>
              </label>
              {entries.map((e) => (
                <label key={e.id} data-wc="waiting-time" style={{ display: 'flex', gap: 8, padding: '3px 0 3px 20px', cursor: 'pointer' }}>
                  <input type="checkbox" checked={chosen.has(e.id)} onChange={(ev) => set([e.id], ev.target.checked)} />
                  <span style={{ width: 84 }}>{new Date(e.dt_begin).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: '2-digit' })}</span>
                  <span style={{ width: 44, textAlign: 'right' }}>{e.hours} h</span>
                  <span style={{ flex: 1 }}>{e.person} · {e.item || <em>no time item</em>}
                    {(e.action || e.notes) && <span style={muted}> · {[e.action, e.notes].filter(Boolean).join(' · ')}</span>}</span>
                </label>
              ))}
            </div>
          ))}
        </div>
        {unnamed && (
          <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}>Hours with no time item are sold as
            <select aria-label="Sold as" value={item} onChange={(e) => setItem(e.target.value ? Number(e.target.value) : '')}
              style={{ ...button, flex: 1 }}>
              <option value="">a time item…</option>
              {items.map((i) => <option key={i.id} value={i.id}>{i.name || i.ida}</option>)}
            </select>
          </label>
        )}
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <span style={{ flex: 1, ...muted }}>{picked.length ? `${hoursOf(picked)} hours chosen, priced for this customer` : 'Tick the hours to bill'}</span>
          <button type="button" style={button} onClick={onCancel}>Cancel</button>
          <button type="button" data-wc="invoice-time-add" disabled={busy || !picked.length || (unnamed && !item)}
            style={{ ...button, fontWeight: 600, opacity: !picked.length || (unnamed && !item) ? 0.5 : 1 }}
            onClick={() => onAdd({ entries: picked.map((e) => e.id), ...(unnamed && item ? { item } : {}) })}>Add to the invoice</button>
        </div>
      </div>
    </div>
  );
};

export default InvoiceTimeDialog;
