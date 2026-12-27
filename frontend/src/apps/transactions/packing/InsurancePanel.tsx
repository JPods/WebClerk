/* LastChecked: 2026-12-27 | WhereUsed: panelRegistry "insurance" (a package's detail) | WhoCreated: Claude */
/**
 * InsurancePanel — what a package is insured for, its premium and its claim, entered when they are known
 * (open, closed or shipped). Save sends what changed to package~insure, which decides; a plain save of a
 * package writes none of it.
 */
import { useState } from 'react';
import { refusedFrom } from '@/api/wcapi';
import { callCommand } from '@/components/common/WorkflowSelect';
import './packing.css';

const TERMS = ['insured_value', 'provider', 'policy'] as const;
const CLAIM = ['number', 'dt_filed', 'state', 'amount'] as const;
const NUMBERS = ['insured_value', 'premium', 'amount'];
type Entry = Record<string, string | boolean>;

const two = (n: number) => String(n).padStart(2, '0');
const dayOf = (ms?: number | null) => {
  if (!ms) return '';
  const d = new Date(ms);
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
};
/** A date alone is that day at 23:59, local time. */
const msOf = (day: string) => (day ? new Date(`${day}T23:59:00`).getTime() : 0);

/** The record's insurance and premium as the form holds them. */
export const entryOf = (record: any): Entry => {
  const held = record?.insurance || {};
  const claim = held.claim || {};
  return {
    insured: !!held.insured, insured_value: held.insured_value ? String(held.insured_value) : '',
    provider: held.provider || '', policy: held.policy || '',
    premium: record?.costs?.insurance ? String(record.costs.insurance) : '',
    number: claim.number || '', dt_filed: dayOf(claim.dt_filed), state: claim.state || '', amount: claim.amount ? String(claim.amount) : '',
  };
};

/** What package~insure is sent: only what differs. A value typed says the package is insured. */
export const changesOf = (was: Entry, now: Entry): Record<string, unknown> => {
  const value = (key: string) => (NUMBERS.includes(key) ? Number(now[key]) || 0 : key === 'dt_filed' ? msOf(String(now[key])) : now[key]);
  const changed = (keys: readonly string[]) => Object.fromEntries(keys.filter((k) => now[k] !== was[k]).map((k) => [k, value(k)]));
  const sent = changed(['insured', ...TERMS, 'premium']);
  if (sent.insured_value && !now.insured) sent.insured = true;
  const claim = changed(CLAIM);
  return Object.keys(claim).length ? { ...sent, claim } : sent;
};

const InsurancePanel: React.FC<{ record: any; onSaved: () => void }> = ({ record, onSaved }) => {
  const was = entryOf(record);
  const [now, setNow] = useState<Entry>(was);
  const [said, setSaid] = useState<{ text: string; refused?: boolean }>({ text: '' });
  const [busy, setBusy] = useState(false);
  const body = changesOf(was, now);

  const save = async () => {
    setBusy(true);
    try {
      await callCommand('package', record.id, 'insure', body);
      setSaid({ text: 'Saved.' });
      onSaved();
    } catch (e) {
      setSaid({ text: refusedFrom(e).message, refused: true });
    } finally {
      setBusy(false);
    }
  };
  const field = (key: string) => (
    <label key={key}>{key}{' '}
      <input className="wc-pack-tracking" data-wc-field={key} disabled={busy} value={String(now[key])} min={0} step="any"
        type={NUMBERS.includes(key) ? 'number' : key === 'dt_filed' ? 'date' : 'text'}
        onChange={(e) => setNow({ ...now, [key]: e.target.value })} /></label>
  );
  return (
    <form className="wc-pack" data-wc="package-insurance" onSubmit={(e) => { e.preventDefault(); save(); }}>
      <div className="wc-pack-row">
        <label><input type="checkbox" data-wc-field="insured" disabled={busy} checked={!!now.insured}
          onChange={(e) => setNow({ ...now, insured: e.target.checked })} />{' '}insured</label>
        {[...TERMS, 'premium'].map(field)}
      </div>
      <div className="wc-pack-row"><strong>claim</strong>{CLAIM.map(field)}</div>
      <div className="wc-pack-row">
        <button type="submit" className="is-main" disabled={busy || !Object.keys(body).length}>Save</button>
        <span role="status" className={`wc-pack-said${said.refused ? ' is-refused' : ''}`}>{said.text}</span>
      </div>
    </form>
  );
};

export default InsurancePanel;
