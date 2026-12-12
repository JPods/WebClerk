/**
 * CommunicationCard — a floating card over the contact for the one phone, address or
 * domain the field shows.
 *
 * Bill, 2026-10-16: opening the Phone record in its own window lost the contact, so the
 * card floats beside the field. It shows one record only — the one the contact points to
 * (phone_id, …) — or a blank form when there is none; other records stay in the panels
 * below. It edits that record itself (one way to edit, so the record and the contact's
 * cache, refs.links.<kind>, cannot drift). A new record is made only on Save, so an
 * abandoned "+ add" leaves nothing.
 *
 * LastChecked: 2026-10-16 | WhereUsed: DbForm | WhoCreated: Bill+Claude
 */
import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useDispatch } from 'react-redux';
import { showToast } from '@/store/slices/toastSlice';
import { deleteRecord, saveRecord } from '@/api/wcapi';
import { makeIn } from '@/services/madeIn';
import { getModelDefinition } from '@/api/modelDefinition';
import { splitChoices, type CommunicationField } from '@/utils/communicationFields';

interface Props {
  comm: CommunicationField;
  /** The owning contact (its cache and pointer). */
  owner: Record<string, any>;
  anchor: DOMRect;
  /** Re-read the owner after a change here. */
  onChanged: () => Promise<void> | void;
  onClose: () => void;
}

const WIDTH = 360;

function errorText(err: any): string {
  const resp = err?.response?.data;
  const d = resp?.detail || resp?.message || resp?.error?.details || err?.message || String(err);
  return typeof d === 'string' ? d : JSON.stringify(d);
}

