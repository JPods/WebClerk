/* LastChecked: 2026-12-10 | WhereUsed: HeaderRenderer | WhoCreated: Bill+Claude */
/**
 * PartyContacts — the document's customer's (or vendor's) own contacts, each one a click away
 * from being the document's contact, bill-to or ship-to (Bill, 2026-12-10: "an easy way in org
 * and transaction records to easily change between already existing contacts primary, bill_to,
 * and ship_to"). Nothing is copied here: the form saves the signal
 * `_party_from: {role, model: 'contact', id}` and reloads; the server fills the block
 * (transactions/services/party_fill.py take_party_from). Server is truth.
 */
import React, { useEffect, useState } from 'react';
import { getRecord } from '@/api/wcapi';

export type PartyRole = 'contact' | 'bill_to' | 'ship_to';
const LABEL: Record<PartyRole, string> = { contact: 'contact', bill_to: 'bill-to', ship_to: 'ship-to' };

interface Props {
  /** customer or vendor: whose contacts are listed. */
  party: 'customer' | 'vendor';
  orgId: number;
  /** The document, to mark who holds each role now. */
  data: any;
  roles: PartyRole[];
  onPick: (role: PartyRole, model: 'contact', id: number) => void;
}

const PartyContacts: React.FC<Props> = ({ party, orgId, data, roles, onPick }) => {
  const [open, setOpen] = useState(false);
  const [contacts, setContacts] = useState<{ id: number; name: string }[] | null>(null);
  const [failed, setFailed] = useState('');

  useEffect(() => {
    if (!open) return;
    let stale = false;
    setContacts(null); setFailed('');
    getRecord(party, orgId)
      .then((res: any) => { if (!stale) setContacts(((res?.record || res)?.refs?.links?.contact) || []); })
      .catch((err: any) => { if (!stale) setFailed(err?.response?.data?.message || err?.message || String(err)); });
    return () => { stale = true; };
  }, [open, party, orgId]);

  const holds = (role: PartyRole): number | undefined =>
    role === 'contact' ? (typeof data?.contact === 'object' ? data?.contact?.id : data?.contact) ?? data?.contact_id
                       : data?.addresses?.[role]?.contact_id;

  return (
    <span className="relative" data-wc="party-contacts">
      <button type="button" data-wc="party-contacts-open"
        className="db-font-xs text-slate-400 hover:text-blue-600 px-1 py-0.5 rounded hover:bg-blue-50"
        title={`Choose among this ${party}'s contacts`} onClick={() => setOpen((o) => !o)}>contacts ▾</button>
      {open && (
        <>
          <div className="fixed inset-0 z-40" onMouseDown={() => setOpen(false)} />
          <div className="absolute top-6 left-0 w-96 rounded shadow-lg z-50 max-h-60 overflow-y-auto font-normal"
            style={{ background: 'var(--db-surface, #fff)', border: '1px solid var(--db-border, #dee2e6)' }}>
            {failed && <div className="px-3 py-2 db-font-sm" style={{ color: 'var(--db-danger, #dc3545)' }}>{failed}</div>}
            {!failed && contacts === null && <div className="px-3 py-2 db-font-sm" style={{ color: 'var(--db-text-muted)' }}>reading…</div>}
            {contacts?.length === 0 && (
              <div className="px-3 py-2 db-font-sm" style={{ color: 'var(--db-text-muted)' }}>
                This {party} has no contacts yet: add one in its Contacts panel.
              </div>
            )}
            {(contacts || []).map((c) => (
              <div key={c.id} className="flex items-center gap-2 px-3 py-1.5 db-font-sm"
                style={{ borderBottom: '1px solid var(--db-border-light, #e9ecef)' }}>
                <span className="flex-1 truncate" style={{ color: 'var(--db-text)' }}>{c.name}</span>
                {roles.map((role) => {
                  const is = holds(role) === c.id;
                  return (
                    <button key={role} type="button" data-wc={`party-contacts-${role}`} disabled={is}
                      className="db-font-xs px-1.5 py-0.5 rounded border"
                      style={{ borderColor: 'var(--db-border, #dee2e6)', fontWeight: is ? 700 : 400,
                               color: is ? 'var(--db-accent, #0d6efd)' : 'var(--db-text-muted)' }}
                      title={is ? `The document's ${LABEL[role]} now` : `Make ${c.name} the ${LABEL[role]}`}
                      onClick={() => { onPick(role, 'contact', c.id); setOpen(false); }}>{LABEL[role]}</button>
                  );
                })}
              </div>
            ))}
          </div>
        </>
      )}
    </span>
  );
};

export default PartyContacts;
