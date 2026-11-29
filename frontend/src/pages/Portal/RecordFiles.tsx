/**
 * RecordFiles — a customer's files on one of their records: download what is published to
 * them, and upload photos or PDFs (Bill, 2026-11-29: "view and download their own documents
 * published at their security_level", and upload "documents of reasonable count and sizes.
 * Example, images of a broken serialized item").
 *
 * The server decides everything — which documents they see, the size, count and type limits —
 * and words its refusals; this panel shows its list and passes the refusals through.
 *
 * LastChecked: 2026-11-29 | WhereUsed: CustomerConsole | WhoCreated: Claude
 */
import React, { useCallback, useEffect, useState } from 'react';
import { apiClient } from '@/api/axios';
import { getRecords, refusedFrom } from '../../api/wcapi';

type Rec = Record<string, any>;

/** What a person reads beside a file they cannot open yet, by the server's review_state. */
const HELD_LABEL: Record<string, string> = {
  waiting_for_review: 'Waiting for review', waiting_for_check: 'Waiting to be checked', refused: 'Refused by the checks',
};

const sizeText = (bytes?: number) =>
  !bytes ? '' : bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;

/** A held file's refusal comes back as a Blob (the download asks for one); read its words. */
async function heldText(e: any): Promise<string> {
  const body = e?.response?.data;
  try {
    const parsed = body instanceof Blob ? JSON.parse(await body.text()) : body;
    return parsed?.message || parsed?.detail || '';
  } catch {
    return '';
  }
}

/** The refusal as the server worded it (upload answers {detail, code}). */
export function uploadRefusal(e: any): string {
  const body = e?.response?.data;
  return body?.detail || body?.message || body?.data?.detail || refusedFrom(e, 'The file was not uploaded').message;
}

const RecordFiles: React.FC<{ model: string; recordId: number }> = ({ model, recordId }) => {
  const [files, setFiles] = useState<Rec[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; kind: 'error' | 'ok' } | null>(null);

  const load = useCallback(() => {
    getRecords('document', { target_model: model, record_id: recordId, limit: 50, sort: '-dt_created' })
      .then((r) => setFiles(r?.results || []))
      .catch((e) => setMessage({ text: refusedFrom(e, 'Could not load the files').message, kind: 'error' }));
  }, [model, recordId]);
  useEffect(() => { load(); }, [load]);

  const download = async (doc: Rec) => {
    try {
      const res = await apiClient.get(`/wcapi/document/${doc.id}/download/`, { responseType: 'blob' });
      const url = URL.createObjectURL(res.data as Blob);
      const a = document.createElement('a');
      a.href = url; a.download = doc.name || `document-${doc.id}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e: any) {
      const said = await heldText(e);
      setMessage({ text: said || refusedFrom(e, 'The file could not be opened').message, kind: 'error' });
    }
  };

  const upload = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true); setMessage(null);
    const form = new FormData();
    form.append('file', file);
    form.append('target_model', model);
    form.append('parent_id', String(recordId));
    try {
      const res = await apiClient.post('/wcapi/upload/', form);
      // The server says what happens next: received, and opened once it is cleared.
      const said = (res?.data as any)?.message;
      setMessage({ text: said || `${file.name} was received.`, kind: 'ok' });
      load();
    } catch (e) {
      setMessage({ text: uploadRefusal(e), kind: 'error' });
    } finally { setBusy(false); }
  };

  return (
    <div className="wc-console-files">
      {files.length === 0 ? <p className="wc-portal-empty">No files yet.</p> : (
        <ul className="wc-console-file-list">
          {files.map((f) => (
            <li key={f.id}>
              {/* The server says whether a file can be opened (Bill, 2026-11-29: see that it was
                  received, not pull back a harmful file before Athena clears it). */}
              {f.downloadable === false ? (
                <span>{f.name || `File ${f.id}`} <span className="wc-console-hint">{HELD_LABEL[f.review_state] || 'Waiting for review'}</span></span>
              ) : (
                <button type="button" className="wc-console-link" onClick={() => download(f)}>{f.name || `File ${f.id}`}</button>
              )}
              {' '}<span className="wc-console-hint">{sizeText(f.size_bytes)}</span>
            </li>
          ))}
        </ul>
      )}
      <label className="wc-console-field">
        <span>Add a photo or PDF</span>
        <input type="file" accept="image/*,application/pdf" disabled={busy} aria-label="Add a photo or PDF"
               onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ''; }} />
      </label>
      {message && <div className={`wc-console-notice wc-console-notice-${message.kind}`} role="status">{message.text}</div>}
    </div>
  );
};

export default RecordFiles;
