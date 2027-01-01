// @vitest-environment jsdom
// A search that failed is not "none found": it says why, and offers no new customer (L2a-062).
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react';

const { getRecords, getRecord } = vi.hoisted(() => ({ getRecords: vi.fn(), getRecord: vi.fn() }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: vi.fn() }) }));
vi.mock('@/components/common/ValueLabel', () => ({ default: ({ value }: any) => value }));
vi.mock('@/api/wcapi', async (real) => ({ RecordNotFound: (await real<any>()).RecordNotFound, getRecords, getRecord, refusedFrom: (e: any, said: string) => ({ message: e?.message || said }) }));

import { RecordNotFound } from '@/api/wcapi';
import { useCustomerSearch } from '../CustomerSearch';
import ShipToSearch from '../ShipToSearch';
import TransactionFlowIndicator from '../TransactionFlowIndicator';

beforeEach(() => vi.useFakeTimers());
afterEach(() => { cleanup(); vi.useRealTimers(); getRecords.mockReset(); });
const answer = () => act(async () => { await vi.advanceTimersByTimeAsync(400); });

it('the customer search keeps the reason, and clears it at the next key', async () => {
  getRecords.mockRejectedValueOnce(new Error('no answer')).mockResolvedValueOnce({ results: [] });
  const { result } = renderHook(() => useCustomerSearch(vi.fn()));
  act(() => result.current.search('acme'));
  expect(result.current.searching).toBe(true);
  await answer();
  expect(result.current).toMatchObject({ error: 'no answer', searching: false, results: [] });
  act(() => result.current.search('acme co'));
  await answer();
  expect(result.current.error).toBe('');
});

it('the ship-to search says it failed', async () => {
  getRecords.mockRejectedValueOnce(new Error('no answer'));
  render(<ShipToSearch onPick={vi.fn()} />);
  fireEvent.click(screen.getByRole('button'));
  fireEvent.change(screen.getByPlaceholderText('search customers…'), { target: { value: 'acme' } });
  await answer();
  expect(screen.getByText('The search failed: no answer')).toBeTruthy();
  expect(screen.queryByText('No customers found')).toBeNull();
});

it('the flow strip names a document it could not read', async () => {
  getRecord.mockRejectedValue(new Error('no answer'));
  render(<TransactionFlowIndicator modelName="invoice" record={{ id: 7, ida: '7-inv', parent_model: 'order', parent_id: 5 }} />);
  await answer();
  expect(screen.getByTitle('Order #5 — could not be read: no answer').textContent).toContain('(not read)');
});

// A void invoice whose order was deleted had a button "Order #157 (not read)" that opened "Record not found" (2027-01-01).
it('the flow strip leaves out a document that was deleted, or that the login does not see', async () => {
  getRecord.mockImplementation(async (model: string, id: number) => {
    if (model === 'cash') return { record: { id, ida: '9-c', status: 'posted' } };
    throw new RecordNotFound(model, id);
  });
  const { container } = render(<TransactionFlowIndicator modelName="invoice" record={{ id: 167, ida: '167-inv', parent_model: 'order', parent_id: 157,
    flow: { children: [{ type: 'receipt', id: 3 }, { type: 'cash', id: 9 }] } }} />);
  await answer();
  expect([...container.querySelectorAll('button')].map((b) => b.title)).toEqual(['Invoice 167-inv — unknown', 'Cash 9-c — posted']);
});
