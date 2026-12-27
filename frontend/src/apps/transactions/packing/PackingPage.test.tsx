import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

// A shipper west of Greenwich: a day typed is that day at 23:59 there, never the UTC day before it.
vi.hoisted(() => { process.env.TZ = 'America/Chicago'; });

const callCommand = vi.fn();
vi.mock('@/components/common/WorkflowSelect', () => ({ callCommand: (...args: unknown[]) => callCommand(...args) }));
vi.mock('@/components/common/DevIdentifier', () => ({ withDevIdentifier: (component: unknown) => component }));
vi.mock('@/api/wcapi', () => ({
  getRecord: async () => ({ record: { id: 7, ida: '7-ord', ship_via: 'UPS' } }),
  refusedFrom: (e: Error & { code?: string }) => ({ message: e.message, code: e.code }),
  saveRecord: vi.fn(),
}));

import PackingPage from './PackingPage';

const kept = (id: number, status: string, invoice_id: number, more: object = {}) => ({
  id, ida: `7-so-b${id}`, kind: 'box', status, invoice_id, carrier: '', service: '', tracking: '', dt_packed: 0, dt_shipped: 0, dt_delivered: 0,
  contents: { items: [{ line_id: 1, ida: 'BOLT', description: '', quantity: 2 }] }, measure: { weight: 0, goods_weight: 0, weight_confirmed: false },
  insurance: { insured: false, insured_value: 0 }, ...more,
});

afterEach(cleanup);
let answer: object;

beforeEach(() => {
  callCommand.mockReset();
  answer = { order_id: 7, found: null, checked: [],
    lines: [{ line_id: 1, line_number: 1, item_id: 3, item_ida: 'BOLT', item_name: '', ordered: 10, packed: 0, left: 10, weight_each: 2, carton: 1 }],
    invoices: [{ id: 9, ida: '9-inv' }], packages: [kept(1, 'closed', 9, { tracking: 'OLD' }), kept(2, 'open', 0)] };
  callCommand.mockImplementation(async (_model, _id, command, body) => (command === 'packing' ? answer
    : { packages: (body.packages || []).map((_p: unknown, n: number) => 3 + n), invoice_id: 11, invoice_ida: '11-inv', messages: [] }));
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

it('keeps a box as an open package, and closes the open packages and the box onto one invoice', async () => {
  await open();
  await press('All');
  await press('Keep, start another');
  const box = { items: [{ line_id: 1, quantity: 10 }] };
  expect(callCommand).toHaveBeenCalledWith('order', 7, 'pack', { close: false, packages: [box] });
  expect(screen.getByRole('status').textContent).toContain('on no invoice');
  await press('All');
  await press('To invoice');
  expect(callCommand).toHaveBeenCalledWith('order', 7, 'pack', { packages: [{ package_id: 2 }, box] });
  expect(screen.getByRole('status').textContent).toContain('11-inv');
});

it('sends the carton weight apart, and says when a weight checks nothing', async () => {
  await open();
  await press('All');
  expect(screen.getByText(/Goods weigh 20 lb/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText('weight lb'), { target: { value: '21.5' } });
  fireEvent.change(screen.getByLabelText('tare lb'), { target: { value: '1.5' } });
  await press('Keep, start another');
  expect(callCommand).toHaveBeenCalledWith('order', 7, 'pack', { close: false, packages: [{ items: [{ line_id: 1, quantity: 10 }], weight: 21.5, tare: 1.5 }] });
  cleanup();
  answer = { ...answer, lines: [{ ...(answer as any).lines[0], weight_each: null }] };
  await open();
  await press('All');
  expect(screen.getByText(/checks nothing here: BOLT has no unit weight/)).toBeTruthy();
});

it('asks about a weight that does not fit, and confirms only that box', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
  await open();
  await press('All');
  callCommand.mockRejectedValueOnce(Object.assign(new Error('box 7-so-b3 weighs 1 lb'), { code: 'weight_differs' }));
  await press('To invoice');
  expect(confirm).toHaveBeenCalledOnce();
  expect(callCommand).toHaveBeenCalledWith('order', 7, 'pack', {
    packages: [{ package_id: 2 }, { items: [{ line_id: 1, quantity: 10 }], confirm_weight: true }] });
  confirm.mockRestore();
});

it('records what the shipper knows on each package, insures an open one and gives it up', async () => {
  await open();
  await change('tracking of 7-so-b1', 'NEW');
  expect(callCommand).toHaveBeenCalledWith('package', 1, 'tracking', { tracking: 'NEW' });
  await change('dt_shipped of 7-so-b1', '2026-12-26');
  // The day typed is stored as its last minute where the shipper is (the date-only rule), in UTC epoch ms.
  expect(callCommand).toHaveBeenCalledWith('package', 1, 'tracking', { dt_shipped: Date.UTC(2026, 11, 27, 5, 59, 59, 999) });
  await change('insured_value of 7-so-b2', '50');
  expect(callCommand).toHaveBeenCalledWith('package', 2, 'insure', { insured: true, insured_value: 50 });
  expect(screen.queryByLabelText('tracking of 7-so-b2')).toBeNull();
  await change('insured_value of 7-so-b1', '80');
  expect(callCommand).toHaveBeenCalledWith('package', 1, 'insure', { insured: true, insured_value: 80 });
  await press('Void');
  expect(callCommand).toHaveBeenCalledWith('package', 2, 'void', {});
});

it('shows a ship date as the local day it was typed for, and an empty date sends 0', async () => {
  expect(new Date(2026, 11, 26).getTimezoneOffset()).toBe(360);
  (answer as any).packages[0].dt_shipped = Date.UTC(2026, 11, 27, 5, 59, 59, 999);
  (answer as any).packages[0].dt_delivered = Date.UTC(2026, 11, 29, 2, 0);   // 20:00 on the 28th, Central
  await open();
  expect((screen.getByLabelText('dt_shipped of 7-so-b1') as HTMLInputElement).value).toBe('2026-12-26');
  expect((screen.getByLabelText('dt_delivered of 7-so-b1') as HTMLInputElement).value).toBe('2026-12-28');
  await change('dt_delivered of 7-so-b1', '');
  expect(callCommand).toHaveBeenCalledWith('package', 1, 'tracking', { dt_delivered: 0 });
});
