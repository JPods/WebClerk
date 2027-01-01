/**
 * The side menu's "Inventory Adjustment" (scrub F1, 2026-12-29): it opened a blank window, and the menu's picker
 * did not offer it. It starts an adjustment and opens it at its own address, where the form is the adjustment's.
 */
import { beforeEach, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const api = vi.hoisted(() => ({ newRecord: vi.fn(), wcapiSave: vi.fn(), getModelNames: vi.fn(async () => ({ model_names: [] })) }));
const windows = vi.hoisted(() => ({ windows: [], ensureWindow: vi.fn(), activateWindow: vi.fn(), activePath: '/' }));
const dispatch = vi.hoisted(() => vi.fn());
vi.mock('@/api/wcapi', async (real) => ({ ...(await real<object>()), ...api }));
vi.mock('../context/WindowManagerContext', () => ({ useWindowManager: () => windows }));
vi.mock('../context/SidebarContext', () => ({
  useSidebar: () => ({ isExpanded: true, isMobileOpen: false, isHovered: false, isVisible: true, setIsHovered: vi.fn(), toggleVisibility: vi.fn() }),
}));
vi.mock('@/utils/contactUI', () => ({
  getUI: (key: string) => (key === 'navbar.dashboards' ? ['adjust', 'journalize', 'accounting'] : ['order']),
  setUI: vi.fn(),
}));
vi.mock('../store/hooks', () => ({ useAppSelector: (pick: (s: unknown) => unknown) => pick({ auth: { user: { id: 1, role: 'warehouse' } } }) }));
vi.mock('react-redux', async (real) => ({ ...(await real<object>()), useDispatch: () => dispatch }));

import AppSidebar from './AppSidebar';

beforeEach(() => { Object.values(api).forEach((f) => f.mockClear()); windows.ensureWindow.mockClear(); dispatch.mockClear(); });

it('starts an inventory adjustment and opens it at its own address', async () => {
  api.newRecord.mockResolvedValue({ id: 77 });
  api.wcapiSave.mockResolvedValue({});
  render(<AppSidebar />);
  fireEvent.click(screen.getByText('Inventory Adjustment'));
  await waitFor(() => expect(windows.ensureWindow).toHaveBeenCalledWith('/workorder/77', 'Inventory Adjustment #77'));
  expect(api.newRecord).toHaveBeenCalledWith('workorder');
  expect(api.wcapiSave).toHaveBeenCalledWith('workorder', { kind: 'count', config: { adjustment: {} } }, 77);
  expect(windows.ensureWindow).toHaveBeenCalledTimes(1);          // and no window at the old, blank address
});

it('says why when the server refuses, and opens nothing', async () => {
  api.newRecord.mockRejectedValue({ response: { status: 403, data: { message: 'Your role does not make workorders.' } } });
  render(<AppSidebar />);
  fireEvent.click(screen.getByText('Inventory Adjustment'));
  await waitFor(() => expect(dispatch).toHaveBeenCalled());
  expect(dispatch.mock.calls[0][0].payload).toEqual({ message: 'No inventory adjustment was started: Your role does not make workorders.', type: 'error' });
  expect(windows.ensureWindow).not.toHaveBeenCalled();
});

it('still opens any other entry as a window', () => {
  render(<AppSidebar />);
  fireEvent.click(screen.getByText('Journalize'));
  expect(windows.ensureWindow).toHaveBeenCalledWith('/journalize/invoice', 'Journalize');
});

it('opens Journalize from Accounting, for whoever is shown either', () => {
  render(<AppSidebar />);
  fireEvent.click(screen.getByText('Accounting'));
  expect(windows.ensureWindow).toHaveBeenCalledWith('/journalize/invoice', 'Accounting');
});

it('offers Inventory Adjustment in the menu picker', () => {
  render(<AppSidebar />);
  fireEvent.click(screen.getByText('Dashboards'), { altKey: true, metaKey: true });
  expect(screen.getAllByText('Inventory Adjustment').length).toBe(2);       // the entry, and the picker's button for it
});
