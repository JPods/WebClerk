/** The side menu of a person who has saved none shows Inventory Adjustment (browser pass 2026-12-30, defect 11). The
 *  real utils/contactUI is used: an empty browser, so the default. */
import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

vi.mock('@/api/wcapi', async (real) => ({ ...(await real<object>()), getModelNames: vi.fn(async () => ({ model_names: [] })) }));
vi.mock('../context/WindowManagerContext', () => ({ useWindowManager: () => ({ windows: [], ensureWindow: vi.fn(), activateWindow: vi.fn(), activePath: '/' }) }));
vi.mock('../context/SidebarContext', () => ({
  useSidebar: () => ({ isExpanded: true, isMobileOpen: false, isHovered: false, isVisible: true, setIsHovered: vi.fn(), toggleVisibility: vi.fn() }),
}));
vi.mock('../store/hooks', () => ({ useAppSelector: (pick: (s: unknown) => unknown) => pick({ auth: { user: { id: 1, role: 'warehouse' } } }) }));
vi.mock('react-redux', async (real) => ({ ...(await real<object>()), useDispatch: () => vi.fn() }));

import AppSidebar from './AppSidebar';

beforeEach(() => { localStorage.clear(); });

it('lists Inventory Adjustment and My Week for a person who saved no menu', () => {
  render(<AppSidebar />);
  expect(screen.getByText('Inventory Adjustment')).toBeTruthy();
  expect(screen.getByText('My Week')).toBeTruthy();
  expect(screen.getByText('Transactions')).toBeTruthy();
});
