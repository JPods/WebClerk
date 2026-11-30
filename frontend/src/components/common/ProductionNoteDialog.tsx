/**
 * ProductionNoteDialog — "Add Production Note" on an order: what was done (a material draw, a QC
 * check, packaging). The server makes it an Action, purpose 'production', linked to the order, as
 * the person acting (production_fulfill.record_production_action, 2026-11-30).
 *
 * LastChecked: 2026-11-30 | WhereUsed: WorkflowSelect (order Add Production Note) | WhoCreated: Claude
 */
import React, { useState } from 'react';

/** The note's text, trimmed; null when there is nothing to send. */
export const noteText = (raw: string): string | null => (raw.trim() ? raw.trim() : null);

const ProductionNoteDialog: React.FC<{ busy?: boolean; onCancel: () => void; onAdd: (text: string) => void }> =
  ({ busy, onCancel, onAdd }) => {
    const [text, setText] = useState('');
    const ready = noteText(text);
    return (
      <div role="dialog" aria-modal="true" data-wc="production-note"
        style={{ position: 'fixed', inset: 0, background: 'rgba(15,23,42,0.35)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000 }}>
        <div style={{ background: 'var(--db-surface, #fff)', color: 'var(--db-text, #212529)', border: '1px solid var(--db-border, #dee2e6)', borderRadius: 6, padding: 16, minWidth: 380 }}>
          <div style={{ fontWeight: 600, marginBottom: 8 }}>Add production note</div>
          <textarea value={text} onChange={(e) => setText(e.target.value)} rows={4} style={{ width: '100%' }}
            placeholder="What was done: material drawn, QC checked, packed…" data-wc-field="action_text" />
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 8 }}>
            <button type="button" onClick={onCancel}>Cancel</button>
            <button type="button" disabled={!ready || busy} onClick={() => ready && onAdd(ready)} data-wc="add-production-note">Add</button>
          </div>
        </div>
      </div>
    );
  };

export default ProductionNoteDialog;
