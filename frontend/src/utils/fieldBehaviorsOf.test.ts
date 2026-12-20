/** Pick lists show the label; the value is what is stored (Bill, 2026-12-20, Q437). */
import { describe, expect, it } from 'vitest';
import { fieldBehaviorsOf, labelOfValue, selectOptionsOf } from './fieldBehaviorsOf';
import { formatCell } from '@/apps/common/components/panels/cellFormat';

const LIST = [{ value: 'refund', label: 'Refund against a credit memo' }, { value: 'refund-expense', label: 'Refund, nothing returned' },
  { value: 'bare' }, 'plain', { value: 3, label: 'High' }];
const select = { type: 'select', options: LIST };

describe('a select\'s entries', () => {
  it('carry the stored value and its label, or the value when there is none', () => {
    expect(selectOptionsOf(select)).toEqual([{ value: 'refund', label: 'Refund against a credit memo' },
      { value: 'refund-expense', label: 'Refund, nothing returned' }, { value: 'bare', label: 'bare' },
      { value: 'plain', label: 'plain' }, { value: '3', label: 'High' }]);
    expect(selectOptionsOf(fieldBehaviorsOf({ selectlists: { category: LIST } }).category)).toHaveLength(5);
    expect(selectOptionsOf({ type: 'text' })).toBeUndefined();
  });
  it('say a stored value by its label, and one the list does not have as stored', () => {
    expect(labelOfValue(LIST, 'refund-expense')).toBe('Refund, nothing returned');
    expect(labelOfValue(LIST, 3)).toBe('High');
    expect(labelOfValue(LIST, 'bare')).toBe('bare');
    expect(labelOfValue(LIST, 'old-kind')).toBe('old-kind');
    expect(labelOfValue(LIST, 'refund, old-kind')).toBe('Refund against a credit memo, old-kind');
    expect(labelOfValue(undefined, 'refund')).toBe('refund');
    expect([labelOfValue(LIST, null), labelOfValue(LIST, '')]).toEqual(['', '']);
  });
  it('show the label in a list cell', () => {
    expect(formatCell('refund', 'category', { type: 'select', options: LIST })).toBe('Refund against a credit memo');
    expect(formatCell('gone', 'category', { type: 'select', options: LIST })).toBe('gone');
    expect(formatCell('', 'category', { type: 'select', options: LIST })).toBe('');
  });
});
