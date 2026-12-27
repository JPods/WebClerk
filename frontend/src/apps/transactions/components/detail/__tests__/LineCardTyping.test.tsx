// @vitest-environment jsdom
/**
 * What is typed in a line's cell is what the save sends. A discount, a discounted price or a commission
 * rate was lost: the grid named the column by its heading ("%"), the line's fields know it by its key
 * (discount_pct), and the edit fell between them while Save answered 200 (2026-12-27).
 * The real form state, line card and grid; only the server is played.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { Provider } from 'react-redux';
import { MemoryRouter } from 'react-router-dom';
import { configureStore } from '@reduxjs/toolkit';

const api = { getRecord: vi.fn(), saveTransactionWithLines: vi.fn() };
vi.mock('@/api/wcapi', async (original) => ({ ...(await original() as object),
  getRecord: (...a: any[]) => api.getRecord(...a), saveTransactionWithLines: (...a: any[]) => api.saveTransactionWithLines(...a) }));
const may = vi.hoisted(() => ({ commission: true }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ loading: false, canViewModel: () => true, canViewField: () => true,
  canEditField: (_m: string, f: string) => may.commission || !f.includes('commission'), viewRefusal: () => null }) }));
vi.mock('@/context/WindowManagerContext', () => { const w = { ensureWindow: () => {}, closeWindow: () => {} }; return { useWindowManager: () => w }; });
vi.mock('@/hooks/useEditHold', () => ({ useEditHold: () => ({ heldBy: null, touch: () => {} }) }));
vi.mock('@/utils/jsonLimits', () => ({ jsonLimitsLoaded: () => null, loadJsonLimits: () => Promise.resolve(null), checkJsonLimits: () => [], describeJsonLimitProblems: () => '' }));
vi.mock('@/api/axios', () => ({ default: { get: async () => ({ data: { data: {} } }), post: async () => ({ data: { data: {} } }) }, authClient: {} }));

import { useRecordForm } from '@/hooks/useRecordForm';
import LineCardRenderer from '../LineCardRenderer';

const SELL = ['quote', 'order', 'invoice'];
const DOCUMENTS = [...SELL, 'purchase', 'receipt'];
const record = (model: string) => ({
  id: 9, version: 4, status: 'planned', totals: {}, finance: {}, calc_context: { tax_policy: {}, shipping_services: [], customer_exempt: false },
  lines: [1, 2].map((n) => ({
    id: 40 + n, line_number: n, line_type: 'product', item: { ida_item: `A${n}`, description: `Item ${n}` }, warehouse: 3,
    quantity: { active: 4, staged: 4, remaining: 4, is_complete: false }, cost: { unit: 30 }, totals: { amount: 200, cost: 120 },
    ...(SELL.includes(model) ? { price: { unit: 50, precision: 2, discount_percent: 0 }, commission: { basis: 'revenue', total: 10, reps: [{ rep_id: 8, rate_pct: 5, amount: 10 }] } } : {}),
  })),
});

let form: ReturnType<typeof useRecordForm>;
const Page = ({ model }: { model: string }) => {
  const family = SELL.includes(model) ? 'sell' : 'exec';
  form = useRecordForm({ modelName: model, recordId: 9, layout: LAYOUTS[model] });
  return form.loading || !form.currentData ? null : <LineCardRenderer section={{ type: 'line_card', family } as any} data={form.currentData}
    modelName={model} isEditing={form.isEditing} isLocked={false} onLinesChange={form.setLines} />;
};
const LAYOUTS: Record<string, any> = Object.fromEntries(DOCUMENTS.map((model) => [model, { model, family: SELL.includes(model) ? 'sell' : 'exec',
  sections: [{ type: 'header', columns: [] }, { type: 'line_card' }], edit_rules: {} }]));
const store = configureStore({ middleware: (d) => d({ serializableCheck: false, immutableCheck: false }), reducer: {
  auth: () => ({ user: { role: 'sales' } }), toast: (s: any = { said: [] }, a: any) => (a.type.startsWith('toast/') ? { said: [...s.said, a.payload] } : s),
  company: () => ({ company: null, config: {}, currency: { qty_precision: 2, unit_price_precision: 2, unit_cost_precision: 2, total_precision: 2 } }) } });

let page: HTMLElement;
async function open(model: string) {
  api.getRecord.mockResolvedValue({ record: record(model), may_edit: true });
  page = render(<Provider store={store}><MemoryRouter><Page model={model} /></MemoryRouter></Provider>).container;
  await waitFor(() => expect(page.querySelector('th')).toBeTruthy());
  act(() => form.startEdit());
  const commission = [...page.querySelectorAll('button')].find((b) => /comm/i.test(`${b.textContent}${b.title}`));
  if (SELL.includes(model)) fireEvent.click(commission!);
}
/** The lines' table: the first in the grid. With commission shown, a second table follows it there. */
const lines = () => page.querySelector('[role="grid"] table')!;
const heads = () => [...lines().querySelectorAll('thead tr:first-child th')];
const row = (n: number) => lines().querySelectorAll('tr.dg-row')[n - 1];
const headings = () => heads().map((th) => th.querySelector('span')?.textContent ?? '');
const column = (heading: string) => {
  const at = headings().indexOf(heading);
  expect([heading, headings()], 'the column is on the screen').toEqual([heading, expect.arrayContaining([heading])]);
  return at;
};
const cell = (heading: string, n = 1) => row(n).querySelectorAll('td')[column(heading)] as HTMLElement;
function type(at: HTMLElement, value: string) {
  fireEvent.doubleClick(at);
  const editor = at.querySelector('input, select') as HTMLInputElement | null;
  if (!editor) return false;
  fireEvent.change(editor, { target: { value } });
  fireEvent.blur(editor);
  return true;
}
/** The lines the save sends. */
async function sent() {
  await act(async () => { await form.save(); });
  // A line's totals go along as shown; the server throws them away and works out its own (save.py).
  return api.saveTransactionWithLines.mock.calls[0]?.[1].lines.map((line: any) => Object.fromEntries(Object.entries(line).filter(([field]) => field !== 'totals')));
}
const said = () => ((store.getState() as any).toast.said as any[]).map((t) => t.message).join(' | ');

