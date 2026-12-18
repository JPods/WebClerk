/**
 * SharePanel — private links to one document, for people without a login (Bill, 2026-12-17).
 *
 * For whom, why, the last day, and optionally how many openings; the address is shown once, to
 * copy. Below, the document's links with their state and openings, and Cancel. The server decides
 * who may, words every refusal and names the days allowed (document~share, ~shares, ~unshare).
 *
 * LastChecked: 2026-12-18 | WhereUsed: panelRegistry `share` (document form) | WhoCreated: Claude
 */
import React, { useCallback, useEffect, useState } from 'react';
import { apiClient } from '@/api/axios';
import { refusedFrom } from '@/api/wcapi';
import DataGrid, { type RichColumn } from '@/components/common/DataGrid';
import { formatDt } from '@/utils/fieldFormatters';

interface ShareRow {
  id: number; for: string; why: string; state: string; made_by: string; dt_expires: number;
  openings: number; max_openings: number | null; dt_last_opened: number;
}
interface Days { first: string; default: string; last: string }

const STATE: Record<string, string> = { active: 'Open', cancelled: 'Cancelled', expired: 'Ended', used_up: 'Used up',
  maker_inactive: 'Stopped: maker inactive' };
const FIELD = { display: 'inline-flex', alignItems: 'center', gap: 4, marginRight: 12 } as const;

const SharePanel: React.FC<{ documentId: number }> = ({ documentId }) => {
  const [rows, setRows] = useState<ShareRow[]>([]);
  const [days, setDays] = useState<Days | null>(null);
  const [held, setHeld] = useState('');
  const [who, setWho] = useState('');
  const [why, setWhy] = useState('');
  const [ends, setEnds] = useState('');
  const [limit, setLimit] = useState('');
  const [made, setMade] = useState<{ address: string; note: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const run = useCallback(async (command: string, body: object) => {
    const res = await apiClient.post(`/wcapi/document/${documentId}/${command}/`, body);
    return res.data?.data?.result;
  }, [documentId]);

  const load = useCallback(async () => {
    try {
      const out = await run('shares', {});
      setRows(out?.links || []);
      setHeld(out?.held || '');
      setDays(out?.ends || null);
      setEnds((now) => now || out?.ends?.default || '');
    } catch (e) {
      setError(refusedFrom(e, 'Could not load the links').message);
    }
  }, [run]);
  useEffect(() => { void load(); }, [load]);

  const act = async (work: () => Promise<void>, failed: string) => {
    setBusy(true);
    setError('');
    try {
      await work();
      await load();
    } catch (e) {
      setError(refusedFrom(e, failed).message);
    } finally {
      setBusy(false);
    }
  };

  const make = () => act(async () => {
    setMade(null);
    const out = await run('share', { for: who, why, ends, max_openings: limit });
    setMade({ address: out.address, note: out.note || '' });
    setCopied(false);
    setWho(''); setWhy(''); setLimit(''); setEnds(days?.default || '');
  }, 'The link was not made');

  const cancel = (r: ShareRow) => {
    if (!window.confirm(`Cancel the link for ${r.for}? It stops working now.`)) return;
    void act(async () => { await run('unshare', { link_id: r.id }); }, 'The link was not cancelled');
  };

  const copy = async () => {
    if (!made) return;
    try {
      await navigator.clipboard.writeText(made.address);
      setCopied(true);
    } catch {
      setError('The browser did not copy it. Select the link and copy it.');
    }
  };

  const columns: RichColumn[] = [
    { name: 'for' },
    { name: 'why' },
    { name: 'state', cell: (r) => STATE[r.state] || r.state },
    { name: 'ends', cell: (r) => formatDt(r.dt_expires, 'datetime') },
    { name: 'openings', cell: (r) => (r.max_openings ? `${r.openings} of ${r.max_openings}` : String(r.openings)) },
    { name: 'last opened', cell: (r) => (r.dt_last_opened ? formatDt(r.dt_last_opened, 'datetime') : '') },
    { name: 'made by', cell: (r) => r.made_by },
    { name: 'cancel', cell: (r) => (r.state === 'active' || r.state === 'maker_inactive'
      ? <button type="button" disabled={busy} onClick={() => cancel(r)} aria-label={`Cancel the link for ${r.for}`}>Cancel</button> : '') },
  ];

  return (
    <div data-wc="share-panel">
      <p className="wc-console-hint">A private link opens this one document for someone without a login. Anyone who has the link can open it.</p>
      {error && <div className="wc-console-notice wc-console-notice-error" role="alert">{error}</div>}
      {held ? <p className="wc-console-hint" data-testid="share-held">{held}</p> : (
        <form onSubmit={(e) => { e.preventDefault(); void make(); }}>
          <label style={FIELD}>for <input className="db-input" value={who} maxLength={200} required placeholder="name or email" onChange={(e) => setWho(e.target.value)} /></label>
          <label style={FIELD}>why <input className="db-input" value={why} maxLength={500} required onChange={(e) => setWhy(e.target.value)} /></label>
          <label style={FIELD}>last day <input className="db-input" type="date" value={ends} min={days?.first} max={days?.last} required onChange={(e) => setEnds(e.target.value)} /></label>
          <label style={FIELD}>openings <input className="db-input" type="number" min={1} max={1000} value={limit} placeholder="no limit" style={{ width: 90 }} onChange={(e) => setLimit(e.target.value)} /></label>
          <button type="submit" className="db-section-header__action" disabled={busy}>Make link</button>
        </form>
      )}
      {made && (
        <div className="wc-console-notice wc-console-notice-ok" role="status">
          <div>Copy the link now. It is not shown again.</div>
          <input className="db-input" readOnly aria-label="private link" value={made.address} style={{ width: '100%' }} onFocus={(e) => e.target.select()} />
          <button type="button" className="db-section-header__action" onClick={() => void copy()}>{copied ? 'Copied' : 'Copy link'}</button>
          {made.note && <div>{made.note}</div>}
        </div>
      )}
      {rows.length === 0 ? <p className="wc-console-hint">No links yet.</p>
        : <DataGrid records={rows} columns={columns.map((c) => c.name)} richColumns={columns} />}
    </div>
  );
};

export default SharePanel;
