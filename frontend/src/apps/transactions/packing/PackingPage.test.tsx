import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const callCommand = vi.fn();
vi.mock('@/components/common/WorkflowSelect', () => ({ callCommand: (...args: unknown[]) => callCommand(...args) }));
vi.mock('@/components/common/DevIdentifier', () => ({ withDevIdentifier: (component: unknown) => component }));
vi.mock('@/api/wcapi', () => ({
  getRecord: async () => ({ record: { id: 7, ida: '7-ord', ship_via: 'UPS' } }),
  refusedFrom: (e: Error) => ({ message: e.message }),
  saveRecord: vi.fn(),
}));

import PackingPage from './PackingPage';

const box = (id: string, tracking = '') => ({
  id, parent_id: '', type: 'box', tracking, weight: 0, goods_weight: 0, weighed: false, weight_confirmed: false,
  items: [{ line_id: 1, description: 'BOLT', quantity: 2 }],
});

afterEach(cleanup);
const shipment = (invoice_id: number, closed: string, packages: object[]) => ({
  invoice_id, invoice_ida: `${invoice_id}-inv`, closed, packages, carrier: '', service: '', dt_shipped: null });
let answer: object;

beforeEach(() => {
  callCommand.mockReset();
  answer = { order_id: 7, lines: [], packages: [], found: null,
    shipments: [shipment(9, 'is journalized', [box('1', 'OLD')]), shipment(10, '', [box('2')])] };
  callCommand.mockImplementation(async (_model, _id, command) => (command === 'packing' ? answer
    : { boxes: ['3'], invoice_id: 10, invoice_ida: '10-inv', messages: [], unpacked: 'box 2' }));
});

const open = async () => {
  render(<MemoryRouter initialEntries={['/packing?order=7']}><PackingPage /></MemoryRouter>);
  await waitFor(() => expect(screen.queryByText('Reading the order…')).toBeNull());
};
const change = async (label: string, value: string) => {
  const input = screen.getByLabelText(label);
  await act(async () => { fireEvent.change(input, { target: { value } }); fireEvent.blur(input); });
};

it('shows each invoice with its boxes, and only those that can still change can be undone', async () => {
  await open();
  expect(screen.getByText('10-inv')).toBeTruthy();
  expect(screen.getByText(/is journalized/)).toBeTruthy();
  expect(screen.getAllByText('Undo')).toHaveLength(1);
  expect(screen.queryByText(/^Ship/)).toBeNull();
  await act(async () => { fireEvent.click(screen.getByText('Undo')); });
  expect(callCommand).toHaveBeenCalledWith('order', 7, 'unpack', { box: '2' });
});

it('records what the shipper knows on the invoice, a closed one too', async () => {
  await open();
  await change('tracking of box 1', 'NEW');
  expect(callCommand).toHaveBeenCalledWith('invoice', 9, 'tracking', { box: '1', tracking: 'NEW' });
  await change('carrier of 10-inv', 'UPS');
  expect(callCommand).toHaveBeenCalledWith('invoice', 10, 'tracking', { carrier: 'UPS' });
  await change('dt_shipped of 10-inv', '2026-12-26');
  expect(callCommand).toHaveBeenCalledWith('invoice', 10, 'tracking', { dt_shipped: Date.UTC(2026, 11, 26) });
});

it('puts a box that is on no invoice on one', async () => {
  answer = { ...answer, packages: [box('4')], shipments: [] };
  await open();
  await act(async () => { fireEvent.click(screen.getByText('Put on an invoice')); });
  expect(callCommand).toHaveBeenCalledWith('order', 7, 'pack', { waiting: true });
});
