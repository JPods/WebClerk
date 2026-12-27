/** A line's amount is the server's; one that did not come is blank, never 0.00 (an order another
 *  person had open showed 0.00 on every line under a right total). */
import { describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';

vi.mock('react-redux', async (original) => ({ ...(await original<object>()), useSelector: () => ({ total_precision: 2, qty_precision: 0, unit_price_precision: 2, unit_cost_precision: 2 }) }));
vi.mock('@/context/FormattingContext', () => ({ useFormatting: () => ({ locale: 'en-US', currency: 'USD', number_precision: 2 }) }));
vi.mock('@/components/common/ItemImagePopup', () => ({ useItemImagePopup: () => [null, vi.fn()] }));
vi.mock('@/components/common/ItemCard', () => ({ useItemCard: () => [null, vi.fn()] }));

import { linesAmount, useLineCard } from './useLineCard';
import { formatCell } from '@/apps/common/components/panels/cellFormat';

const line = (totals?: any, more: any = {}) => ({ id: 1, line_number: 1, quantity: { active: 12, remaining: 12 }, price: { unit: 8.95 }, totals, ...more });
// Read-only, as a record another person holds is shown.
const recordsOf = (lines: any[]) => renderHook(() => useLineCard({ lines, family: 'sell', modelName: 'order', isEditing: false, isLocked: true, editsCommission: false })).result.current.records;

describe('useLineCard, read-only', () => {
  it('shows the amount the server sent', () => {
    const records = recordsOf([line({ amount: 107.4, discounted_unit: 8.95 }), line({ amount: 0 }, { id: 2, line_number: 2 })]);
    expect(records.map((r: any) => r.amount)).toEqual([107.4, 0]);
    expect(linesAmount(records)).toBe(107.4);
  });

  it('leaves an amount that did not come blank, and the sum of the lines with it', () => {
    for (const totals of [undefined, {}, { amount: null }]) {
      const records = recordsOf([line({ amount: 107.4 }), line(totals, { id: 2, line_number: 2 })]);
      expect(formatCell(records[1].amount, 'amount', { type: 'currency' })).toBe('');
      expect(formatCell(records[1].discounted_unit, 'discounted_unit', { type: 'currency' })).toBe('');
      expect(linesAmount(records)).toBeUndefined();
    }
  });

  it('counts a removed line as 0', () => {
    expect(linesAmount(recordsOf([line({ amount: 5 }), line(undefined, { id: 2, line_number: 2, _removed: true })]))).toBe(5);
  });
});
