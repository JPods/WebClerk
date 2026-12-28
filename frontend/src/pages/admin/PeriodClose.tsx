/**
 * PeriodClose — close the books through a date (Bill, 2026-12-20: "In JPods construction companies
 * their accounting period is 1 week").
 *
 * /period-close. Everything comes from get_period_status for the chosen end date: what is not applied,
 * what is not journalized, the GL balance, the summary and the closes so far. The server does the math
 * and suggests the date. Warnings never stop a close ("We coach, not police"): the button reads "Close
 * anyway". A GL out of balance is an error, shown as one. Who may close is the server's answer too.
 */
import HeldCounts, { type HeldCount } from '@/components/common/HeldCounts';
import ValueLabel from '@/components/common/ValueLabel';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { manageAction, refusedFrom } from '@/api/wcapi';
import { DbColumns, type DbColumnDef } from '@/apps/common/components/panels/DbColumns';
import { formatCurrency } from '@/utils/stringUtils';
import { formatDt } from '@/utils/fieldFormatters';
import SendPeriodToAccounting, { type SentClose } from './SendPeriodToAccounting';
import './PeriodClose.css';

interface CashRow { id: number; ida: string; dt_created: number; method: string; amount: number; available: number }
interface Party { model: string; id: number | null; name: string; count: number; total: number; cash: CashRow[] }
interface Side { count: number; total: number; parties: Party[] }
interface Unposted { model: string; id: number; ida: string; dt_created: number; status: string; party: string; total: number | null }
interface Gl {
  balanced: boolean; total_debits: number; total_credits: number; difference: number;
  out_of_balance: { ida: string; source_model: string; source_id: number; difference: number }[];
}
interface Refunds { count: number; amount: number }
interface Summary {
  total_sales: number; invoice_count: number; total_purchases: number; purchase_count: number;
  total_cash_entries: number; cash_count: number; refunds: { credit_memo: Refunds; expense: Refunds };
}
interface Close extends SentClose {
  name: string; dt_created: number;
  closed_by: string | null; gl: Gl | null; summary: Summary | null;
  reopened: { reason: string; by: string; dt: number } | null;
}
export interface PeriodStatus {
  suggested: { end_date: string; usual_end: string; length: 'week' | 'month'; today: string };
  period: { start_date: string | null; end_date: string; closes_again: number | null };
  gl: Gl; summary: Summary; unapplied_cash: { receivables: Side; payables: Side };
  /** held: what a status keeps out of the GL, by model and status; its sentences are among the warnings. */
  not_journalized: { count: number; documents: Unposted[]; held?: { model: string; status: string; count: number }[] };
  held_counts?: HeldCount[];
  warnings: string[]; closed_through: string | null; reopen_warning: string; may_close: boolean; closes: Close[];
}
export type UnappliedRow = CashRow & { party: string };

