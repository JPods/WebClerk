import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const callCommand = vi.fn();
vi.mock('@/components/common/WorkflowSelect', () => ({ callCommand: (...args: unknown[]) => callCommand(...args) }));
vi.mock('@/components/common/DevIdentifier', () => ({ withDevIdentifier: (component: unknown) => component }));
vi.mock('@/api/wcapi', () => ({
  getRecord: async () => ({ record: { id: 7, ida: '7-ord', ship_via: 'UPS' } }),
  refusedFrom: (e: Error & { code?: string }) => ({ message: e.message, code: e.code }),
  saveRecord: vi.fn(),
}));

import PackingPage from './PackingPage';

const box = (id: string, tracking = '') => ({
  id, type: 'box', tracking, weight: 0, goods_weight: 0, weighed: false, weight_confirmed: false,
  items: [{ line_id: 1, description: 'BOLT', quantity: 2 }],
});

afterEach(cleanup);
const shipment = (invoice_id: number, packages: object[]) => ({
  invoice_id, invoice_ida: `${invoice_id}-inv`, packages, carrier: '', service: '', dt_shipped: null });
let answer: object;

beforeEach(() => {
  callCommand.mockReset();
  answer = { order_id: 7, found: null, checked: [],
    lines: [{ line_id: 1, line_number: 1, item_id: 3, item_ida: 'BOLT', item_name: '', ordered: 10, packed: 0, left: 10, weight_each: 2, carton: 1 }],
    shipments: [shipment(9, [box('1', 'OLD')]), shipment(10, [box('2')])] };
  callCommand.mockImplementation(async (_model, _id, command, body) => (command === 'packing'
    ? { ...answer, checked: (body.boxes || []).map((_b: unknown, n: number) => box(String(3 + n))) }
    : { boxes: ['3', '4'], invoice_id: 11, invoice_ida: '11-inv', messages: [] }));
});

const open = async () => {
  render(<MemoryRouter initialEntries={['/packing?order=7']}><PackingPage /></MemoryRouter>);
  await waitFor(() => expect(screen.queryByText('Reading the order…')).toBeNull());
};
const change = async (label: string, value: string) => {
  const input = screen.getByLabelText(label);
  await act(async () => { fireEvent.change(input, { target: { value } }); fireEvent.blur(input); });
};

const press = (text: string) => act(async () => { fireEvent.click(screen.getByText(text)); });

it('makes one invoice of the closed boxes and the open one', async () => {
  await open();
  expect(screen.queryByText('To invoice')).toBeNull();
  await press('All');
  await press('Close box, start another');
  const first = { items: [{ line_id: 1, quantity: 10 }] };
  expect(callCommand).toHaveBeenLastCalledWith('order', 7, 'packing', {});
  expect(callCommand).toHaveBeenCalledWith('order', 7, 'packing', { boxes: [first] });
  expect(callCommand.mock.calls.some((c) => c[2] === 'pack')).toBe(false);
  expect(screen.getByText('Closed, not invoiced yet')).toBeTruthy();
  await press('All');                                    // the check said the first box holds 2: 8 are left
  await press('To invoice');
  expect(callCommand).toHaveBeenCalledWith('order', 7, 'pack', { boxes: [first, { items: [{ line_id: 1, quantity: 8 }] }] });
  expect(screen.queryByText('Closed, not invoiced yet')).toBeNull();
  expect(screen.getByRole('status').textContent).toContain('11-inv');
});

it('asks about a weight that does not fit, and confirms only that box', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
  await open();
  await press('All');
  callCommand.mockRejectedValueOnce(Object.assign(new Error('Box 3 weighs 1 lb'), { code: 'weight_differs' }));
  await press('Close box, start another');
  expect(confirm).toHaveBeenCalledOnce();
  expect(callCommand).toHaveBeenCalledWith('order', 7, 'packing', { boxes: [{ items: [{ line_id: 1, quantity: 10 }], confirm_weight: true }] });
  confirm.mockRestore();
});

it('records what the shipper knows on each invoice', async () => {
  await open();
  await change('tracking of box 1', 'NEW');
  expect(callCommand).toHaveBeenCalledWith('invoice', 9, 'tracking', { box: '1', tracking: 'NEW' });
  await change('carrier of 10-inv', 'UPS');
  expect(callCommand).toHaveBeenCalledWith('invoice', 10, 'tracking', { carrier: 'UPS' });
  await change('dt_shipped of 10-inv', '2026-12-26');
  expect(callCommand).toHaveBeenCalledWith('invoice', 10, 'tracking', { dt_shipped: Date.UTC(2026, 11, 26) });
});
