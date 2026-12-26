/**
 * CarrierKeysDialog — a company enters its own keys for a carrier (UPS, FedEx, USPS, DHL) on that
 * carrier's Connection. The server says which keys the carrier takes and which are set
 * (connection~keys); it never sends a value back. A box left empty keeps the key as it is.
 *
 * LastChecked: 2026-12-26 | WhereUsed: WorkflowSelect (connection Carrier keys) | WhoCreated: Claude
 */
import React, { useEffect, useState } from 'react';

export interface CarrierKey { name: string; label: string; needed: boolean; set: boolean }
export interface CarrierKeys { keys: CarrierKey[]; developer_portal: string; status: string }

/** Only the boxes with something typed in them; null when there is nothing to send. */
export const typedKeys = (typed: Record<string, string>): Record<string, string> | null => {
  const sent = Object.entries(typed).map(([k, v]) => [k, v.trim()]).filter(([, v]) => v);
  return sent.length ? Object.fromEntries(sent) : null;
};

interface Props {
  busy?: boolean;
  load: () => Promise<CarrierKeys>;
  onCancel: () => void;
  onKeep: (keys: Record<string, string>) => void;
}

const CarrierKeysDialog: React.FC<Props> = ({ busy, load, onCancel, onKeep }) => {
  const [found, setFound] = useState<CarrierKeys | null>(null);
  const [problem, setProblem] = useState('');
  const [typed, setTyped] = useState<Record<string, string>>({});
  useEffect(() => {
    let open = true;
    load().then((k) => open && setFound(k))
      .catch((e) => open && setProblem(e?.response?.data?.message || 'The keys could not be read.'));
    return () => { open = false; };
  // Read once, when the dialog opens.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const ready = typedKeys(typed);
  return (
    <div role="dialog" aria-modal="true" aria-label="Carrier keys" data-wc="carrier-keys"
      style={{ position: 'fixed', inset: 0, background: 'rgba(15,23,42,0.35)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000 }}>
      <div style={{ background: 'var(--db-surface, #fff)', color: 'var(--db-text, #212529)', border: '1px solid var(--db-border, #dee2e6)', borderRadius: 6, padding: 16, minWidth: 380, maxWidth: 480 }}>
        <div style={{ fontWeight: 600, marginBottom: 8 }}>Carrier keys</div>
        {problem && <p role="alert">{problem}</p>}
        {!found && !problem && <p>Reading…</p>}
        {found && !found.keys.length && <p>This carrier takes no keys.</p>}
        {found && found.keys.length > 0 && (
          <>
            <p style={{ margin: '0 0 8px' }}>
              Your own keys{found.developer_portal && <> from <a href={found.developer_portal} target="_blank" rel="noopener noreferrer">{found.developer_portal} ↗</a></>}.
              They are kept on the server and never shown again. Leave a box empty to keep what is set.
            </p>
            {found.keys.map((k) => (
              <label key={k.name} style={{ display: 'block', marginBottom: 8 }}>
                {k.label} <small>({k.set ? 'set' : k.needed ? 'needed' : 'optional'})</small>
                <input type="password" autoComplete="new-password" value={typed[k.name] || ''} style={{ width: '100%' }}
                  data-wc-field={k.name} onChange={(e) => setTyped({ ...typed, [k.name]: e.target.value })} />
              </label>
            ))}
          </>
        )}
        <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 8 }}>
          <button type="button" onClick={onCancel}>{found && !found.keys.length ? 'Close' : 'Cancel'}</button>
          {found && found.keys.length > 0 && (
            <button type="button" disabled={!ready || busy} onClick={() => ready && onKeep(ready)} data-wc="keep-carrier-keys">Keep keys</button>
          )}
        </div>
      </div>
    </div>
  );
};

export default CarrierKeysDialog;
