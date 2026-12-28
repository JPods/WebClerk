/** Adjust Inventory offers no warehouse it does not send (L4a-043), and sends only the cost a person typed (Q560). */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const getRecords = vi.fn();
const searchItems = vi.fn();
const wcapiSave = vi.fn();
vi.mock('@/api/wcapi', () => ({
  getRecords: (...a: any[]) => getRecords(...a), searchItems: (...a: any[]) => searchItems(...a),
  newRecord: async () => ({ id: 9 }), wcapiSave: (...a: any[]) => wcapiSave(...a),
}));
vi.mock('@/api/axios', () => ({ default: { get: vi.fn() } }));
vi.mock('@/apps/common/components/panels/DbColumns', () => ({ DbColumns: ({ columns, data }: any) => (
  <div>{data.map((row: any) => columns.map((c: any) => <span key={c.key}>{c.render(row)}</span>))}</div>) }));

import InventoryAdjust from '../InventoryAdjust';

beforeEach(() => { getRecords.mockReset(); searchItems.mockReset(); wcapiSave.mockReset(); });

describe('Adjust Inventory', () => {
  it('offers no warehouse to pick', () => {
    getRecords.mockResolvedValue({ results: [{ id: 1, name: 'Main' }, { id: 2, name: 'Second' }] });
    render(<InventoryAdjust />);
    expect(screen.queryByText('Warehouse')).toBeNull();
    expect(getRecords).not.toHaveBeenCalled();
  });

  const adjust = async (cost?: string) => {
    searchItems.mockResolvedValue({ results: [
      { id: 5, ida: 'W5', name: 'Widget', quantity: { on_hand: 15 }, cost: { standard: 6, avg: 4 } }] });
    wcapiSave.mockResolvedValue({ record: { ida: 'WO9' }, messages: ['We changed it to the item\'s average cost.'] });
    render(<InventoryAdjust />);
    fireEvent.change(screen.getByPlaceholderText(/Item number/), { target: { value: 'W5' } });
    fireEvent.click(screen.getByText('Search'));
    fireEvent.click(await screen.findByText('Widget'));
    fireEvent.change(screen.getAllByRole('spinbutton')[0], { target: { value: '3' } });
    if (cost !== undefined) fireEvent.change(screen.getByLabelText('Unit cost of W5'), { target: { value: cost } });
    fireEvent.click(screen.getByText('Apply'));
    await waitFor(() => expect(screen.getByText(/average cost\./)).toBeInTheDocument());
    return wcapiSave.mock.calls.flatMap((c) => c[1].lines || [])[0];
  };

  it('sends no cost when nobody typed one, and shows what the server says', async () => {
    const line = await adjust();
    expect(line.quantity).toEqual({ active: 3 });
    expect(line.cost).toBeUndefined();
  });

  it('sends the cost a person typed', async () => {
    expect((await adjust('7.5')).cost).toEqual({ unit: 7.5 });
  });
});
