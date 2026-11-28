/** The next action, read from refs.links.action[0] (Bill, 2026-11-27). */
import { describe, expect, it } from 'vitest';
import { nextActionOf, nextActionText, NEXT_ACTION_PATH } from './nextAction';
import { formatCell } from '@/apps/common/components/panels/cellFormat';
import { formatDt } from '@/utils/fieldFormatters';

const DEADLINE = 1_795_000_000_000;
const entry = { id: 4, action: 'Call back', assigned_to: 'Ann Lee', dt_deadline: DEADLINE, status: 'open' };

describe('next action', () => {
  it('is entry [0] of the record\'s action links', () => {
    expect(nextActionOf({ refs: { links: { action: [entry, { id: 5 }] } } })).toEqual(entry);
    expect(nextActionOf({ refs: { links: { action: [] } } })).toBeNull();
    expect(nextActionOf({ refs: {} })).toBeNull();
    expect(nextActionOf(null)).toBeNull();
  });

  it('reads text — assignee — local deadline — status, leaving blanks out', () => {
    const day = formatDt(DEADLINE, 'date', 'dt_deadline');
    expect(nextActionText(entry)).toBe(`Call back — Ann Lee — ${day} — open`);
    expect(nextActionText({ id: 6, action: 'Visit', assigned_to: '', dt_deadline: 0, status: '' })).toBe('Visit');
    expect(nextActionText(null)).toBe('');
  });

  it('is what a list cell at refs.links.action shows; blank when none', () => {
    expect(formatCell([entry, { id: 5, action: 'later' }], NEXT_ACTION_PATH)).toBe(nextActionText(entry));
    expect(formatCell([], NEXT_ACTION_PATH)).toBe('');
    expect(formatCell(undefined, NEXT_ACTION_PATH)).toBe('');
  });
});
