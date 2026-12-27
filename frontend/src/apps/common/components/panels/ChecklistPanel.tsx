/**
 * ChecklistPanel — a record's questions on the shared list (LinkedRecordsPanel), with what a
 * checklist adds (Bill, 2026-12-26, Q695: "installation checklist and for signoff that actions
 * are completed"): "+ checklist" asks a set as a new round, each entry is answered where its
 * answer shows, and each round is signed off in its heading.
 *
 * The standard answers are a trail, not a fence: "other…" takes any words. Every write is a
 * command (backend/apps/docs/services/checklists.py); the browser sets no field.
 */
import React, { useCallback, useState } from 'react';
import { useDispatch } from 'react-redux';
import { apiClient } from '@/api/axios';
import { getRecords, recordPath, refusedFrom } from '@/api/wcapi';
import { usePermissions } from '@/context/PermissionsContext';
import { showToast } from '@/store/slices/toastSlice';
import { windowChannel } from '@/utils/windowChannel';
import { LinkedRecordsPanel } from './LinkedRecordsPanel';
import type { DbColumnDef } from './DbColumns';
import './ChecklistPanel.css';

type Rec = Record<string, any>;

export const isChecklist = (r: Rec) => r.purpose === 'checklist' && Number(r.round) > 0;

/** The heading a row sits under: its set and round. */
export function roundLabel(r: Rec): string {
  if (Number(r.round) > 0 && r.document_id) {
    const name = r.config?.checklist?.set || String(r.question || '').replace(/^Signoff: /, '') || 'checklist';
    return `${name} · round ${r.round}`;
  }
  return r.purpose === 'signoff' ? 'signed off' : r.purpose || 'questions';
}

const OTHER = '__other';

/** One entry's answer: the answer itself is the select. */
const Answer: React.FC<{ entry: Rec; onAnswer: (body: Rec) => Promise<boolean> }> = ({ entry, onAnswer }) => {
  const [typing, setTyping] = useState(false);
  const [text, setText] = useState('');
  const offered: Rec[] = entry.config?.checklist?.answers || [];
  const send = async () => {
    if (!text.trim() || await onAnswer({ text: text.trim() })) setTyping(false);
  };
  if (typing || offered.length === 0) {
    return (
      <input className="checklist-answer" aria-label={entry.question} autoFocus={typing} value={text}
        placeholder={entry.answer || 'answer'} onChange={e => setText(e.target.value)} onBlur={send}
        onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur(); if (e.key === 'Escape') { setText(''); setTyping(false); } }} />
    );
  }
  const picked = (entry.answer_ids || []) as number[];
  const alone = picked.length === 1 && !entry.config?.checklist?.typed;
  return (
    <select className={`checklist-answer${entry.answer ? ' checklist-answer--given' : ''}`} aria-label={entry.question}
      value={alone ? String(picked[0]) : ''}
      onChange={e => {
        if (e.target.value === OTHER) { setText(''); setTyping(true); }
        else if (e.target.value) onAnswer({ answer_ids: [Number(e.target.value)] });
      }}>
      <option value="">{!alone && entry.answer ? entry.answer : 'answer'}</option>
      {offered.map(a => <option key={a.id} value={a.id}>{a.answer}</option>)}
      <option value={OTHER}>other…</option>
    </select>
  );
};

const SignOff: React.FC<{ onSign: (body: Rec) => Promise<boolean>; onClose: () => void; what: string }> = ({ onSign, onClose, what }) => {
  const [forName, setForName] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  return (
    <form className="checklist-signoff" onClick={e => e.stopPropagation()} onSubmit={async e => {
      e.preventDefault();
      setBusy(true);
      if (await onSign({ for_name: forName.trim(), note: note.trim() })) onClose();
      setBusy(false);
    }}>
      <span>{what}</span>
      <input value={forName} onChange={e => setForName(e.target.value)} placeholder="signed for (if not you)" aria-label="signed for" />
      <input value={note} onChange={e => setNote(e.target.value)} placeholder="note, such as the phone call" aria-label="note" />
      <button type="submit" className="db-section-header__action" disabled={busy}>sign off</button>
      <button type="button" className="db-section-header__action" onClick={onClose}>cancel</button>
    </form>
  );
};

export interface ChecklistPanelProps { parentModel: string; parentId: number; parentRecord?: Rec | null;
  /** The server's may_checklist: this person may ask and sign off a checklist on this record. */
  mayChecklist: boolean }

