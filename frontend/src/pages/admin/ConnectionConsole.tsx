/**
 * ConnectionConsole — every bundle, outbound and inbound, pending and actioned (Bill, 2026-11-29).
 *
 * "create a Connection Console that is readable by all employees to see both outbound and
 * inbound pending and actioned. Once people are used to our connection process, we may expand
 * access." Employees read; admin sends and approves here (the server says which: may_send,
 * may_approve). The server builds each row from named facts and never sends a secret
 * (apps/sync/services/connection_console.py). The list is the shared DataGrid.
 *
 * LastChecked: 2026-11-29 | WhereUsed: Router /connection-console | WhoCreated: Claude
 */
import React, { useCallback, useEffect, useState } from 'react';
import { apiClient } from '@/api/axios';
import { manageAction, refusedFrom } from '../../api/wcapi';
import DataGrid, { type RichColumn } from '../../components/common/DataGrid';
import { formatDt } from '@/utils/fieldFormatters';

type Row = Record<string, any>;
type Page = {
  results: Row[]; total: number; directions: string[]; statuses: string[];
  may_send: boolean; may_approve: boolean; connections?: Array<{ id: number; name: string }>;
};

const DIRECTION_LABEL: Record<string, string> = { push: 'outbound', pull: 'inbound', sync: 'sync' };
const when = (ms?: number | null) => (ms ? formatDt(ms, 'datetime', 'dt_created') : '');
const recordText = (r: Row) => {
  const rec = r.record || {};
  return [rec.model, rec.purchase_ida || rec.purchase_id, rec.order_ida || rec.order_id].filter(Boolean).join(' ');
};
const canApprove = (r: Row) => r.direction === 'pull' && !r.approved && Boolean(r.record?.order_id) && Boolean(r.bundle_uuid);

