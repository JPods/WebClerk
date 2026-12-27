/**
 * ConnectionKeysDialog — a company enters its own keys for a service (a carrier, card payments, the mail
 * login) on that service's Connection. The server says which keys it takes and which are set
 * (connection~keys). A box left empty keeps the key as it is.
 *
 * A superuser may also show one key (connection~reveal_key; the server decides, and logs it). The value is held
 * here only, for SHOWN_FOR_MS, and is gone when the time is up or the dialog closes.
 *
 * LastChecked: 2026-12-26 | WhereUsed: WorkflowSelect (connection Keys) | WhoCreated: Claude
 */
import React, { useEffect, useRef, useState } from 'react';
import './ConnectionKeysDialog.css';

export interface ConnectionKey { name: string; label: string; needed: boolean; set: boolean; enter: boolean }
export interface ConnectionKeys { keys: ConnectionKey[]; developer_portal: string; status: string }

export const SHOWN_FOR_MS = 30_000;

/** Only the boxes with something typed in them; null when there is nothing to send. */
export const typedKeys = (typed: Record<string, string>): Record<string, string> | null => {
  const sent = Object.entries(typed).map(([k, v]) => [k, v.trim()]).filter(([, v]) => v);
  return sent.length ? Object.fromEntries(sent) : null;
};

interface Props {
  busy?: boolean;
  load: () => Promise<ConnectionKeys>;
  onCancel: () => void;
  onKeep: (keys: Record<string, string>) => void;
  /** Given to a superuser only: asks the server for one key's value. */
  reveal?: (name: string) => Promise<{ key: string; value: string }>;
}

const said = (e: any, otherwise: string): string => e?.response?.data?.message || otherwise;

const ConnectionKeysDialog: React.FC<Props> = ({ busy, load, onCancel, onKeep, reveal }) => {
  const [found, setFound] = useState<ConnectionKeys | null>(null);
  const [problem, setProblem] = useState('');
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [shown, setShown] = useState<{ key: string; value: string } | null>(null);
  const open = useRef(true);
  const asked = useRef(0);
  useEffect(() => {
    open.current = true;
    load().then((k) => open.current && setFound(k))
      .catch((e) => open.current && setProblem(said(e, 'The keys could not be read.')));
    return () => { open.current = false; };
  // Read once, when the dialog opens.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (!shown) return undefined;
    const timer = setTimeout(() => setShown(null), SHOWN_FOR_MS);
    return () => clearTimeout(timer);
  }, [shown]);
  const show = (name: string) => {
    const mine = ++asked.current;            // only the last one asked for is shown
    const current = () => open.current && mine === asked.current;
    setProblem('');
    setShown(null);
    reveal?.(name).then((r) => current() && setShown({ key: r.key, value: r.value }))
      .catch((e) => current() && setProblem(said(e, 'The key could not be shown.')));
  };
  const hide = () => { asked.current += 1; setShown(null); };
  const ready = typedKeys(typed);
  const enters = !!found?.keys.some((k) => k.enter);
  return (
    <div className="ck-overlay" role="dialog" aria-modal="true" aria-label="Keys" data-wc="connection-keys">
      <div className="ck-dialog">
        <div className="ck-title">Keys</div>
        {problem && <p role="alert">{problem}</p>}
        {!found && !problem && <p>Reading…</p>}
        {found && !found.keys.length && <p>This Connection takes no keys.</p>}
        {enters && (
          <p className="ck-note">
            Your own keys{found?.developer_portal && <> from <a href={found.developer_portal} target="_blank" rel="noopener noreferrer">{found.developer_portal} ↗</a></>}.
            They are kept encrypted on the server. Leave a box empty to keep what is set. If the address or service of this
            Connection changes, its keys are removed and entered again.
          </p>
        )}
        {found?.keys.map((k) => (
          <div key={k.name} className="ck-key">
            <label htmlFor={`ck-${k.name}`}>{k.label} <small>({k.set ? 'set' : k.needed ? 'needed' : 'not set'})</small></label>
            {reveal && k.set && (shown?.key === k.name
              ? <button type="button" className="ck-reveal" onClick={hide}>Hide {k.label}</button>
              : <button type="button" className="ck-reveal" onClick={() => show(k.name)} data-wc="reveal-key"
                  title="Shown for 30 seconds. The Log records who saw it.">Show {k.label}</button>)}
            {shown?.key === k.name && <output className="ck-shown">{shown.value}</output>}
            {k.enter && (
              <input id={`ck-${k.name}`} type="password" autoComplete="new-password" value={typed[k.name] || ''}
                data-wc-field={k.name} onChange={(e) => setTyped({ ...typed, [k.name]: e.target.value })} />
            )}
          </div>
        ))}
        <div className="ck-actions">
          <button type="button" onClick={onCancel}>{enters ? 'Cancel' : 'Close'}</button>
          {enters && (
            <button type="button" disabled={!ready || busy} onClick={() => ready && onKeep(ready)} data-wc="keep-connection-keys">Keep keys</button>
          )}
        </div>
      </div>
    </div>
  );
};

export default ConnectionKeysDialog;
