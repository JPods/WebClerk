/** A line added by hand to a receipt starts at the warehouse of the receipt's other lines (Bill, 2026-12-20, Q413). */
import { describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';

vi.mock('react-redux', () => ({ useSelector: () => ({ qty_precision: 2, unit_price_precision: 2, unit_cost_precision: 2, total_precision: 2 }) }));
vi.mock('@/components/common/ItemImagePopup', () => ({ useItemImagePopup: () => [null, () => {}] }));
vi.mock('@/components/common/ItemCard', () => ({ useItemCard: () => [null, () => {}] }));
vi.mock('@/context/FormattingContext', () => ({ useFormatting: () => ({}) }));

import { useLineCard } from '@/hooks/useLineCard';
import { newLine, otherLinesWarehouse } from '../lineHelpers';

const at = (...ids: any[]) => ids.map((warehouse, i) => ({ id: i + 1, warehouse })) as any[];

describe('the warehouse a new receipt line starts with', () => {
  it.each([
    ['the one the other lines name', at(3, 3, null), 3],
    ['none, when no line names one', at(null, undefined), null],
    ['none, when the receipt has no line', [], null],
    ['none, when they name more than one', at(3, 4), null],
    ['the one left, when the line naming another was removed', [{ id: 1, warehouse: 3 }, { id: 2, warehouse: 4, _removed: true }], 3],
    ['the one an unsaved line was given', [{ id: -5, warehouse: 3 }, { id: 2, warehouse_id: 3 }], 3],
  ])('is %s', (_said, lines, want) => expect(otherLinesWarehouse(lines as any)).toBe(want));

  it('is on the line, or is left off it', () => {
    const line = (warehouseId: number | null) => newLine({ sellSide: false, lines: [], priceLevel: '', quantity: 1, unitPrice: 0, unitCost: 5, warehouseId,
      item: { item_id: 7, ida_item: 'W-7', description: 'Widget', unit_measure: 'EA' } });
    expect(line(3).warehouse).toBe(3);
    expect('warehouse' in line(null)).toBe(false);
  });
});

describe('the warehouse column', () => {
  const card = (line: any, onLinesChange = vi.fn(), onRefused = vi.fn()) => ({
    onLinesChange, onRefused,
    ...renderHook(() => useLineCard({ lines: [line], family: 'exec', modelName: 'receipt', isEditing: true, isLocked: false, onLinesChange, onRefused,
      warehouses: [{ id: 3, code: 'EAST', name: 'East' }, { id: 4, code: 'WEST', name: 'West' }] } as any)),
  });
  const shown = (result: any) => result.current.richColumns.find((c: any) => c.field === 'warehouse').cell(result.current.records[0]);

  it("shows the warehouse's code, or asks for one", () => {
    expect(shown(card({ id: -1, warehouse: 3 }).result)).toBe('EAST');
    expect(shown(card({ id: -1 }).result)).toBe('pick one');
  });

  it('takes the one the person picks', () => {
    const { result, onLinesChange } = card({ id: -1, warehouse: 3 });
    expect(result.current.fieldBehaviors.warehouse.options).toEqual([{ value: '3', label: 'EAST East' }, { value: '4', label: 'WEST West' }]);
    act(() => { result.current.handleCellEdit(-1, 'warehouse', '4'); });
    expect(onLinesChange.mock.calls[0][0][0]).toMatchObject({ warehouse: 4, _dirty: true });
  });

  it('does not move goods already received, and says so', () => {
    const { result, onLinesChange, onRefused } = card({ id: 9, warehouse: 3, inventory_layer: 246 });
    act(() => { result.current.handleCellEdit(9, 'warehouse', '4'); });
    expect(onLinesChange).not.toHaveBeenCalled();
    expect(onRefused.mock.calls[0][0]).toContain('already in its warehouse');
  });
});
