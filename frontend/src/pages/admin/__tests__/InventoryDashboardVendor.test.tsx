// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: { role: 'admin' } }) }));
vi.mock('@/components/common/AliceHintBar', () => ({ default: () => null }));
vi.mock('@/api/wcapi', async (original) => ({ ...(await original<object>()), getRecords: async (model: string) => ({ results: model === 'purchase' ? [
  { id: 1, ida: '1-po', status: 'ordered', addresses: { vendor: { company: 'Pinnacle' } }, company: { name: 'Another' } },
  { id: 2, ida: '2-po', status: 'ordered', addresses: {}, company: { name: 'Lakeside' } },
  { id: 3, ida: '3-po', status: 'ordered' }] : [] }) }));

import InventoryDashboard from '../InventoryDashboard';

describe('the purchase orders to receive', () => {
  it("name their vendor as the purchase does, and say when there is none", async () => {
    const { container } = render(<InventoryDashboard />);
    await screen.findByText(/1-po/);
    const said = container.textContent ?? '';
    for (const words of ['Pinnacle', 'Lakeside', 'No vendor']) expect(said).toContain(words);
    expect(said).not.toMatch(/Vendor #|Another/);
  });
});
