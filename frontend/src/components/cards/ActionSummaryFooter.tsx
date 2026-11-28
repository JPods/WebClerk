/**
 * ActionSummaryFooter — the next action for a record, from refs.links.action[0] (utils/nextAction).
 *
 * The Action is not loaded to show it (Bill, 2026-11-27: "for display only in the .refs"); a
 * click opens the action in its own window, where it is changed. Registered in cardRegistry as
 * 'action_summary'; the header's three-column cards draw the same component.
 */
import React from 'react';
import { registerFooterComponent } from './cardRegistry';
import type { FooterComponentProps } from './cardRegistry';
import { nextActionOf, nextActionText } from '@/utils/nextAction';
import { useFormatting } from '@/context/FormattingContext';

const ActionSummaryFooter: React.FC<FooterComponentProps> = ({ data }) => {
  const formatting = useFormatting();
  const next = nextActionOf(data);
  return (
    <div className="mt-2 pt-2" style={{ borderTop: '1px solid var(--db-border-light, #e9ecef)' }} data-wc="next-action">
      <div
        className={`db-font-xs font-medium text-slate-400 ${next ? 'cursor-pointer hover:text-blue-600 hover:underline' : ''}`}
        onClick={() => { if (next) window.open(`/action?id=${next.id}`, '_blank'); }}
        title={next ? 'Click to open action record' : undefined}
      >Next Action</div>
      <div className="db-font-sm" style={{ color: 'var(--db-text, #212529)' }} data-wc="next-action-text">
        {nextActionText(next, formatting) || '—'}
      </div>
    </div>
  );
};

// Self-register
registerFooterComponent('action_summary', ActionSummaryFooter);

export default ActionSummaryFooter;
