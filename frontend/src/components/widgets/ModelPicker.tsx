/**
 * ModelPicker — the type-to-filter list of model names (begins with; arrows, Enter, Escape, click).
 * The databrowser opens it from its model name, the JSON editor from its Model button.
 */
import { useState } from 'react';
import '@/pages/admin/DataBrowser.css';

interface Props {
  names: string[];
  current?: string;
  onPick: (name: string) => void;
  onClose: () => void;
  /** Said after the count, e.g. the key that opens it. */
  hint?: string;
}

export function ModelPicker({ names, current, onPick, onClose, hint }: Props) {
  const [text, setText] = useState('');
  const [at, setAt] = useState(0);
  const begins = text.trim().toLowerCase();
  const shown = begins ? names.filter((n) => n.toLowerCase().startsWith(begins)) : names;
  const pick = (name: string) => { onPick(name); onClose(); };
  return (
    <div className="db-model-picker-panel">
      <div className="db-model-picker-col">
        <input className="db-input" type="text" aria-label="Model" placeholder="Type to filter (begins with)..." value={text}
          onChange={(e) => { setText(e.target.value); setAt(0); }}
          onKeyDown={(e) => {
            if (e.key === 'Escape') onClose();
            if (e.key === 'ArrowDown') { e.preventDefault(); setAt((h) => Math.min(h + 1, shown.length - 1)); }
            if (e.key === 'ArrowUp') { e.preventDefault(); setAt((h) => Math.max(h - 1, 0)); }
            if (e.key === 'Enter' && shown.length) pick(shown[at]);
          }}
          autoFocus />
        <div className="db-model-picker-list">
          {shown.map((n, i) => (
            <div key={n}
              className={`db-model-picker-item ${i === at ? 'db-row--active' : n === current ? 'db-model-picker-item--current' : ''}`}
              onClick={() => pick(n)}
              onMouseEnter={() => setAt(i)}
              ref={i === at ? (el) => el?.scrollIntoView?.({ block: 'nearest' }) : undefined}>
              {n}
            </div>
          ))}
        </div>
        <div className="db-model-count">{shown.length}/{names.length}{hint ? ` · ${hint}` : ''}</div>
      </div>
    </div>
  );
}