const CommunicationCard: React.FC<Props> = ({ comm, owner, anchor, onChanged, onClose }) => {
  const dispatch = useDispatch();
  const cardRef = useRef<HTMLDivElement>(null);
  const rows: Record<string, any>[] = owner?.refs?.links?.[comm.kind] || [];
  const primaryId: number | null = owner?.[comm.pointer] || null;
  const editing: number | 'new' = primaryId ?? 'new';
  // A new domain starts with the domain of the contact's email, gmail.com included: a guess to
  // keep or change, shown dashed until it is typed over (Bill, 2026-12-12). The server gives a
  // domain made in a contact the same start (DomainBehaviour).
  const emailDomain = comm.model === 'domain' && editing === 'new'
    ? (String(owner?.email || '').trim().toLowerCase().split('@')[1] || '') : '';
  const [values, setValues] = useState<Record<string, string>>(() => {
    const row = rows.find(r => r.id === primaryId);
    return Object.fromEntries(comm.inputs.map(i => [i.field,
      row ? row[i.cache || i.field] ?? ''
        : i.field === 'path' && emailDomain ? emailDomain
        : (rows.length === 0 && i.firstDefault ? i.firstDefault.join(',') : '')]));
  });
  const isGuess = (field: string) => field === 'path' && !!emailDomain && values.path === emailDomain;
  // The record's own lists and defaults, from its model definition (config.selectlists,
  // config.defaults.fields): a listed field is a dropdown, and a new record shows the default
  // the server will give it (Bill, 2026-12-11: "type does not have a select list").
  const [lists, setLists] = useState<Record<string, { value: string; label: string }[]>>({});
  useEffect(() => {
    let live = true;
    getModelDefinition(comm.model).then(def => {
      if (!live) return;
      const found: Record<string, { value: string; label: string }[]> = {};
      for (const inp of comm.inputs) {
        const opts = def?.config?.selectlists?.[inp.field];
        if (!inp.choices && Array.isArray(opts) && opts.length) {
          found[inp.field] = opts.map((o: any) => typeof o === 'object' && o !== null
            ? { value: String(o.value), label: String(o.label ?? o.value) } : { value: String(o), label: String(o) });
        }
      }
      setLists(found);
      if (editing === 'new') {
        const defaults = def?.config?.defaults?.fields || {};
        setValues(v => Object.fromEntries(Object.entries(v).map(([k, val]) =>
          [k, val === '' && typeof defaults[k] === 'string' ? defaults[k] : val])));
      }
    }).catch(() => undefined);
    return () => { live = false; };
  }, [comm, editing]);
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [confirmSignin, setConfirmSignin] = useState(false);
  const [original] = useState(values);
  // Bill, 2026-10-16: changing the address of a contact who has signed in warns first and
  // takes a second click. Their password stays; they sign in with the new address.
  const signinChange = comm.model === 'email' && editing !== 'new' && !!owner?.last_login
    && (values.email || '').trim().toLowerCase() !== (original.email || '').trim().toLowerCase();
  const [pos, setPos] = useState({ top: anchor.bottom + 4, left: anchor.left });

  // Keep the card on screen: below the field, or above it when there's no room.
  useLayoutEffect(() => {
    const h = cardRef.current?.offsetHeight || 0;
    const left = Math.max(8, Math.min(anchor.left, window.innerWidth - WIDTH - 8));
    const below = anchor.bottom + 4;
    const top = below + h > window.innerHeight - 8 ? Math.max(8, anchor.top - h - 4) : below;
    setPos({ top, left });
  }, [anchor]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const run = async (what: string, fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      await onChanged();
      onClose();
    } catch (err: any) {
      // Bill, 2026-10-16: an email another contact has opens that contact in another
      // browser window; this card stays open to abandon the entry or change it.
      const error = err?.response?.data?.error;
      const owner = error?.code === 'email_in_use' ? error?.details?.contact_id : null;
      if (owner) window.open(`/contact/${owner}`, `contact-${owner}`);
      dispatch(showToast({ message: owner ? errorText(err) : `${what} failed: ${errorText(err)}`, type: 'error' }));
    }
    setBusy(false);
  };

  const save = () => {
    const filled = Object.fromEntries(Object.entries(values).map(([k, v]) => [k, String(v).trim()]));
    for (const inp of comm.inputs) {
      if (inp.choices) filled[inp.field] = splitChoices(filled[inp.field]).filter(c => inp.choices!.includes(c)).join(',');
    }
    if (signinChange && !confirmSignin) { setConfirmSignin(true); return; }
    if (!comm.inputs.some(i => !i.choices && filled[i.field])) { dispatch(showToast({ message: `Enter a ${comm.label}`, type: 'error' })); return; }
    // A new record sends only what was entered: a blank would wipe the default it is born with.
    return run('Save', () => editing === 'new'
      ? makeIn(comm.model, { model: 'contact', id: owner.id },
          Object.fromEntries(Object.entries(filled).filter(([, v]) => v !== '')))
      : saveRecord(comm.model, { ...filled, id: editing }));
  };

  const remove = () => run('Delete', () => deleteRecord(comm.model, editing as number));

  const btn = 'px-2 py-0.5 rounded text-xs border border-[var(--db-border,#cbd5e1)] disabled:opacity-50';

  // Portal to <body>: a window frame's transform would otherwise offset position:fixed.
  return createPortal(
    <>
      {/* Click outside closes; nothing unsaved is kept. */}
      <div className="fixed inset-0 z-[999]" onMouseDown={onClose} />
      <div ref={cardRef} role="dialog" aria-label={comm.label}
        className="fixed z-[1000] rounded-lg shadow-xl border border-[var(--db-border,#dee2e6)] bg-[var(--db-surface,#fff)] dark:bg-slate-800 dark:border-slate-600 p-3 text-[var(--db-text,#212529)] dark:text-slate-200"
        style={{ top: pos.top, left: pos.left, width: WIDTH }} data-zone="db.detail.communication-card | CommunicationCard.tsx">
        <div className="flex items-center justify-between mb-2 text-xs font-bold">
          <span>{comm.label}</span>
          <button type="button" onClick={onClose} className="text-slate-400 hover:text-slate-600" aria-label="close">✕</button>
        </div>

        <div className="grid grid-cols-2 gap-2">
          {comm.inputs.map((inp, i) => inp.choices ? (
            <fieldset key={inp.field} className="col-span-2 text-[10px] text-[var(--db-text-muted,#6c757d)]">
              {inp.label}
              <div className="flex flex-wrap gap-x-3 gap-y-1 mt-0.5 text-xs text-[var(--db-text,#212529)] dark:text-slate-200">
                {inp.choices.map(c => {
                  const picked = splitChoices(values[inp.field]);
                  return (
                    <label key={c} className="inline-flex items-center gap-1">
                      <input type="checkbox" checked={picked.includes(c)} disabled={busy}
                        onChange={e => setValues(v => ({ ...v, [inp.field]: (e.target.checked
                          ? [...picked, c] : picked.filter(p => p !== c))
                          .filter(p => inp.choices!.includes(p))
                          .sort((x, y) => inp.choices!.indexOf(x) - inp.choices!.indexOf(y)).join(',') }))} />
                      {c}
                    </label>
                  );
                })}
                {splitChoices(values[inp.field]).filter(p => !inp.choices!.includes(p)).map(p => (
                  <span key={p} className="line-through text-[var(--db-text-muted,#6c757d)]"
                    title={`"${p}" is not a use; it is dropped when you save`}>{p}</span>
                ))}
              </div>
            </fieldset>
          ) : (
            <label key={inp.field} className={`text-[10px] text-[var(--db-text-muted,#6c757d)] ${inp.wide ? 'col-span-2' : ''}`}>
              {inp.label}
              {lists[inp.field] ? (
                <select value={values[inp.field] ?? ''} disabled={busy}
                  onChange={e => setValues(v => ({ ...v, [inp.field]: e.target.value }))}
                  className="block w-full mt-0.5 px-1.5 py-1 text-xs rounded border border-[var(--db-border,#cbd5e1)] bg-transparent text-[var(--db-text,#212529)] dark:text-slate-200">
                  <option value="" />
                  {/* A stored value that is not on the list stays shown until it is changed. */}
                  {values[inp.field] && !lists[inp.field].some(o => o.value === values[inp.field]) && (
                    <option value={values[inp.field]}>{values[inp.field]}</option>
                  )}
                  {lists[inp.field].map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
                </select>
              ) : (
                <input autoFocus={i === 0 || undefined} value={values[inp.field] ?? ''} disabled={busy}
                  onChange={e => setValues(v => ({ ...v, [inp.field]: e.target.value }))}
                  onKeyDown={e => { if (e.key === 'Enter') save(); }}
                  title={isGuess(inp.field) ? 'A guess from the email. Save to keep it, or type over it.' : undefined}
                  className={`block w-full mt-0.5 px-1.5 py-1 text-xs rounded border ${isGuess(inp.field) ? 'border-dashed' : ''} border-[var(--db-border,#cbd5e1)] bg-transparent text-[var(--db-text,#212529)] dark:text-slate-200`} />
              )}
            </label>
          ))}
        </div>
        {comm.preview && (
          <div className="mt-2 px-1.5 py-1 text-xs rounded bg-[var(--db-surface-alt,#f1f5f9)] dark:bg-slate-700 min-h-[1.5rem]" aria-live="polite">
            {comm.preview(values) || <span className="text-[var(--db-text-muted,#6c757d)]">full address</span>}
          </div>
        )}
        {signinChange && (
          <div role="alert" className="mt-2 px-1.5 py-1 text-xs rounded border border-amber-400 bg-amber-50 text-amber-900 dark:bg-amber-900/30 dark:text-amber-200">
            {[owner?.name_first, owner?.name_last].filter(Boolean).join(' ') || 'This contact'} signs in with{' '}
            <b>{original.email}</b>. After saving, they must sign in with <b>{(values.email || '').trim() || '(blank)'}</b>{' '}
            (same password).{confirmSignin ? ' Click again to confirm.' : ''}
          </div>
        )}
        <div className="flex items-center gap-2 mt-2">
          <button type="button" className={`${btn} bg-blue-600 text-white border-blue-600`} onClick={save} disabled={busy}>
            {editing === 'new' ? `Add ${comm.label}` : signinChange && confirmSignin ? 'Confirm sign-in change' : 'Save'}
          </button>
          <button type="button" className={btn} disabled={busy} onClick={onClose}>Cancel</button>
          {editing !== 'new' && (
            <button type="button" className={`${btn} ml-auto ${confirmDelete ? 'bg-red-600 text-white border-red-600' : 'text-red-600'}`}
              disabled={busy} onClick={() => (confirmDelete ? remove() : setConfirmDelete(true))}>
              {confirmDelete ? 'Confirm delete' : 'Delete'}
            </button>
          )}
        </div>
      </div>
    </>,
    document.body,
  );
};

export default CommunicationCard;
