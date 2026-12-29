/** The supplier's and the rep's landing pages: a number that did not come is never shown as 0. */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';

const data: Record<string, any[]> = {};
let role = 'vendor';
vi.mock('../../../api/wcapi', () => ({
  getRecords: (m: string) => Promise.resolve({ results: data[m] || [] }),
  refusedFrom: (e: any) => ({ message: String(e) }),
}));
vi.mock('../../../api/auth', () => ({ logout: vi.fn() }));
vi.mock('../../../store/hooks', () => ({ useAppSelector: (f: any) => f({ auth: { user: { id: 5, roles: [role] } } }) }));
vi.mock('../../../components/common/DemoEmail', () => ({ DemoEmailButton: () => null }));
vi.mock('@/components/common/ValueLabel', () => ({ default: (p: any) => <>{p.value}</> }));
vi.mock('../../Portal/CustomerConsole', () => ({ default: () => null }));
vi.mock('../../Portal/AssigneeConsole', () => ({ default: () => null }));

import PortalDashboard from '../PortalDashboard';

const card = (title: string) => screen.getByText(title).parentElement?.textContent;
const row = (text: string) => screen.getAllByText(text)[0].closest('tr')?.textContent;

beforeEach(() => { for (const k of Object.keys(data)) delete data[k]; });

describe('PortalDashboard', () => {
  it('a manufacturer, who reads no quantities, is told of no level and no "All stocked"', async () => {
    role = 'manufacturer';
    data.item = [{ id: 1, ida: 'AF-1', name: 'Widget' }];
    data.purchase = [{ id: 2, ida: '1002-po', status: 'open' }];
    render(<PortalDashboard />);
    expect(await screen.findByText('AF-1')).toBeTruthy();
    expect(row('AF-1')).toBe('AF-1Widget');
    expect(card('Below Min')).toBe('Below MinNot available');
    expect(row('1002-po')).toBe('1002-poopen');
  });

  it('a vendor reads the levels and the totals that came', async () => {
    role = 'vendor';
    data.item = [{ id: 1, ida: 'AF-1', name: 'Widget', quantity: { on_hand: 0, min: 5, max: 20, on_po: 3 } }];
    data.purchase = [{ id: 2, ida: '1002-po', status: 'open', totals: { total: 12.5 } }];
    render(<PortalDashboard />);
    expect(await screen.findByText('1002-po')).toBeTruthy();
    expect(card('Below Min')).toContain('1Needs replenishment');
    expect(row('AF-1')).toContain('0 (min 5 / max 20)');
    expect(row('1002-po')).toContain('$12.50');
  });

  it("a rep's total sales is not a sum with orders missing from it", async () => {
    role = 'rep';
    data.order = [{ id: 1, ida: '1001-so', status: 'open', totals: { total: 10 } }, { id: 2, ida: '1002-so', status: 'open' }];
    render(<PortalDashboard />);
    expect(await screen.findByText('1002-so')).toBeTruthy();
    expect(card('Total Sales')).toBe('Total SalesNot available');
    expect(row('1002-so')).toBe('1002-soopen');
    expect(row('1001-so')).toContain('$10.00');
  });

  it('a blank status counts as open; a status that did not come, or a closed one, does not (Q828)', async () => {
    const rows = [{ id: 1, status: 'open' }, { id: 2, status: '' }, { id: 3, status: null }, { id: 4 }, { id: 5, status: 'complete' }];
    role = 'rep';
    data.order = rows;
    const { unmount } = render(<PortalDashboard />);
    expect(await screen.findByText('Open Orders')).toBeTruthy();
    expect(card('Open Orders')).toBe('Open Orders3');
    unmount();
    role = 'vendor';
    data.purchase = rows;
    render(<PortalDashboard />);
    expect(await screen.findByText('Open POs')).toBeTruthy();
    expect(card('Open POs')).toBe('Open POs3');
  });
});