/** A calendar day in the reader's format. The day is the company's, so no time zone moves it. */
export function dayLabel(day: string | null | undefined): string {
  if (!day) return '';
  const [y, m, d] = day.split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

/** A side's cash, one row each, under its customer or vendor. */
export const unappliedRows = (side: Side): UnappliedRow[] =>
  side.parties.flatMap((p) => p.cash.map((c) => ({ ...c, party: `${p.name} (${p.count}, ${formatCurrency(p.total)})` })));

/** What the close button says. */
export const closeLabel = (s: PeriodStatus): string =>
  `${s.period.closes_again ? 'Close again' : 'Close'}${s.warnings.length ? ' anyway' : ''}`;

const record = (model: string, id: number, ida: string) => <Link to={`/${model}/${id}`}>{ida || id}</Link>;
const money = (n: number | null | undefined) => (n == null ? '' : formatCurrency(n));

const CASH_COLUMNS: DbColumnDef<UnappliedRow>[] = [
  { key: 'ida', label: 'ida', render: (r) => record('cash', r.id, r.ida) },
  { key: 'dt_created', label: 'dt_created', render: (r) => formatDt(r.dt_created, 'date', 'dt_created') },
  { key: 'method', label: 'method', render: (r) => <ValueLabel model="cash" field="method" value={r.method} /> },
  { key: 'amount', label: 'amount', align: 'right', render: (r) => money(r.amount) },
  { key: 'available', label: 'available', align: 'right', render: (r) => money(r.available) },
];
const UNPOSTED_COLUMNS: DbColumnDef<Unposted>[] = [
  { key: 'ida', label: 'ida', render: (r) => record(r.model, r.id, r.ida) },
  { key: 'party', label: 'company', render: (r) => r.party },
  { key: 'dt_created', label: 'dt_created', render: (r) => formatDt(r.dt_created, 'date', 'dt_created') },
  { key: 'status', label: 'status', render: (r) => <ValueLabel model={r.model} field="status" value={r.status} /> },
  { key: 'total', label: 'total', align: 'right', render: (r) => money(r.total) },
];
const refunds = (r: Refunds | undefined) => (r ? `${r.count} (${money(r.amount)})` : '');
const CLOSE_COLUMNS: DbColumnDef<Close>[] = [
  { key: 'end_date', label: 'end_date', render: (c) => <Link to={`/document/${c.id}`}>{dayLabel(c.end_date)}</Link> },
  { key: 'status', label: 'status', render: (c) => c.status },
  { key: 'dt_created', label: 'dt_created', render: (c) => formatDt(c.dt_created, 'datetime', 'dt_created') },
  { key: 'closed_by', label: 'closed_by', render: (c) => c.closed_by ?? '' },
  { key: 'sent', label: 'sent', align: 'right', render: (c) => c.sends.reduce((n, s) => n + s.entries, 0) || '' },
  { key: 'reopened', label: 'reopened', render: (c) => (c.reopened
    ? `${c.reopened.reason} (${c.reopened.by}, ${formatDt(c.reopened.dt, 'datetime', 'dt')})` : '') },
  { key: 'debits', label: 'debits', align: 'right', render: (c) => money(c.gl?.total_debits) },
  { key: 'sales', label: 'sales', align: 'right', render: (c) => money(c.summary?.total_sales) },
  { key: 'refund', label: 'refunds, credit memo', align: 'right', render: (c) => refunds(c.summary?.refunds?.credit_memo) },
  { key: 'refund_expense', label: 'refunds, nothing returned', align: 'right', render: (c) => refunds(c.summary?.refunds?.expense) },
];

const PeriodClose: React.FC = () => {
  const navigate = useNavigate();
  const [status, setStatus] = useState<PeriodStatus | null>(null);
  const [endDate, setEndDate] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState('');
  const [reason, setReason] = useState<string | null>(null);      // null: nobody is reopening
  const asked = useRef(0);

  /** Read the status for a day ('' = the server's suggestion). Only the latest answer is shown. */
  const load = useCallback(async (day: string) => {
    const mine = ++asked.current;
    setError('');
    try {
      const found = await manageAction('get_period_status', day ? { end_date: day } : {}) as PeriodStatus;
      if (mine !== asked.current) return;
      setStatus(found);
      setEndDate(found.period.end_date);
    } catch (e) {
      if (mine !== asked.current) return;
      setStatus((was) => (day ? was : null));
      setError(refusedFrom(e, 'The period did not load').message);
    }
  }, []);
  useEffect(() => { load(''); }, [load]);

  const choose = (day: string) => { setEndDate(day); setDone(''); if (day) load(day); };
  const shown = status && status.period.end_date === endDate ? status : null;

  const close = async () => {
    if (!shown) return;
    setBusy(true); setError(''); setDone('');
    try {
      // Proceed only past warnings this person was shown; a new one since then is asked about.
      await manageAction('close_period', { end_date: endDate, proceed: shown.warnings.length > 0 });
      setDone(`The books are closed through ${dayLabel(endDate)}. An entry that belongs on or before that day is dated the day after.`);
      await load('');
    } catch (e) {
      const refused = refusedFrom(e, 'The close failed. Nothing is closed.');
      await load(endDate);
      setError(refused.code === 'confirm_close' ? 'Something changed since you opened this. Read the notes below, then close.' : refused.message);
    } finally { setBusy(false); }
  };

  const reopen = async () => {
    if (!status || !reason?.trim()) return;
    setBusy(true); setError(''); setDone('');
    const was = status.closed_through;
    try {
      // As with closing: proceed only past the warning this person was shown.
      await manageAction('reopen_period', { reason: reason.trim(), proceed: !!status.reopen_warning });
      setReason(null);
      setDone(`The period through ${dayLabel(was)} is open again.`);
      await load('');
    } catch (e) {
      const refused = refusedFrom(e, 'The period was not reopened.');
      await load('');
      setError(refused.code === 'confirm_reopen' ? 'Something changed since you opened this. Read the note, then reopen.' : refused.message);
    } finally { setBusy(false); }
  };

  const sides = useMemo(() => (shown ? (['receivables', 'payables'] as const)
    .map((name) => ({ name, side: shown.unapplied_cash[name], rows: unappliedRows(shown.unapplied_cash[name]) })) : []), [shown]);
  const open = (model: string, id: number) => navigate(`/${model}/${id}`);

  return (
    <div className="pc-root" data-wc="period-close">
      <div className="pc-head">
        <h2>Close the books</h2>
        {status && <span className="pc-muted">{status.closed_through ? `Closed through ${dayLabel(status.closed_through)}` : 'Nothing is closed yet'}</span>}
        {status?.closed_through && status.may_close && reason === null && (
          <button className="pc-btn" disabled={busy} onClick={() => setReason('')} title="Takes back the last close only">Reopen</button>)}
        <label title="The last day of the period, in the company's time zone">Close through{' '}
          <input className="pc-date" type="date" value={endDate} max={status?.suggested.today} data-wc="period-end"
                 onChange={(e) => choose(e.target.value)} /></label>
        {status && <span className="pc-muted">The usual {status.suggested.length} ends {dayLabel(status.suggested.usual_end)}</span>}
        <button className="pc-btn pc-btn--main" onClick={close} disabled={busy || !shown || !shown.gl.balanced || !shown.may_close}
                title={shown && !shown.may_close ? 'Accounting, an admin or a superuser closes the books' : undefined}>
          {busy ? 'Closing…' : shown ? closeLabel(shown) : 'Close'}
        </button>
      </div>
      {reason !== null && status?.closed_through && (
        <form className="pc-note pc-note--warn pc-reopen" data-wc="reopen" onSubmit={(e) => { e.preventDefault(); reopen(); }}>
          {status.reopen_warning && <p>{status.reopen_warning}</p>}
          <label>Why reopen the period through {dayLabel(status.closed_through)}?{' '}
            <input className="pc-date pc-reason" value={reason} autoFocus onChange={(e) => setReason(e.target.value)} data-wc="reopen-reason" /></label>
          <button type="submit" className="pc-btn pc-btn--main" disabled={busy || !reason.trim()}>{status.reopen_warning ? 'Reopen anyway' : 'Reopen the period'}</button>
          <button type="button" className="pc-btn" disabled={busy} onClick={() => setReason(null)}>Cancel</button>
        </form>
      )}
      {error && <p className="pc-note pc-note--bad" role="alert">{error}</p>}
      {done && <p className="pc-note pc-note--good" role="status">{done}</p>}
      {shown && (
        <>
          {!shown.may_close && <p className="pc-note pc-note--warn">You can read this. Accounting, an admin or a superuser closes the books.</p>}
          <HeldCounts counts={shown.held_counts} />
          {shown.warnings.map((w) => <p key={w} className="pc-note pc-note--warn">{w}</p>)}
          {!shown.gl.balanced && (
            <div className="pc-note pc-note--bad" role="alert">
              The GL does not balance, so this period cannot close: debits {money(shown.gl.total_debits)}, credits{' '}
              {money(shown.gl.total_credits)}, difference {money(shown.gl.difference)}. Correct these entries:
              {shown.gl.out_of_balance.map((o) => (
                <div key={`${o.ida}-${o.source_model}-${o.source_id}`}>{o.ida}: {money(o.difference)}, {o.source_model} {o.source_id}</div>
              ))}
            </div>
          )}
          <dl className="pc-facts">
            <dt>Period</dt>
            <dd>{dayLabel(shown.period.start_date) || 'The first entry'} through {dayLabel(shown.period.end_date)}
              {shown.period.closes_again ? '. This period is closed; closing it again replaces its record.' : ''}</dd>
            <dt>GL</dt>
            <dd>Debits {money(shown.gl.total_debits)} {shown.gl.balanced ? '=' : '≠'} Credits {money(shown.gl.total_credits)}</dd>
            <dt>Sales</dt><dd>{shown.summary.invoice_count} ({money(shown.summary.total_sales)})</dd>
            <dt>Cash</dt><dd>{shown.summary.cash_count} ({money(shown.summary.total_cash_entries)})</dd>
            <dt>Refunds against a credit memo</dt><dd>{refunds(shown.summary.refunds.credit_memo)}</dd>
            <dt>Refunds, nothing returned</dt><dd>{refunds(shown.summary.refunds.expense)}</dd>
          </dl>
          {sides.map(({ name, side, rows }) => (
            <div key={name} className="pc-list" data-wc={`unapplied-${name}`}>
              <DbColumns<UnappliedRow> storageKey={`period-close:${name}`} sectionLabel={`Unapplied cash, ${name}: ${money(side.total)}`}
                columns={CASH_COLUMNS} data={rows} rowKey={(r) => r.id} groupBy={(r) => r.party} collapsible compact
                emptyMessage="All applied" onOpenRow={(r) => open('cash', r.id)} />
            </div>
          ))}
          <div className="pc-list" data-wc="not-journalized">
            <DbColumns<Unposted> storageKey="period-close:unposted" sectionLabel="Not journalized"
              columns={UNPOSTED_COLUMNS} data={shown.not_journalized.documents} rowKey={(r) => `${r.model}-${r.id}`}
              groupBy={(r) => r.model} collapsible compact emptyMessage="Everything is in the GL" onOpenRow={(r) => open(r.model, r.id)}
              extraActions={<button className="pc-btn" onClick={() => navigate('/journalize/invoice')}>Journalize</button>} />
          </div>
        </>
      )}
      {status && <SendPeriodToAccounting closes={status.closes} maySend={status.may_close} dayLabel={dayLabel} onChanged={() => load(endDate)} />}
      {status && (
        <div className="pc-list" data-wc="closes">
          <DbColumns<Close> storageKey="period-close:closes" sectionLabel="Earlier closes" columns={CLOSE_COLUMNS}
            data={status.closes} rowKey={(c) => c.id} collapsible compact emptyMessage="None" onOpenRow={(c) => open('document', c.id)} />
        </div>
      )}
    </div>
  );
};

export default PeriodClose;