beforeEach(() => { may.commission = true; api.saveTransactionWithLines.mockReset().mockResolvedValue({}); });
afterEach(cleanup);

const rate = (rate_pct: number, amount: number) => ({ commission: expect.objectContaining({ basis: 'revenue', total: amount,
  reps: [expect.objectContaining({ rep_id: 8, rate_pct, amount })] }) });
const SOLD: [string, string, object][] = [
  ['qty', '6', { quantity: expect.objectContaining({ active: 6 }) }],
  ['c', 'true', { quantity: expect.objectContaining({ is_complete: true, remaining: 0 }) }],
  ['unit_price', '45', { price: expect.objectContaining({ unit: 45 }) }],
  ['%', '10', { price: expect.objectContaining({ discount_percent: 10 }) }],
  ['disc price', '40', { price: expect.objectContaining({ unit: 50, discount_percent: 20 }) }],
  ['comm%', '8', rate(8, 16)],
];
const BOUGHT: [string, string, object][] = [['unit_cost', '28', { cost: expect.objectContaining({ unit: 28 }) }]];
const TYPED: Record<string, [string, string, object][]> = {
  quote: SOLD, order: SOLD, invoice: SOLD,
  purchase: [['qty', '6', { quantity: expect.objectContaining({ active: 6 }) }], ...BOUGHT],
  receipt: [['received', '3', { quantity: expect.objectContaining({ active: 3 }) }], ...BOUGHT],
};

describe.each(DOCUMENTS)('on a %s', (model) => {
  it.each(TYPED[model])('"%s" typed is sent in its field', async (heading, value, body) => {
    await open(model);
    expect(type(cell(heading), value)).toBe(true);
    expect(await sent()).toEqual([{ id: 41, _dirty: true, ...body }]);
  });

  it('every column that opens for typing sends what is typed, and no other column opens', async () => {
    await open(model);
    const opened: string[] = [];
    for (const heading of headings()) {
      const before = form.editData.lines[0];
      if (!type(cell(heading), '2')) continue;
      opened.push(heading);
      expect([heading, form.editData.lines[0] !== before]).toEqual([heading, true]);
    }
    expect(opened.filter((h) => h !== 'warehouse').sort()).toEqual(TYPED[model].map(([h]) => h).sort());
  });
});

describe('what the line shows', () => {
  it('shows the discount, the discounted price and the rate once typed', async () => {
    await open('order');
    type(cell('%'), '12.5');
    expect([cell('%').textContent, cell('disc price').textContent, cell('amount').textContent]).toEqual(['12.50', '43.75', '175.00']);
    expect(cell('comm%').textContent).toBe('5.00');
  });

  it('a discounted price above the unit price is refused in words, not lost', async () => {
    await open('order');
    type(cell('disc price'), '60');
    expect(said()).toContain('unit_price');
    expect(form.editData.lines[0].price).toEqual({ unit: 50, precision: 2, discount_percent: 0 });
  });

  it.each(['150', '-10'])('a discount of %s percent is refused in words, not saved', async (typed) => {
    await open('order');
    type(cell('%'), typed);
    expect(said()).toContain(`from 0 to 100: ${typed} was not saved`);
    expect(form.editData.lines[0].price).toEqual({ unit: 50, precision: 2, discount_percent: 0 });
  });

  it('a role that may not set commission cannot type a rate', async () => {
    may.commission = false;
    await open('order');
    expect(type(cell('comm%'), '8')).toBe(false);
  });
});

describe('Shift-click on a heading changes every line', () => {
  it.each([
    ['%', '10', { price: expect.objectContaining({ discount_percent: 10 }) }],
    ['disc price', '40', { price: expect.objectContaining({ discount_percent: 20 }) }],
    ['comm%', '8', rate(8, 16)],
    ['unit_price', '45', { price: expect.objectContaining({ unit: 45 }) }],
  ])('"%s"', async (heading, value, body) => {
    await open('order');
    const th = heads()[column(heading)];
    fireEvent.click(th, { shiftKey: true });
    const editor = th.querySelector('input') as HTMLInputElement;
    expect(editor).toBeTruthy();
    fireEvent.change(editor, { target: { value } });
    fireEvent.keyDown(editor, { key: 'Enter' });
    expect(await sent()).toEqual([41, 42].map((id) => ({ id, _dirty: true, ...body })));
  });
});
