/**
 * HeldDocuments — documents held in quarantine, and why (Bill, 2026-11-29: an admin "can see the
 * list of held documents and why each is held, and can delete one. Nothing more"). Clearing is
 * Athena's alone; there is no Clear here.
 *
 * LastChecked: 2026-11-29 | WhereUsed: Router /held-documents | WhoCreated: Claude
 */
import React, { useCallback, useEffect, useState } from 'react';
import { apiClient } from '@/api/axios';
import { manageAction, refusedFrom } from '../../api/wcapi';
import DataGrid, { type RichColumn } from '../../components/common/DataGrid';
import { formatDt } from '@/utils/fieldFormatters';

type Row = Record<string, any>;
const STATE: Record<string, string> = {
  waiting_for_review: 'Waiting for review', waiting_for_check: 'Waiting to be checked', refused: 'Refused',
};

const HeldDocuments: React.FC = () => {
  const [rows, setRows] = useState<Row[]>([]);
  const [note, setNote] = useState('');
  const [queue, setQueue] = useState<{ waiting: number; oldest_hours: number | null; waiting_for_scan: number } | null>(null);
  const [message, setMessage] = useState<{ text: string; kind: 'error' | 'ok' } | null>(null);

  const load = useCallback(() => {
    manageAction('get_held_documents', {})
      .then((res: any) => { const d = res?.data ?? res; setRows(d?.results || []); setNote(d?.note || ''); setQueue(d?.queue || null); })
      .catch((e) => setMessage({ text: refusedFrom(e, 'Could not load the held documents').message, kind: 'error' }));
  }, []);
  useEffect(() => { load(); }, [load]);

  const remove = async (r: Row) => {
    if (!window.confirm(`Delete ${r.name}? The record and its held file are removed.`)) return;
    try {
      await apiClient.delete(`/wcapi/document/${r.id}/delete/`);
      setMessage({ text: `${r.name} deleted.`, kind: 'ok' });
      load();
    } catch (e) {
      setMessage({ text: refusedFrom(e, 'Not deleted').message, kind: 'error' });
    }
  };

  const columns: RichColumn[] = [
    { name: 'name' },
    { name: 'parent', cell: (r) => (r.parent?.model ? `${r.parent.model} ${r.parent.id ?? ''}` : '') },
    { name: 'review_state', cell: (r) => STATE[r.review_state] || r.review_state },
    { name: 'why' },
    { name: 'dt_created', cell: (r) => (r.dt_created ? formatDt(r.dt_created, 'datetime', 'dt_created') : '') },
    { name: 'delete', cell: (r) => <button type="button" onClick={() => remove(r)} aria-label={`Delete ${r.name}`}>Delete</button> },
  ];

  return (
    <div className="wc-held-documents">
      <h2 className="wc-portal-section-title">Held documents</h2>
      <p className="wc-console-hint">Files waiting to be checked or reviewed. Athena clears them; an admin may delete one.</p>
      {queue && (
        <p className="wc-console-hint" data-testid="held-queue">
          {queue.waiting} waiting for Athena's review
          {queue.waiting && queue.oldest_hours != null
            ? `; the oldest has waited ${queue.oldest_hours < 48 ? `${Math.round(queue.oldest_hours)} hour(s)` : `${Math.round(queue.oldest_hours / 24)} day(s)`}` : ''}
          {queue.waiting_for_scan ? `; ${queue.waiting_for_scan} waiting for a virus scan` : ''}.
        </p>
      )}
      {note && <div className="wc-console-notice wc-console-notice-error" role="status">{note}</div>}
      {message && <div className={`wc-console-notice wc-console-notice-${message.kind}`} role="status">{message.text}</div>}
      {rows.length === 0 ? <p className="wc-portal-empty">Nothing is held.</p>
        : <DataGrid records={rows} columns={columns.map((c) => c.name)} richColumns={columns} />}
    </div>
  );
};

export default HeldDocuments;
