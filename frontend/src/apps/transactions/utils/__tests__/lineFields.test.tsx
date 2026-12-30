/**
 * A line sends only the fields its document's lines have. A new purchase line was refused: the card
 * sent every line a `price`, which only quote, order and invoice lines hold (2026-12-19).
 * fixtures/line_leaves.json is written by the server: backend/tests/test_line_leaves_fixture.py.
 */
import { readFileSync } from 'fs';
import { join } from 'path';
import { describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';

vi.mock('react-redux', () => ({ useSelector: () => ({ qty_precision: 2, unit_price_precision: 2, unit_cost_precision: 2, total_precision: 2 }) }));
vi.mock('@/components/common/ItemImagePopup', () => ({ useItemImagePopup: () => [null, () => {}] }));
vi.mock('@/components/common/ItemCard', () => ({ useItemCard: () => [null, () => {}] }));
vi.mock('@/context/FormattingContext', () => ({ useFormatting: () => ({}) }));

import { useLineCard } from '@/hooks/useLineCard';
import { withoutEmpties } from '@/hooks/useRecordForm';
import { changedFields } from '@/utils/changedFields';
import { withLanded } from '@/apps/transactions/components/panels/LandedCostPanel';
import { isSellSide } from '@/apps/transactions/services/totalsCompute';
import { lineBody } from '@/api/workorderApi';
import { newLine } from '../lineHelpers';
import { applyFieldUpdate, LINE_COLUMNS } from '../lineFields';

const fixture: Record<string, string[]> = JSON.parse(readFileSync(join(__dirname, 'fixtures', 'line_leaves.json'), 'utf8'));
const { every, ...own } = fixture;
const documents = Object.keys(own);
const NOT_FIELDS = new Set(['id', 'version', '_dirty', '_new']);   // who the line is, and signals

/** The paths a body offers, as the door walks it (backend wcapi._leaf_paths). */
function paths(body: any, prefix = ''): string[] {
  return Object.entries(body).flatMap(([k, v]: [string, any]) => {
    if (prefix === 'comments.' && Array.isArray(v)) return v.flatMap((e) => Object.keys(e).map((f) => `${prefix}${k}.${f}`));
    return v && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length ? paths(v, `${prefix}${k}.`) : [`${prefix}${k}`];
  });
}
const strange = (doc: string, body: any) => {
  const has = new Set([...every, ...own[doc]]);
  return paths(body).filter((p) => !has.has(p) && !NOT_FIELDS.has(p));
};

const made = (doc: string) => newLine({
  sellSide: isSellSide(doc), lines: [], priceLevel: 'retail', quantity: 3, unitPrice: 12, unitCost: 5, comment: 'handle with care',
  item: { item_id: 7, ida_item: 'W-7', description: 'Widget', unit_measure: 'EA' },
});

describe.each(documents)('a %s line', (doc) => {
  it('new, sends only fields it has', () => {
    const body = withoutEmpties(made(doc));
    expect(strange(doc, body)).toEqual([]);
    expect(body.cost).toEqual({ unit: 5 });
    expect(body.price).toEqual(isSellSide(doc) ? { unit: 12, discount_percent: 0 } : undefined);
  });

  it('new, sends no cost when the login may not see it', () => {
    const body = withoutEmpties(newLine({
      sellSide: isSellSide(doc), lines: [], priceLevel: '', quantity: 1, unitPrice: 12, unitCost: undefined,
      item: { item_id: 7, ida_item: 'W-7', description: 'Widget', unit_measure: 'EA' },
    }));
    expect(body).not.toHaveProperty('cost');
  });

  it('changed in any column shown, sends only fields it has', () => {
    const rest: Record<string, unknown> = { ...made(doc) };
    delete rest._dirty;
    const loaded: any = { ...rest, id: 41, version: 2 };
    const onLinesChange = vi.fn();
    const { result } = renderHook(() => useLineCard({
      lines: [loaded], family: isSellSide(doc) ? 'sell' : 'exec', modelName: doc, isEditing: true, isLocked: false, onLinesChange,
    } as any));
    const columns = result.current.richColumns.map((c) => c.name).filter((c) => LINE_COLUMNS[c].set);
    expect(columns).toContain(isSellSide(doc) ? 'unit_price' : 'unit_cost');
    for (const column of columns) {
      onLinesChange.mockClear();
      act(() => result.current.handleCellEdit(41, column, 2));
      const [line] = onLinesChange.mock.calls[0][0];
      expect([column, strange(doc, changedFields(loaded, line))]).toEqual([column, []]);
    }
  });
});

it('an edit to a column nobody types in, or that is not in the table, is a fault and is said', () => {
  for (const column of ['amount', 'comm%', 'nonsense']) expect(() => applyFieldUpdate({ id: 1 }, column, 2)).toThrow(column);
});

it.each([[50, 40, 20], [12.71, 8.58, 32.49], [9.99, 9.99, 0], [50, 0, 100]])('a unit of %s sold at %s is a discount of %s%%', (unit, sold, pct) => {
  expect(applyFieldUpdate({ price: { unit } }, 'discounted_unit', sold).price).toEqual({ unit, discount_percent: pct });
  expect(applyFieldUpdate({ price: { unit, discount_amount: 9 } }, 'discounted_unit', sold).price).toEqual({ unit, discount_percent: pct, discount_amount: 0 });
});

it.each([150, -10, 100.01, 'abc'])('a discount percent of %s is refused in the words the server uses', (typed) => {
  expect(LINE_COLUMNS.discount_pct.refuse!({ price: { unit: 50 } }, typed))
    .toBe(`A line's discount percent is from 0 to 100: ${Number(typed)} was not saved. To raise the price, change unit_price.`);
});

it.each([0, 100, 12.5, ''])('a discount percent of "%s" is taken', (typed) => {
  expect(LINE_COLUMNS.discount_pct.refuse!({ price: { unit: 50 } }, typed)).toBeUndefined();
});

it('a receipt line whose landed share is typed sends only fields it has', () => {
  const loaded = { ...made('receipt'), id: 41 };
  expect(strange('receipt', changedFields(loaded, withLanded(loaded, 'freight', 4)))).toEqual([]);
});

it('a stock correction and a build line send only fields a work order line has', () => {
  const body = lineBody({ item_id: 7, description: 'Widget', line_type: 'adjust', quantity: -1, reason: 'broken', layer_id: 3, unit_cost: 5 }, 0);
  expect(strange('workorder', body)).toEqual([]);
  expect(strange('workorder', lineBody({ item_id: 7, ida_item: 'W-7', line_type: 'build', quantity: 1 }, 0))).toEqual([]);
});
