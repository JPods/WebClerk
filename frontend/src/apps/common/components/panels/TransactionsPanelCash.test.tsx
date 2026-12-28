/** A customer's refund is money paid out: the list shows it as minus, beside the payments received. */
import { expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

const { getRecords } = vi.hoisted(() => ({ getRecords: vi.fn() }));
vi.mock('@/api/wcapi', () => ({ getRecords }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: vi.fn() }) }));
vi.mock('./usePermissions', () => ({ usePermissions: () => ({ canView: true }) }));
vi.mock('./DbColumns', () => ({ DbColumns: ({ data, columns }: any) => <ul>{data.map((r: any) => (
  <li key={r.id}>{r.ida} {columns.find((c: any) => c.key === 'total').render(r)}</li>))}</ul> }));
const access = { loading: false, viewRefusal: (m: string) => (m === 'cash' ? null : 'no') };
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => access }));
import TransactionsPanel from './TransactionsPanel';

it('a refund reads as minus and a payment does not', async () => {
  getRecords.mockResolvedValue({ results: [
    { id: 1, ida: 'REFUND', type: 'cash-out', amount: '40.00' }, { id: 2, ida: 'PAID', type: 'cash-in', amount: '60.00' }] });
  render(<TransactionsPanel orgType="customer" orgId={3} />);
  expect((await screen.findByText(/REFUND/)).textContent).toMatch(/-\$?40\.00|\(\$?40\.00\)/);
  expect(screen.getByText(/PAID/).textContent).toMatch(/PAID \$60\.00/);
});
