/**
 * SendPeriodToAccounting — a closed period's GL entries, sent to the accountant once (Bill, 2026-12-20, Q438).
 *
 * On Close the books. The period is a close, not a month. "Send" (_manage send_period) takes the entries
 * never sent before and downloads their file; a send made before can be downloaded again, with the same
 * entries. Every figure is the server's. Accounting, an admin or a superuser only.
 */
import React, { useEffect, useState } from 'react';
import apiClient from '@/api/axios';
import { manageAction, refusedFrom } from '@/api/wcapi';
import { formatCurrency } from '@/utils/stringUtils';
import { formatDt } from '@/utils/fieldFormatters';

const FILE_URL = '/wcapi/reports/gl-export/';

export interface Send {
  id: number; dt_created: number; start_date: string | null; end_date: string; division: string;
  entries: number; total_debits: number; total_credits: number; sent_by: string;
  downloads: { by: string; dt: number; format: string }[];
}
export interface SentClose {
  id: number; status: string; start_date: string | null; end_date: string;
  sends: Send[]; unsent: { entries: number; total_debits: number; total_credits: number } | null;
  reconciled: { by: string; dt: number } | null;
}

/** The close to send next: the oldest that still has entries to send, else the latest. `closes` is latest first. */
export function nextToSend(closes: SentClose[]): SentClose | undefined {
  const standing = closes.filter((c) => c.status === 'active');
  return [...standing].reverse().find((c) => c.unsent?.entries) ?? standing[0];
}

/** The file name the server gave (Content-Disposition). */
export const fileNameOf = (disposition: string | undefined): string =>
  /filename="?([^";]+)"?/i.exec(disposition || '')?.[1] ?? 'gl_journal';

/** The server's own words: a file request answers an error as a blob too. */
async function saidBy(e: any, fallback: string): Promise<string> {
  const data = e?.response?.data;
  if (data instanceof Blob) {
    try { return JSON.parse(await data.text()).message || fallback; } catch { return fallback; }
  }
  return refusedFrom(e, fallback).message;
}

const amounts = (t: { entries: number; total_debits: number; total_credits: number }) =>
  `${t.entries} ${t.entries === 1 ? 'entry' : 'entries'}, debits ${formatCurrency(t.total_debits)}, credits ${formatCurrency(t.total_credits)}`;

interface Props { closes: SentClose[]; maySend: boolean; dayLabel: (day: string | null) => string; onChanged: () => Promise<void> }

const SendPeriodToAccounting: React.FC<Props> = ({ closes, maySend, dayLabel, onChanged }) => {
  const [chosen, setChosen] = useState<number | null>(null);
  const [formats, setFormats] = useState<string[]>([]);
  const [format, setFormat] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const standing = closes.filter((c) => c.status === 'active');
  const close = standing.find((c) => c.id === chosen) ?? nextToSend(closes);

  // The formats are the server's list (gl_export.REPORT_NAME_MAP): asked, not copied here.
  useEffect(() => {
    if (!maySend) return;
    apiClient.get(FILE_URL).catch((e: any) => {
      const available: string[] = e?.response?.data?.error?.available || [];
      setFormats(available);
      setFormat((f) => f || available[0] || '');
      if (!available.length) setError(refusedFrom(e, 'The export formats did not load').message);
    });
  }, [maySend]);

  const act = async (work: () => Promise<unknown>, failed: string) => {
    setBusy(true); setError('');
    try { await work(); } catch (e) { setError(await saidBy(e, failed)); }
    // What was sent or taken shows even when a later step failed: the list is read again either way.
    try { await onChanged(); } finally { setBusy(false); }
  };
  const download = async (id: number) => {
    const res = await apiClient.get(FILE_URL, { params: { report: format, send: id }, responseType: 'blob' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(res.data as Blob);
    a.download = fileNameOf(res.headers?.['content-disposition']);
    a.click();
    URL.revokeObjectURL(a.href);
  };

  if (!close) return <p className="pc-muted" data-wc="send-period">Close a period, then send it to accounting here.</p>;
  const unsent = close.unsent?.entries ?? 0;
  return (
    <section className="pc-send" data-wc="send-period">
      <div className="pc-head">
        <h3>Send to accounting</h3>
        <label>Period{' '}
          <select className="pc-date" value={close.id} onChange={(e) => { setChosen(Number(e.target.value)); setError(''); }} data-wc="send-close">
            {standing.map((c) => (
              <option key={c.id} value={c.id}>{dayLabel(c.start_date) || 'The first entry'} through {dayLabel(c.end_date)}{c.unsent?.entries ? '' : ', sent'}</option>
            ))}
          </select></label>
        {maySend && (
          <>
            <label>Format{' '}
              <select className="pc-date" value={format} onChange={(e) => setFormat(e.target.value)} disabled={!formats.length}>
                {formats.map((f) => <option key={f} value={f}>{f.replace('GL Export — ', '')}</option>)}
              </select></label>
            <button className="pc-btn pc-btn--main" disabled={busy || !unsent || !format}
                    onClick={() => act(async () => {
                      const send = await manageAction('send_period', { close_id: close.id }) as Send;
                      await download(send.id);
                    }, 'The send did not finish. Look below: if it is listed, download it again.')}>
              {close.sends.length ? 'Send the rest' : 'Send and download'}
            </button>
          </>
        )}
      </div>
      {error && <p className="pc-note pc-note--bad" role="alert">{error}</p>}
      <p>{unsent ? `Not sent yet: ${amounts(close.unsent!)}.`
        : close.sends.length ? 'Every entry of this period was sent.' : 'This period has no entries.'}</p>
      {close.sends.map((s) => (
        <div key={s.id} className="pc-sent" data-wc="sent">
          <span>Sent {formatDt(s.dt_created, 'datetime', 'dt_created')} by {s.sent_by}: {amounts(s)}
            {s.division ? `, division ${s.division}` : ''}. Downloaded {s.downloads.length} {s.downloads.length === 1 ? 'time' : 'times'}
            {s.downloads.length ? `, last by ${s.downloads[s.downloads.length - 1].by}` : ''}.</span>
          {maySend && <button className="pc-btn" disabled={busy || !format}
                              title="The same entries as before. Accounting already has them, unless the file was lost."
                              onClick={() => act(() => download(s.id), 'The download failed')}>Download again</button>}
        </div>
      ))}
      <div className="pc-sent">
        <span>{close.reconciled ? `Agrees with accounting: ${close.reconciled.by}, ${formatDt(close.reconciled.dt, 'datetime', 'dt')}.`
          : 'Nobody has said yet that accounting agrees with this period.'}</span>
        {maySend && <button className="pc-btn" disabled={busy}
                            onClick={() => act(() => manageAction('reconcile_period', { close_id: close.id, reconciled: !close.reconciled }), 'That did not save')}>
          {close.reconciled ? 'Take that back' : 'It agrees'}</button>}
      </div>
    </section>
  );
};

export default SendPeriodToAccounting;
