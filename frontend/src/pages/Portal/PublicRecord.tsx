/**
 * PublicRecord — an Action's public comments, and a box to add one (Bill, 2026-12-01).
 *
 * "As events take place, they are recorded in the action record.comments.public. This is
 * appended to, not edited." The customer and the person a unit is placed with read the same
 * list. Adding is the command action~comment; nothing here changes or removes an entry.
 *
 * LastChecked: 2026-12-01 | WhereUsed: CustomerConsole, AssigneeConsole | WhoCreated: Claude
 */
import React, { useState } from 'react';
import apiClient from '@/api/axios';
import { refusedFrom } from '../../api/wcapi';

type Entry = { user?: string; mgs?: string; time?: string };

const PublicRecord: React.FC<{ action: Record<string, any>; onAdded: () => void }> = ({ action, onAdded }) => {
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const entries: Entry[] = Array.isArray(action.comments?.public) ? action.comments.public : [];

  const add = async () => {
    setBusy(true); setError(null);
    try {
      await apiClient.post(`/wcapi/action/${action.id}/comment/`, { text: text.trim() });
      setText('');
      onAdded();
    } catch (e) {
      setError(refusedFrom(e, 'The comment was not added').message);
    } finally { setBusy(false); }
  };

  return (
    <div className="wc-console-request">
      {entries.length === 0 ? <p className="wc-portal-empty">Nothing recorded yet.</p> : (
        <table className="wc-portal-table">
          <thead><tr><th>When</th><th>Who</th><th>What</th></tr></thead>
          <tbody>{entries.map((e, i) => <tr key={i}><td>{e.time || ''}</td><td>{e.user || ''}</td><td>{e.mgs || ''}</td></tr>)}</tbody>
        </table>
      )}
      <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3} maxLength={1000}
                aria-label="Add a comment" placeholder="Add a comment. It is added to the record and cannot be changed." />
      <button type="button" disabled={busy || !text.trim()} onClick={add}>{busy ? 'Adding…' : 'Add comment'}</button>
      {error && <div className="wc-console-notice wc-console-notice-error" role="status">{error}</div>}
    </div>
  );
};

export default PublicRecord;
