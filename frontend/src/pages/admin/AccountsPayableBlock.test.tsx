import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AccountingTab } from './CommerceDashboard';

describe('the dashboard\'s Accounts Payable (L8b-031)', () => {
  it('shows what we owe by how late it is, not purchase orders', () => {
    const ap = { open_count: 3, open_total: 60, future: 1, current: 2, period_1: 10, period_2: 20, period_3: 27 };
    render(<MemoryRouter><AccountingTab data={{ ap }} /></MemoryRouter>);
    expect(screen.getByText('Accounts Payable')).toBeTruthy();
    expect(screen.getByText('Open Payables')).toBeTruthy();
    expect(screen.queryByText('Open Purchases')).toBeNull();
    for (const amount of ['$60.00', '$1.00', '$2.00', '$10.00', '$20.00', '$27.00']) expect(screen.getByText(amount)).toBeTruthy();
  });
});
