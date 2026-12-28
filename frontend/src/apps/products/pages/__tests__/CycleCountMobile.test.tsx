/** The phone count takes the item whose code was scanned, never the first a search finds (L4a-044). */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const getRecords = vi.fn();
const get = vi.fn();
vi.mock('@/api/wcapi', () => ({
  getRecords: (...a: any[]) => getRecords(...a),
  newRecord: vi.fn(), wcapiSave: vi.fn(),
}));
vi.mock('@/api/axios', () => ({ default: { get: (...a: any[]) => get(...a) } }));

import CycleCountMobile from '../CycleCountMobile';

const ITEMS = [
  { id: 1, ida: 'BB100', sku: 'X1', name: 'Hundred' },
  { id: 2, ida: 'BB10', sku: 'X2', name: 'Ten' },
  { id: 3, ida: 'CC1', sku: 'SAME', name: 'One' },
  { id: 4, ida: 'CC2', sku: 'SAME', name: 'Two' },
];

beforeEach(() => {
  getRecords.mockReset(); get.mockReset();
  // As the server answers: a keyword finds parts of a code and may rank another item first.
  const answer = (params: any) => {
    const [key, value] = Object.entries(params).find(([k]) => k !== 'limit') as [string, string];
    if (key === 'keyword') return ITEMS.filter((i) => i.ida.startsWith(value)).slice(0, params.limit);
    const field = key.replace('__iexact', '');
    return ITEMS.filter((i: any) => String(i[field] || '').toLowerCase() === value.toLowerCase());
  };
  getRecords.mockImplementation(async (_model: string, params: any) => ({ results: answer(params) }));
  get.mockImplementation(async (url: string, { params }: any) =>
    ({ data: { data: url.includes('layers') ? [] : answer(params) } }));
});

const scan = (code: string) => {
  render(<CycleCountMobile />);
  const box = screen.getAllByRole('textbox')[0];
  fireEvent.change(box, { target: { value: code } });
  fireEvent.keyDown(box, { key: 'Enter' });
};

describe('the phone count', () => {
  it('counts the item whose code was scanned, not the first a search finds', async () => {
    scan('bb10');
    await waitFor(() => expect(screen.getByText('Added: BB10')).toBeInTheDocument());
    expect(screen.queryByText('Hundred')).toBeNull();
  });

  it('counts nothing when no item has the code', async () => {
    scan('BB1');
    await waitFor(() => expect(screen.getByText(/No item has the code BB1/)).toBeInTheDocument());
  });

  it('counts nothing when two items share the code, and names them', async () => {
    scan('SAME');
    await waitFor(() => expect(screen.getByText(/2 items carry SAME: CC1, CC2/)).toBeInTheDocument());
  });
});
