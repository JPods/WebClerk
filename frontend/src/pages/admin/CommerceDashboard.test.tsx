import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AccountingTab, PurchasingTab } from './CommerceDashboard';

vi.mock('@/components/common/ValueLabel', () => ({ default: ({ value }: { value: string }) => <span>{value}</span> }));

const filters = { period_days: 30, salesperson_id: '', rep_id: '', customer_id: '', vendor_id: '', warehouse_id: '' };

describe('the commerce dashboard shows what the server counted', () => {
  it('has a card for each status the purchases hold, and none for a status they cannot (L8b-033)', () => {
    render(<PurchasingTab themeKey="dark" filters={filters} data={{
      purchase_orders: { total: 7, by_status: [{ status: 'planned', count: 5 }, { status: '', count: 2 }] },
      workorders: { total: 0, by_status: [] }, receipts: { count: 3 }, stale_count: 25,
      stale_pos: [{ po_id: 1, ida: '1-po', status: 'planned', days_open: 40 }],
    }} />);
    expect(screen.getByText('no status')).toBeTruthy();
    expect(screen.getByText('5')).toBeTruthy();
    expect(screen.getByText(/goods still to come \(25\)/)).toBeTruthy();
    for (const gone of ['POs Partial', 'WOs Open', 'Layers Created', 'Unreconciled']) expect(screen.queryByText(gone)).toBeNull();
  });

  it('ages receivables by how late they are, as the report does (L8b-032)', () => {
    const ar = { open_count: 3, open_total: 55, future: 1, current: 2, period_1: 10, period_2: 20, period_3: 27, credits: -5 };
    render(<MemoryRouter><AccountingTab data={{ ar }} /></MemoryRouter>);
    expect(screen.getByText('Balance due $55.00')).toBeTruthy();
    for (const amount of ['$1.00', '$2.00', '$10.00', '$20.00', '$27.00']) expect(screen.getByText(amount)).toBeTruthy();
    expect(screen.getByText('Payments Not Applied')).toBeTruthy();
  });
});
