/** Adjust Inventory offers no warehouse it does not send (L4a-043). */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

const getRecords = vi.fn();
vi.mock('@/api/wcapi', () => ({
  getRecords: (...a: any[]) => getRecords(...a), searchItems: vi.fn(), newRecord: vi.fn(), wcapiSave: vi.fn(),
}));
vi.mock('@/api/axios', () => ({ default: { get: vi.fn() } }));
vi.mock('@/apps/common/components/panels/DbColumns', () => ({ DbColumns: () => <div /> }));

import InventoryAdjust from '../InventoryAdjust';

describe('Adjust Inventory', () => {
  it('offers no warehouse to pick', () => {
    getRecords.mockResolvedValue({ results: [{ id: 1, name: 'Main' }, { id: 2, name: 'Second' }] });
    render(<InventoryAdjust />);
    expect(screen.queryByText('Warehouse')).toBeNull();
    expect(getRecords).not.toHaveBeenCalled();
  });
});
