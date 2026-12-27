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
beforeEach(() => {
  callCommand.mockReset();
  callCommand.mockImplementation(async (_model, _id, command) => (command === 'packing'
    ? { order_id: 7, lines: [], packages: [box('1', 'A1'), box('2')], found: null,
      shipments: [{ invoice_id: 9, invoice_ida: '9-inv', packages: [box('3', 'OLD')] }] }
    : command === 'ship' ? { invoice_id: 10, invoice_ida: '10-inv', boxes: ['1', '2'] } : { box: '2', tracking: 'B2' }));
  vi.spyOn(window, 'confirm').mockReturnValue(true);
});

const open = async () => {
  render(<MemoryRouter initialEntries={['/packing?order=7']}><PackingPage /></MemoryRouter>);
  await screen.findByText('Ship all');
};

it('ships the boxes on the screen, by number, not whatever the server holds by then', async () => {
  await open();
  await act(async () => { fireEvent.click(screen.getByText('Ship all')); });
  await waitFor(() => expect(callCommand).toHaveBeenCalledWith('order', 7, 'ship', expect.objectContaining({ boxes: ['1', '2'] })));
});

it('sets the tracking number of one box, and corrects one that shipped on its invoice', async () => {
  await open();
  const change = async (label: string, value: string) => {
    const input = screen.getByLabelText(label);
    await act(async () => { fireEvent.change(input, { target: { value } }); fireEvent.blur(input); });
  };
  await change('tracking of box 2', 'B2');
  expect(callCommand).toHaveBeenCalledWith('order', 7, 'tracking', { box: '2', tracking: 'B2' });
  await change('tracking of box 3', 'NEW');
  expect(callCommand).toHaveBeenCalledWith('invoice', 9, 'tracking', { box: '3', tracking: 'NEW' });
  expect(screen.queryByLabelText('tracking_number')).toBeNull();
});
