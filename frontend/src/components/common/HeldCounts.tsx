/**
 * The two counts every summary of documents shows: planned, and no-journal (held out of the GL). Each opens
 * its list in a new tab. The server counts (backend/apps/core/services/dashboard/held_counts.py), zero
 * included, so a person learns the two words (Bill, 2026-12-28, Q823).
 */
import ValueLabel from '@/components/common/ValueLabel';

export interface HeldCount { model: string; status: string; count: number; link: string }

export default function HeldCounts({ counts, named = true }: { counts?: HeldCount[]; named?: boolean }) {
  if (!counts?.length) return null;
  const models = [...new Set(counts.map((c) => c.model))];
  return (
    <div data-wc="held-counts" style={{ display: 'flex', flexWrap: 'wrap', gap: '2px 14px', fontSize: named ? 12 : 10, padding: '2px 8px 4px' }}>
      {models.map((model) => (
        <span key={model}>
          {named && `${model}: `}
          {counts.filter((c) => c.model === model).map((c, i) => (
            <span key={c.status}>
              {i > 0 && ', '}
              <a href={c.link} target="_blank" rel="noreferrer" title={`List every ${c.model} with status ${c.status}`}
                data-wc={`held-${c.model}-${c.status}`} style={{ textDecoration: 'underline' }}>
                {c.count} <ValueLabel model={c.model} field="status" value={c.status} />
              </a>
            </span>
          ))}
        </span>
      ))}
    </div>
  );
}