export const ChecklistPanel: React.FC<ChecklistPanelProps> = ({ parentModel, parentId, parentRecord, mayChecklist }) => {
  const dispatch = useDispatch();
  const { canEditField } = usePermissions();
  const [sets, setSets] = useState<Rec[] | null>(null);
  const [signing, setSigning] = useState<{ body: Rec; what: string } | null>(null);

  const command = useCallback(async (path: string, body: Rec): Promise<boolean> => {
    try {
      await apiClient.post(path, body);
      windowChannel.send({ type: 'record-saved', model: 'question_answer' });
      return true;
    } catch (err) {
      dispatch(showToast({ message: refusedFrom(err).message, type: 'error' }));
      return false;
    }
  }, [dispatch]);
  const onParent = (verb: string, body: Rec) => command(`${recordPath(parentModel, parentId)}${verb}/`, body);

  const openSets = async () => {
    if (sets) { setSets(null); return; }
    try {
      const found: any = await getRecords('document', { purpose: 'checklist', is_active: true, limit: 200 });
      setSets(found?.results || []);
    } catch (err) {
      dispatch(showToast({ message: refusedFrom(err).message, type: 'error' }));
    }
  };

  const answerColumn: DbColumnDef<Rec> = {
    key: 'answer', label: 'answer', width: '180px', align: 'left',
    render: (r) => !isChecklist(r) || r._signed || !canEditField('question_answer', 'answer') ? <span>{r.answer}</span> : (
      <span onClick={e => e.stopPropagation()}>
        <Answer entry={r} onAnswer={body => command(`${recordPath('question_answer', r.id)}answer/`, body)} />
      </span>
    ),
  };

  // The rows with each signed round's entries marked, so they show as text.
  const read = useCallback(async (params: Record<string, unknown>) => {
    const got: any = await getRecords('question_answer', { ...params, parent_model: parentModel });
    const rows: Rec[] = got?.results || [];
    const signed = new Set(rows.filter(r => r.purpose === 'signoff').map(r => `${r.document_id}:${r.round}`));
    return rows.map((r): Rec => ({ ...r, _signed: signed.has(`${r.document_id}:${r.round}`) }))
      .sort((a, b) => (b.document_id || 0) - (a.document_id || 0) || (b.round || 0) - (a.round || 0)
        || (a.sequence || 0) - (b.sequence || 0) || a.id - b.id);        // the newest round first
  }, [parentModel]);

  const summary = (rows: Rec[]) => {
    const asked = rows.filter(isChecklist);
    if (!asked.length) return null;
    const { document_id, round, _signed } = asked[0];
    const count = `${asked.filter(r => r.answer).length} of ${asked.length} answered`;
    const button = (label: string, act: () => void) => (
      <button type="button" className="db-section-header__action" onClick={e => { e.stopPropagation(); act(); }}>{label}</button>
    );
    return <>{count} {!mayChecklist ? null : _signed
      ? button('correct', () => onParent('ask_set', { document_id, corrects: round }))
      : button('sign off', () => setSigning({ body: { document_id, round }, what: `${roundLabel(asked[0])}: ${count}` }))}</>;
  };

  return (
    <LinkedRecordsPanel linkedModel="question_answer" parentModel={parentModel} parentId={parentId}
      parentRecord={parentRecord} byParent read={read}
      editable={canEditField('question_answer', 'question')} defaultCollapsed={false}
      groupBy={roundLabel} groupSummary={summary} extraColumns={[answerColumn]}
      extraActions={mayChecklist ? <>
        <button type="button" className="db-section-header__action"
          onClick={e => { e.stopPropagation(); openSets(); }}>{sets ? '× cancel' : '+ checklist'}</button>
        <button type="button" className="db-section-header__action"
          onClick={e => { e.stopPropagation(); setSigning({ body: {}, what: `this ${parentModel}` }); }}>sign off</button>
      </> : undefined}>
      {sets && (
        <div className="checklist-sets">
          {sets.length === 0 && <span>No checklists yet.</span>}
          {sets.map(s => (
            <button key={s.id} type="button" className="db-section-header__action"
              onClick={async () => { if (await onParent('ask_set', { document_id: s.id })) setSets(null); }}>{s.name || s.ida}</button>
          ))}
        </div>
      )}
      {signing && <SignOff what={signing.what} onClose={() => setSigning(null)}
        onSign={body => onParent('sign_off', { ...signing.body, ...body })} />}
    </LinkedRecordsPanel>
  );
};

export default ChecklistPanel;
