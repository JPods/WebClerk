/** The phone count takes the item whose code was scanned, never the first a search finds (L4a-044). */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const getRecords = vi.fn();
const get = vi.fn();
const wcapiSave = vi.fn();
let layers: any[] = [];
vi.mock('@/api/wcapi', () => ({
  getRecords: (...a: any[]) => getRecords(...a),
  newRecord: async () => ({ id: 9 }), wcapiSave: (...a: any[]) => wcapiSave(...a),
}));
vi.mock('@/api/axios', () => ({ default: { get: (...a: any[]) => get(...a) } }));
vi.mock('@/apps/common/components/panels/DbColumns', () => ({ DbColumns: ({ columns, data }: any) => (
  <div>{data.map((row: any) => columns.map((c: any) => <span key={c.key}>{c.render(row)}</span>))}</div>) }));

import CycleCountMobile from '../CycleCountMobile';

const ITEMS = [
  { id: 1, ida: 'BB100', sku: 'X1', name: 'Hundred' },
  { id: 2, ida: 'BB10', sku: 'X2', name: 'Ten' },
  { id: 3, ida: 'CC1', sku: 'SAME', name: 'One' },
  { id: 4, ida: 'CC2', sku: 'SAME', name: 'Two' },
];

beforeEach(() => {
  getRecords.mockReset(); get.mockReset(); wcapiSave.mockReset(); layers = [];
  // As the server answers: a keyword finds parts of a code and may rank another item first.
  const answer = (params: any) => {
    const [key, value] = Object.entries(params).find(([k]) => k !== 'limit') as [string, string];
    if (key === 'keyword') return ITEMS.filter((i) => i.ida.startsWith(value)).slice(0, params.limit);
    const field = key.replace('__iexact', '');
    return ITEMS.filter((i: any) => String(i[field] || '').toLowerCase() === value.toLowerCase());
  };
  getRecords.mockImplementation(async (_model: string, params: any) => ({ results: answer(params) }));
  get.mockImplementation(async (url: string, { params }: any) =>
    ({ data: { data: url.includes('layers') ? layers : answer(params) } }));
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

  it('takes a count for each layer, and names the layer counted (Q790, L4a-041)', async () => {
    layers = [{ id: 71, remaining: 60, lot: 'A', landed: 4 }, { id: 72, remaining: 40, lot: 'B', landed: 5 }];
    wcapiSave.mockResolvedValue({ record: { ida: 'WO9' } });
    scan('BB10');
    const counts = await screen.findAllByRole('spinbutton');
    expect(counts).toHaveLength(2);
    fireEvent.change(counts[0], { target: { value: '58' } });
    fireEvent.change(counts[1], { target: { value: '43' } });
    fireEvent.click(screen.getByText('Apply Adjustments'));
    await waitFor(() => expect(screen.getByText(/Cycle count saved as workorder WO9/)).toBeInTheDocument());
    const lines = wcapiSave.mock.calls.flatMap((c) => c[1].lines || []);
    expect(lines.map((l: any) => [l.line_type, l.quantity.active, l.physical.layer_id, l.cost])).toEqual([
      ['adjust', -2, 71, undefined], ['adjust', 3, 72, undefined]]);          // nobody typed a cost: none is sent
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
