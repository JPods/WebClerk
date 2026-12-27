/**
 * The size check before a save weighs the body the save sends, with the real limits
 * (utils/jsonLimits is NOT mocked here; only the request that fetches the numbers is).
 *
 * It weighed the whole in-memory `lines` array, which is never sent: at about 2.4 KB a line
 * as served, any document of seven or more lines could not save one line edit ("Not saved —
 * lines: One save may send 15.0 KB for a field; this sends 19.3 KB", order 1004-so, 2026-12-27).
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';

const api = { getRecord: vi.fn(), saveRecord: vi.fn(), saveTransactionWithLines: vi.fn(), newRecord: vi.fn() };
vi.mock('@/api/wcapi', () => ({
  getRecord: (...a: any[]) => api.getRecord(...a),
  saveRecord: (...a: any[]) => api.saveRecord(...a),
  saveTransactionWithLines: (...a: any[]) => api.saveTransactionWithLines(...a),
  newRecord: (...a: any[]) => api.newRecord(...a),
}));
/** What /wcapi/_system_info/ serves from common/models.py json_limits(). */
const JSON_LIMITS = { per_save: 15000, depth: 8, models: {},
  caps: { metadata: 128000, refs: 64000, prefs: 96000, config: 64000, actions: 32000 } };
vi.mock('@/api/axios', () => ({ default: { get: () => Promise.resolve({ data: { data: { json_limits: JSON_LIMITS } } }) } }));
const toasts: any[] = [];
const dispatch = (x: any) => toasts.push(x);
vi.mock('react-redux', () => ({ useDispatch: () => dispatch }));
vi.mock('@/store/slices/toastSlice', () => ({ showToast: (x: any) => x }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: vi.fn(), closeWindow: vi.fn() }) }));
vi.mock('@/hooks/useEditHold', () => ({ useEditHold: () => ({ heldBy: null, touch: () => {} }) }));
vi.mock('@/utils/windowChannel', () => ({ windowChannel: { on: () => () => {}, send: () => {} } }));

import { useRecordForm } from './useRecordForm';

const bytes = (v: unknown) => new TextEncoder().encode(JSON.stringify(v)).length;

/** A line the size the server serves one (about 2.4 KB: its metadata alone is 743 bytes). */
function servedLine(id: number) {
  return {
    id, version: 1, line_number: id, line_type: 'product', status: 'planned', is_active: true, uuid: `uuid-${id}`,
    item: { item_id: 100 + id, item_code: `AF-${1000 + id}`, description: 'x'.repeat(200) },
    quantity: { active: 2, staged: 0, remaining: 2 },
    price: { unit: 8.95, is_fixed: false, precision: 2, unit_base: 0, discount_amount: 0, discount_percent: 0 },
    tax: { rate: 0, amount: 0 }, totals: { amount: 17.9, discounted_unit: 8.95, pad: 'x'.repeat(150) },
    metadata: { pad: 'x'.repeat(740) }, physical: { pad: 'x'.repeat(150) }, refs: { links: [], pad: 'x'.repeat(150) },
    prefs: {}, actions: {}, comments: { pad: 'x'.repeat(300) }, config: { pad: 'x'.repeat(300) },
  };
}

function layoutOf(model: string, family: string): any {
  return { model, family, sections: [{ type: 'header', columns: [] }, { type: 'line_card', family }],
    edit_rules: { status_field: 'status', closed_statuses: ['complete', 'canceled'] } };
}

async function editing(model: string, family: string, lineCount: number) {
  const record = { id: 34, version: 1, status: 'planned', totals: { total: 0 },
    lines: Array.from({ length: lineCount }, (_, i) => servedLine(i + 1)) };
  expect(bytes(record.lines)).toBeGreaterThan(lineCount * 2300);
  api.getRecord.mockResolvedValue({ record, may_edit: true });
  const hook = renderHook(() => useRecordForm({ modelName: model, recordId: record.id, layout: layoutOf(model, family) }));
  await waitFor(() => expect(hook.result.current.loading).toBe(false));
  act(() => hook.result.current.startEdit());
  return { hook, record };
}

/** The first line's discount typed, as the line card hands the lines back. */
function typeDiscount(hook: any, record: any, extra: Record<string, any> = {}) {
  const [first, ...rest] = record.lines;
  act(() => hook.result.current.setLines(
    [{ ...first, price: { ...first.price, discount_percent: 10 }, ...extra, _dirty: true }, ...rest]));
}

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  toasts.length = 0;
  api.saveRecord.mockResolvedValue({});
  api.saveTransactionWithLines.mockResolvedValue({});
});

describe('useRecordForm: the size check weighs what the save sends', () => {
  const documents: [string, string][] = [['order', 'sell'], ['invoice', 'sell'], ['quote', 'sell'], ['purchase', 'buy']];

  for (const lineCount of [8, 40]) {
    it.each(documents)(`%s of ${lineCount} lines: one changed line saves, and only that line goes`, async (model, family) => {
      const { hook, record } = await editing(model, family, lineCount);
      typeDiscount(hook, record);
      await waitFor(() => expect(hook.result.current.hasChanges).toBe(true));
      await act(async () => { await Promise.resolve(); });            // the limits have arrived
      expect(hook.result.current.saveBlocked).toBeUndefined();
      let took = false;
      await act(async () => { took = await hook.result.current.save(); });
      expect(took).toBe(true);
      const [, body] = api.saveTransactionWithLines.mock.calls[0];
      expect(body.lines).toEqual([
        { id: 1, version: 1, price: { ...record.lines[0].price, discount_percent: 10 }, _dirty: true },
      ]);
      expect(bytes(body.lines)).toBeLessThan(300);
    });
  }

  it('one changed field that is itself over the limit is still refused, with the coaching', async () => {
    const { hook, record } = await editing('order', 'sell', 8);
    typeDiscount(hook, record, { comments: { note: 'y'.repeat(16000) } });
    await waitFor(() => expect(hook.result.current.saveBlocked).toBeDefined());
    expect(hook.result.current.saveBlocked).toMatch(/^Not saved — lines: One save may send 15\.0 KB for a field; this sends 16\.\d KB\. Save in smaller steps, changing one part at a time\.$/);
    let why = '';
    let took = true;
    await act(async () => { took = await hook.result.current.save({ onRefused: (w: string) => { why = w; } }); });
    expect(took).toBe(false);
    expect(why).toBe(hook.result.current.saveBlocked);
    expect(api.saveTransactionWithLines).not.toHaveBeenCalled();
  });

  it('a header field over the limit is refused by its own name', async () => {
    const { hook } = await editing('order', 'sell', 8);
    act(() => hook.result.current.setField('comments', { note: 'y'.repeat(16000) }));
    await waitFor(() => expect(hook.result.current.saveBlocked).toMatch(/^Not saved — comments: One save may send 15\.0 KB/));
  });

  it('what a document save never sends is not weighed', async () => {
    const { hook, record } = await editing('order', 'sell', 8);
    // The line's totals are the server's: the save strips them, so their size refuses nothing.
    typeDiscount(hook, record, { totals: { pad: 'y'.repeat(16000) } });
    await waitFor(() => expect(hook.result.current.hasChanges).toBe(true));
    await act(async () => { await Promise.resolve(); });
    expect(hook.result.current.saveBlocked).toBeUndefined();
  });
});
