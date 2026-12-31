/** The ship-on day said when an item is added is counted from the need date's local day. A need date is 23:59 local,
 *  which is the next day in UTC in the US: read there, the ship-on day was one day late (found beside the Enter Cash
 *  date, live test 2026-12-31). */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';

const { said } = vi.hoisted(() => ({ said: [] as string[] }));
vi.mock('react-redux', async (original) => ({ ...(await original() as object), useDispatch: () => (toast: any) => said.push(toast.message) }));
vi.mock('@/store/slices/toastSlice', async (original) => ({ ...(await original() as object), showToast: (x: any) => x }));
vi.mock('@/store/hooks', () => ({ useAppSelector: () => ({ role: 'any', is_staff: true }) }));
vi.mock('@/context/PermissionsContext', () => ({ usePermissions: () => ({ loading: false, canViewField: () => true, canEditField: () => true, viewRefusal: () => null }) }));
vi.mock('@/context/WindowManagerContext', () => ({ useWindowManager: () => ({ ensureWindow: vi.fn() }) }));
vi.mock('../../../services/linePricing', () => ({ priceLines: async () => ({ lines: [{ price: { price: 5, unit_cost: 2 }, cost: { unit: 2 } }] }) }));
vi.mock('../../TransactionItemSearch', async (original) => ({ ...(await original() as object),
  TransactionItemSearch: (p: any) => <button onClick={() => p.onAddItem({ id: 5, ida: 'AF-1', lead_time_sales: 10 }, 1)}>add AF-1</button> }));
vi.mock('@/hooks/useLineCard', async (original) => ({ ...(await original() as object), useLineCard: () => ({
  records: [], richColumns: [], colWidths: {}, colorRules: [], fieldBehaviors: {}, canEdit: true, isSellSide: true, activePanel: null, togglePanel: vi.fn(),
  selectedLineIds: new Set(), selectedId: null, selectedLineRecord: null, inventoryItemIds: [], setSelectedId: vi.fn(), setSelectedLineIds: vi.fn(),
  showCommission: false, setShowCommission: vi.fn() }) }));
vi.mock('@/components/common/DataGrid', () => ({ default: (p: any) => <div>{p.footerBar}{p.footer}{p.panelContent}{p.children}</div> }));
import LineCardRenderer from '../LineCardRenderer';

const zone = process.env.TZ;
beforeEach(() => { process.env.TZ = 'America/Chicago'; said.length = 0; });
afterEach(() => { cleanup(); if (zone === undefined) delete process.env.TZ; else process.env.TZ = zone; });

it.each([['an ISO instant', '2027-01-16T05:59:59.999Z'], ['epoch milliseconds', Date.parse('2027-01-16T05:59:59.999Z')]])(
  'needed 1/15, ten days of lead: ship on 1/5 (%s)', async (_kind, dt_needed) => {
    const { getByText } = render(<LineCardRenderer section={{ type: 'line_card', family: 'sell' } as any} modelName="order" isEditing isLocked={false}
      data={{ id: 3, dt_needed, lines: [] }} onLinesChange={vi.fn()} />);
    fireEvent.click(getByText('+ Item'));
    fireEvent.click(getByText('add AF-1'));
    await waitFor(() => expect(said.join(' ')).toContain('ship on 2027-01-05'));
  });