const SendForm: React.FC<{ connections: Array<{ id: number; name: string }>; onSent: (text: string) => void;
                          onError: (text: string) => void }> = ({ connections, onSent, onError }) => {
  const [purchaseId, setPurchaseId] = useState('');
  const [connectionId, setConnectionId] = useState('');
  const [busy, setBusy] = useState(false);
  const send = async () => {
    setBusy(true);
    try {
      const res = await apiClient.post(`/wcapi/sync/po-to-so/${Number(purchaseId)}/`, { connection_id: Number(connectionId) });
      const data = (res.data as any)?.data ?? res.data;
      onSent(data?.sent ? `Purchase ${purchaseId} sent.` : `Purchase ${purchaseId}: ${data?.detail || 'bundle made, not sent'}.`);
      setPurchaseId('');
    } catch (e: any) {
      onError(e?.response?.data?.detail || refusedFrom(e, 'Not sent').message);
    } finally { setBusy(false); }
  };
  return (
    <div className="wc-console-request">
      <h3 className="wc-portal-section-title">Send a purchase to a vendor</h3>
      <label className="wc-console-field"><span>Purchase id</span>
        <input value={purchaseId} inputMode="numeric" onChange={(e) => setPurchaseId(e.target.value.replace(/\D/g, ''))}
               aria-label="Purchase id" /></label>
      <label className="wc-console-field"><span>Connection</span>
        <select value={connectionId} onChange={(e) => setConnectionId(e.target.value)} aria-label="Connection">
          <option value="">Choose…</option>
          {connections.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select></label>
      <button type="button" disabled={busy || !purchaseId || !connectionId} onClick={send}>{busy ? 'Sending…' : 'Send'}</button>
    </div>
  );
};

const ConnectionConsole: React.FC = () => {
  const [direction, setDirection] = useState('');
  const [status, setStatus] = useState('');
  const [page, setPage] = useState<Page | null>(null);
  const [message, setMessage] = useState<{ text: string; kind: 'error' | 'ok' } | null>(null);

  const load = useCallback(() => {
    manageAction('get_connection_console', { direction: direction || undefined, status: status || undefined, limit: 200 })
      .then((res: any) => setPage(res?.data ?? res))
      .catch((e) => setMessage({ text: refusedFrom(e, 'Could not load the Connection Console').message, kind: 'error' }));
  }, [direction, status]);
  useEffect(() => { load(); }, [load]);

  const approve = async (r: Row) => {
    try {
      await apiClient.post(`/wcapi/sync/bundle/${encodeURIComponent(r.bundle_uuid)}/approve/`, { bundle_id: r.id });
      setMessage({ text: `${r.record?.order_ida || 'Order'} approved.`, kind: 'ok' });
      load();
    } catch (e: any) {
      setMessage({ text: e?.response?.data?.detail || refusedFrom(e, 'Not approved').message, kind: 'error' });
    }
  };

  const importBundle = async (r: Row) => {
    try {
      const res = await apiClient.post(`/wcapi/bundle/${r.id}/import/`, {});
      const made = (res.data as any)?.data?.result;
      setMessage({ text: made?.order_id ? `Order ${made.order_ida || made.order_id} made, planned. Review it, then approve it.`
        : `Bundle ${r.id} imported.`, kind: 'ok' });
      load();
    } catch (e: any) {
      setMessage({ text: refusedFrom(e, 'Not imported').message, kind: 'error' });
    }
  };

  const columns: RichColumn[] = [
    { name: 'direction', cell: (r) => DIRECTION_LABEL[r.direction] || r.direction },
    { name: 'partner', cell: (r) => r.partner?.name || '' },
    { name: 'record', cell: recordText },
    { name: 'status', cell: (r) => (r.waiting ? 'waiting for import' : r.status) },
    { name: 'dt_created', cell: (r) => when(r.dt_created) },
    { name: 'acted_by', cell: (r) => (r.acted_by ? `${r.acted_by.name || r.acted_by.id} (${r.acted_by.verb})` : r.direction === 'pull' ? 'partner' : '') },
    { name: 'error', cell: (r) => r.error || '' },
    ...(page?.may_approve ? [{ name: 'approve', cell: (r: Row) => (r.waiting
      ? <button type="button" onClick={() => importBundle(r)} aria-label={`Import bundle ${r.id}`}>Import</button>
      : canApprove(r)
      ? <button type="button" onClick={() => approve(r)} aria-label={`Approve ${r.record?.order_ida || r.id}`}>Approve</button> : null) }] : []),
  ];

  return (
    <div className="wc-connection-console">
      <h2 className="wc-portal-section-title">Connection Console</h2>
      <p className="wc-console-hint">Every bundle sent to and received from partners. What a partner sends waits here until an admin imports it. Admin sends, imports and approves.</p>
      <div className="wc-console-filters">
        <label className="wc-console-field"><span>direction</span>
          <select value={direction} onChange={(e) => setDirection(e.target.value)} aria-label="direction">
            <option value="">all</option>
            {(page?.directions || []).map((d) => <option key={d} value={d}>{DIRECTION_LABEL[d] || d}</option>)}
          </select></label>
        <label className="wc-console-field"><span>status</span>
          <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="status">
            <option value="">all</option>
            {(page?.statuses || []).map((s) => <option key={s} value={s}>{s}</option>)}
          </select></label>
        <span className="wc-console-hint">{page ? `${page.total} bundles` : ''}</span>
      </div>
      {message && <div className={`wc-console-notice wc-console-notice-${message.kind}`} role="status">{message.text}</div>}
      {page?.may_send && (
        <SendForm connections={page.connections || []}
                  onSent={(text) => { setMessage({ text, kind: 'ok' }); load(); }}
                  onError={(text) => setMessage({ text, kind: 'error' })} />
      )}
      <DataGrid records={page?.results || []} columns={columns.map((c) => c.name)} richColumns={columns} />
    </div>
  );
};

export default ConnectionConsole;
