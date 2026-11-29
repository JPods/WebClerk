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

const sizeText = (bytes?: number) =>
  !bytes ? '' : bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;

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
    } catch (e) {
      setMessage({ text: refusedFrom(e, 'The file could not be downloaded').message, kind: 'error' });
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
      await apiClient.post('/wcapi/upload/', form);
      setMessage({ text: `${file.name} uploaded. It is checked before anyone opens it.`, kind: 'ok' });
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
              <button type="button" className="wc-console-link" onClick={() => download(f)}>{f.name || `File ${f.id}`}</button>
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
