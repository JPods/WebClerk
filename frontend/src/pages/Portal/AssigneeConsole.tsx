/**
 * AssigneeConsole — the landing page of a person a customer placed a unit with (Bill, 2026-12-01).
 *
 * "That contact can signin to see the status of their serial number(s) and any associated
 * actions." They see their units, open a claim on one, and read and add to a claim's public
 * record. The server decides all of it (access.PORTAL_ASSIGNEE_ACCESS, serial~claim,
 * action~comment); this page shows what it answers and its refusals as they are worded.
 *
 * LastChecked: 2026-12-01 | WhereUsed: PortalDashboard | WhoCreated: Claude
 */
import React, { useCallback, useEffect, useState } from 'react';
import apiClient from '@/api/axios';
import { getRecords, refusedFrom } from '../../api/wcapi';
import { formatDate } from '@/utils/stringUtils';
import PublicRecord from './PublicRecord';

type Rec = Record<string, any>;
const day = (v: unknown) => (v ? formatDate(typeof v === 'number' ? v : String(v)) : '');

const AssigneeConsole: React.FC = () => {
  const [units, setUnits] = useState<Rec[]>([]);
  const [claims, setClaims] = useState<Rec[]>([]);
  const [claiming, setClaiming] = useState<Rec | null>(null);
  const [notes, setNotes] = useState('');
  const [openId, setOpenId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; kind: 'error' | 'ok' } | null>(null);

  const load = useCallback(() => {
    Promise.all([getRecords('serial', { limit: 200, sort: 'serial_ida' }), getRecords('action', { limit: 200, sort: '-id' })])
      .then(([s, a]) => { setUnits(s?.results || []); setClaims(a?.results || []); })
      .catch((e) => setMessage({ text: refusedFrom(e, 'Could not load your units').message, kind: 'error' }));
  }, []);
  useEffect(() => { load(); }, [load]);

  const claim = async () => {
    if (!claiming) return;
    setBusy(true); setMessage(null);
    try {
      const res = await apiClient.post(`/wcapi/serial/${claiming.id}/claim/`, { notes: notes.trim() });
      const result = res.data?.data?.result;
      setMessage({ text: 'Claim opened. We will answer in its record below.', kind: 'ok' });
      setClaiming(null); setNotes('');
      setOpenId(result?.claim_id ?? null);
      load();
    } catch (e) {
      setMessage({ text: refusedFrom(e, 'The claim was not opened').message, kind: 'error' });
    } finally { setBusy(false); }
  };

  const opened = claims.find((c) => c.id === openId) || null;

  return (
    <div className="wc-console">
      {message && <div className={`wc-console-notice wc-console-notice-${message.kind}`} role="status">{message.text}</div>}

      <section className="wc-portal-section">
        <h3 className="wc-portal-section-title">Your units</h3>
        {units.length === 0 ? <p className="wc-portal-empty">No units are placed with you.</p> : (
          <table className="wc-portal-table">
            <thead><tr><th>Serial</th><th>Item</th><th>Status</th><th>Warranty</th><th></th></tr></thead>
            <tbody>{units.map((u) => (
              <tr key={u.id}>
                <td>{u.serial_ida}</td><td>{u.item_ida || u.description || ''}</td><td>{u.status || ''}</td>
                <td>{u.warranty?.dt_start ? `${day(u.warranty.dt_start)} to ${day(u.warranty.dt_end)}` : ''}</td>
                <td><button type="button" onClick={() => { setClaiming(u); setMessage(null); }}>Make a claim</button></td>
              </tr>))}</tbody>
          </table>
        )}
      </section>

      {claiming && (
        <section className="wc-portal-section wc-console-request">
          <h3 className="wc-portal-section-title">Claim on unit {claiming.serial_ida}</h3>
          <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={4} maxLength={900}
                    aria-label="What is wrong" placeholder="What is wrong with the unit?" />
          <button type="button" disabled={busy || !notes.trim()} onClick={claim}>{busy ? 'Opening…' : 'Open claim'}</button>
          <button type="button" onClick={() => setClaiming(null)}>Cancel</button>
        </section>
      )}

      <section className="wc-portal-section">
        <h3 className="wc-portal-section-title">Your claims</h3>
        {claims.length === 0 ? <p className="wc-portal-empty">No claims.</p> : (
          <table className="wc-portal-table">
            <thead><tr><th>Claim</th><th>Opened</th><th>Status</th><th className="wc-num">Entries</th><th></th></tr></thead>
            <tbody>{claims.map((c) => (
              <tr key={c.id}>
                <td>{c.action?.en || c.ida || c.id}</td><td>{day(c.dt_created)}</td><td>{c.status || 'open'}</td>
                <td className="wc-num">{Array.isArray(c.comments?.public) ? c.comments.public.length : 0}</td>
                <td><button type="button" onClick={() => setOpenId(openId === c.id ? null : c.id)}>{openId === c.id ? 'Close' : 'Open'}</button></td>
              </tr>))}</tbody>
          </table>
        )}
        {opened && (
          <>
            <h3 className="wc-portal-section-title">{opened.action?.en || `Claim ${opened.id}`}</h3>
            <PublicRecord action={opened} onAdded={load} />
          </>
        )}
      </section>
    </div>
  );
};

export default AssigneeConsole;
